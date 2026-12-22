"""monthly_data.py 결과 점검과 정리본(monthly_clean.csv) 만들기. 새로 받지 않고 CSV와 krx_cache만 쓴다.

  KRX_ID= KRX_PW= .venv/bin/python monthly_data.py --volumes   # 먼저 한 번: 네이버 일별 거래량 캐시 (naverv_*)
  .venv/bin/python clean_data.py

원본 monthly_*.csv는 읽기만 하고, 점검 결과는 clean_*.csv로 따로 저장한다.
  1) clean_share_types.csv   : 종목별 종류(보통주·우선주·리츠·펀드·스팩) 판단과 근거, 애매 표시
  2) clean_extremes.csv      : 극단 월 수익률 134건을 같은 달 시가총액 변화와 비교한 판정(진짜/가짜 의심/판단 불가)
  3) clean_cap_mismatch.csv  : 전체 기간에서 월 수익률과 시총 변화율이 크게 어긋난 경우 (유상증자·감자도 섞여 있음)
  4) clean_krx_vs_naver.csv  : 2026-10, 2026-11 월말 KRX 원래 종가와 네이버 수정종가 비교
  5) 거래량 캐시(naverv_)의 종가가 처음 받은 종가 캐시(naver_)와 같은지 확인

monthly_clean.csv (학습용, 원본은 그대로):
  - 보통주만 (외국기업 포함, 우선주·리츠·펀드·스팩 제외)
  - 못 믿는 달(clean_blank_months.csv)을 '빈칸'으로 본다: 극단값 가짜 의심·판단 불가, 분할·병합 수정 누락
    (주식수 |ln|>0.3, 시총 |ln|<0.3, 네이버 수익률 = KRX 원래 종가 수익률), 주식수 그대로인데 시총과 어긋나고
    앞뒤 2개월에 주식수 변화도 없는 달. 앞뒤 2개월 안에 주식수 변화가 있으면 유지하고 flag_share_change_kept로 표시만
  - 그 월말에 거래정지(네이버 거래량 0, 또는 그날 행 없음)인 종목은 그 달 매수 후보가 아니라서 뺀다
  - 빈칸 달이 ret_1~12(이번 달 포함 12개월, mom_12_1은 그 부분집합)나 다음 달 정답에 들어가는 행은 뺀다
  - 라벨 없는 행(마지막 달 등)은 뺀다
  - next_decile: 남은 종목끼리 매달 다시 계산
  - next_suspended: 다음 월말에 정지(또는 네이버 행 없음, 상장폐지 포함) → 미래 정보라 표시만, 모델 입력 금지

비교에 쓰는 값 (모두 krx_cache/marketcap_KOSPI_{월말}.json.gz, 그날 KRX 전종목 시가총액):
  KRX 원래 종가, 시가총액, 상장주식수. 네이버 수정종가 월 수익률(1+r)과 시총 비율(시총_t / 시총_t-1)을 로그로 비교한다.
  주식수가 그대로인데 둘이 다르면 네이버 가격 쪽 문제, 주식수가 바뀌었으면 분할·병합·증자·감자 영향이다.
"""
import gzip
import json
import math
import os
import re

import pandas as pd

KRX_CACHE = "krx_cache"
PRICES_CSV = "monthly_prices.csv"      # monthly_data.py와 같은 값 (그 파일을 import하면 backtest가 KRX에 로그인해서 복사함)
EXTREMES_CSV = "monthly_extremes.csv"
HISTORY_START, END_DAY = "20081201", "20261130"
MATCH_TOL = 0.10      # |ln(가격비) - ln(시총비)| 이 이하면 "맞음" (약 ±10%)
MISMATCH_TOL = 0.30   # 3)에서 "크게 어긋남" 기준 (약 ±35%)
SHARE_TOL = 0.02      # 주식수 변화가 이 이하면 "주식수 그대로"
SAME_RATIO_TOL = 0.05  # 네이버 가격비와 KRX 원래 종가비가 이만큼 안에서 같으면 "네이버가 수정 안 함"
TOP_N = 30
MUST_CHECK = ["152550", "012170", "003060"]

OUT_TYPES = "clean_share_types.csv"
OUT_EXTREMES = "clean_extremes.csv"
OUT_MISMATCH = "clean_cap_mismatch.csv"
OUT_KRX_NAVER = "clean_krx_vs_naver.csv"
OUT_BLANKS = "clean_blank_months.csv"
OUT_DELISTED = "clean_delisted.csv"
FEATURES_CSV = "monthly_features.csv"
CLEAN_CSV = "monthly_clean.csv"
LOOKBACK = 12
FEATURE_COLUMNS = [f"ret_{k}" for k in range(1, LOOKBACK + 1)] + ["mom_12_1"]
LABEL_COLUMNS = ["next_ret", "next_decile", "next_delisted"]          # 정답 (모델 입력 금지)
MARK_COLUMNS = ["next_suspended", "flag_share_change_kept"]            # 표시만 (모델 입력 금지, next_suspended는 미래 정보)

PREF_SUFFIX = re.compile(r"(우|우B|우C|\d우|\d우B|\(\d우B\)|우\(전환\)|\(전환\))$")
FUND_PATTERNS = [r"인프라$", r"펀드", r"투융자", r"선박", r"유전", r"해외자원", r"투자회사"]  # '현대인프라코어' 제외
REIT_PATTERNS = [r"(?<!메)리츠", r"부동산투자", r"REIT"]  # '메리츠' 제외
SPAC_WORDS = ["스팩", "기업인수목적"]


def load_names():
    """종목코드 → 이름. tickers_KOSPI_* 캐시(2016-12 이후 기준일들)와 corp_codes.csv(현재 상장사)만 쓴다."""
    names = {}
    cc = pd.read_csv("corp_codes.csv", dtype=str)
    names.update(dict(zip(cc["stock_code"], cc["corp_name"])))
    for n in sorted(os.listdir(KRX_CACHE)):  # 날짜순: 나중 이름이 앞 이름을 덮는다
        if n.startswith("tickers_KOSPI_"):
            with gzip.open(os.path.join(KRX_CACHE, n), "rt", encoding="utf-8") as f:
                names.update(json.load(f))
    return names


def classify(code, name):
    """(종류, 근거, 애매 이유). 종류: 보통주/우선주/리츠/펀드/스팩."""
    last = code[-1]
    code_pref = last != "0"   # KRX 단축코드 끝자리: 0 = 보통주, 5·7·9·K·L 등 = 우선주·신형우선주
    name_pref = bool(name and PREF_SUFFIX.search(name))
    hits = {
        "리츠": [w for w in REIT_PATTERNS if name and re.search(w, name)],
        "스팩": [w for w in SPAC_WORDS if name and w in name],
        "펀드": [w for w in FUND_PATTERNS if name and re.search(w, name)] + (["'N호'로 끝남"] if name and re.search(r"\d+호$", name) else []),
    }
    unclear = []
    if code_pref:
        kind, why = "우선주", f"코드 끝자리 {last}"
        if last not in "579KLMN":
            unclear.append(f"코드 끝자리 {last}는 흔한 우선주 끝자리(5·7·9·K·L)가 아님")
        if name and not name_pref:
            unclear.append("이름에 '우' 표시 없음")
    else:
        kind, why = "보통주", "코드 끝자리 0"
        for k in ("스팩", "리츠", "펀드"):
            if hits[k]:
                kind, why = k, f"이름에 {', '.join(hits[k])}"
                break
        if name_pref:
            unclear.append("코드는 보통주인데 이름이 우선주처럼 끝남")
    if code.startswith("9"):
        unclear.append("9로 시작 = 외국기업(원주·DR) 가능성")
    if not name:
        unclear.append("캐시에 이름 없음 (2016-12 전 상장폐지 추정) → 코드로만 판단, 리츠·펀드·스팩 여부 모름")
    return kind, why, "; ".join(unclear)


def cap_tables(month_ends):
    """월말(YYYY-MM-DD) → {코드: [KRX 원래 종가, 시가총액, 상장주식수]}."""
    out = {}
    for m in month_ends:
        path = os.path.join(KRX_CACHE, f"marketcap_KOSPI_{m.replace('-', '')}.json.gz")
        with gzip.open(path, "rt", encoding="utf-8") as f:
            out[m] = json.load(f)
    return out


def ln(x):
    return math.log(x) if x and x > 0 else float("nan")


def compare_table(prices, caps):
    """종목·월마다 (네이버 가격비, KRX 원래 종가비, 시총비, 주식수비)와 로그 차이."""
    months = sorted(prices["월말"].unique())
    prev = dict(zip(months[1:], months[:-1]))
    px = prices.set_index(["월말", "종목코드"])["수정종가"].to_dict()
    rows = []
    for (m, t), p in px.items():
        pm = prev.get(m)
        if pm is None or (pm, t) not in px:
            continue
        a, b = caps[m].get(t), caps[pm].get(t)
        r_adj = p / px[(pm, t)]
        row = {"월말": m, "종목코드": t, "전월 네이버": px[(pm, t)], "이번 달 네이버": p, "네이버 가격비": r_adj}
        if a and b and b[1] > 0 and b[2] > 0 and b[0] > 0:
            row.update({"전월 KRX 종가": b[0], "이번 달 KRX 종가": a[0], "KRX 종가비": a[0] / b[0],
                        "시총비": a[1] / b[1], "주식수비": a[2] / b[2]})
            row["로그차(가격-시총)"] = ln(r_adj) - ln(row["시총비"])
        rows.append(row)
    return pd.DataFrame(rows)


def judge(r):
    """극단값 판정 (진짜 / 가짜 의심 / 판단 불가)과 근거."""
    if pd.isna(r.get("시총비")):
        return "판단 불가", "그 달이나 전월 KRX 시총 캐시에 이 종목이 없음"
    d, share = r["로그차(가격-시총)"], r["주식수비"]
    same_shares = abs(share - 1) <= SHARE_TOL
    naver_raw_same = abs(ln(r["네이버 가격비"]) - ln(r["KRX 종가비"])) <= SAME_RATIO_TOL
    txt = (f"가격 ×{r['네이버 가격비']:.3g}, 시총 ×{r['시총비']:.3g}, 주식수 ×{share:.3g}, KRX 원래 종가 ×{r['KRX 종가비']:.3g}")
    if abs(d) <= MATCH_TOL:
        return "진짜", "가격 변화와 시총 변화가 맞음 — " + txt
    if same_shares:
        if not naver_raw_same:
            return "가짜 의심", "주식수 그대로인데 네이버 가격이 KRX 원래 종가·시총과 따로 움직임 (네이버 이음새·코드 재사용 의심) — " + txt
        return "판단 불가", "주식수 그대로인데 시총과 어긋남 (KRX 시총 자료 확인 필요) — " + txt
    if naver_raw_same and (share >= 2 or share <= 0.5) and abs(ln(r["시총비"])) < abs(ln(r["네이버 가격비"])) / 2:
        return "가짜 의심", "주식수가 크게 바뀌었는데(분할·병합·감자) 네이버가 원래 종가를 그대로 씀 → 수정 누락 의심 — " + txt
    return "판단 불가", "주식수가 바뀜 (유상증자·감자·합병 등) — 시총과 어긋나는 게 정상일 수 있음 — " + txt


def main():
    prices = pd.read_csv(PRICES_CSV, dtype={"종목코드": str}, encoding="utf-8-sig")
    extremes = pd.read_csv(EXTREMES_CSV, dtype={"종목코드": str}, encoding="utf-8-sig")
    months = sorted(prices["월말"].unique())
    caps = cap_tables(months)
    names = load_names()

    # 1) 종류
    codes = sorted(prices["종목코드"].unique())
    rows_per_code = prices.groupby("종목코드").size()
    types = []
    for c in codes:
        kind, why, unclear = classify(c, names.get(c))
        types.append({"종목코드": c, "이름": names.get(c, ""), "종류": kind, "근거": why, "애매": unclear,
                      "행 수": int(rows_per_code[c])})
    types = pd.DataFrame(types)
    types.to_csv(OUT_TYPES, index=False, encoding="utf-8-sig")
    print("=" * 70, "\n1) 종목 종류 (월말 행 기준 제외 규모 포함)")
    summary = types.groupby("종류").agg(종목수=("종목코드", "size"), 행수=("행 수", "sum"))
    print(summary.to_string())
    print(f"이름 있음 {int((types['이름'] != '').sum())} / 이름 없음 {int((types['이름'] == '').sum())}")
    amb = types[types["애매"] != ""]
    only_no_name = amb["애매"].str.fullmatch(r"캐시에 이름 없음.*")
    print(f"애매 {len(amb)}개 (이 중 이름만 없는 것 {int(only_no_name.sum())}개) → {OUT_TYPES}의 '애매' 열")
    print("이름 없음 외의 이유로 애매한 종목:")
    print(amb[~only_no_name].to_string(index=False))
    print("이름 없는 종목 종류:", types[types["이름"] == ""].groupby("종류").size().to_dict())
    for k in ("리츠", "펀드", "스팩"):
        sub = types[types["종류"] == k]
        print(f"  {k}: " + ", ".join(f"{a} {b}" for a, b in zip(sub["종목코드"], sub["이름"])))

    # 2·3) 가격비 vs 시총비
    comp = compare_table(prices, caps)
    kinds = dict(zip(types["종목코드"], types["종류"]))
    comp["종류"] = comp["종목코드"].map(kinds)
    comp["이름"] = comp["종목코드"].map(lambda c: names.get(c, ""))

    ext = extremes[["월말", "종목코드", "수익률(%)"]].merge(comp, on=["월말", "종목코드"], how="left")
    judged = ext.apply(judge, axis=1, result_type="expand")
    ext["판정"], ext["근거"] = judged[0], judged[1]
    r = ext["이번 달 네이버"] / ext["전월 네이버"]
    whole = lambda x: abs(x - round(x)) < 2e-3 * x and round(x) >= 3  # noqa: E731
    ext["정수배"] = [whole(x) or whole(1 / x) for x in r]
    ext["꼭 볼 종목"] = ext["종목코드"].isin(MUST_CHECK)
    cols = ["월말", "종목코드", "이름", "종류", "수익률(%)", "판정", "근거", "정수배", "꼭 볼 종목",
            "전월 네이버", "이번 달 네이버", "전월 KRX 종가", "이번 달 KRX 종가", "시총비", "주식수비"]
    ext[cols].to_csv(OUT_EXTREMES, index=False, encoding="utf-8-sig")
    print("=" * 70, f"\n2) 극단값 {len(ext)}건 판정 → {OUT_EXTREMES}")
    print(ext["판정"].value_counts().to_string())
    print(pd.crosstab(ext["종류"], ext["판정"]).to_string())
    show = ext[ext["정수배"] | ext["꼭 볼 종목"]]
    print("\n정수배·꼭 볼 종목:")
    print(show[["월말", "종목코드", "이름", "수익률(%)", "판정", "근거"]].to_string(index=False))
    for c in MUST_CHECK:  # 코드 재사용 점검: 네이버/KRX 종가 비율이 주식수 변화 없이 바뀐 달
        s = comp[(comp["종목코드"] == c) & comp["KRX 종가비"].notna()].copy()
        s["비율 변화"] = (s["네이버 가격비"] / s["KRX 종가비"])
        jumps = s[(s["비율 변화"] - 1).abs() > 0.05]
        print(f"  {c} {names.get(c, '')}: 월 {len(s)}개, 네이버/KRX 비율이 5% 넘게 바뀐 달 {len(jumps)}개 "
              + ", ".join(f"{m}(×{v:.3g}, 주식수 ×{q:.3g})" for m, v, q in zip(jumps["월말"], jumps["비율 변화"], jumps["주식수비"])))

    mis = comp[comp["로그차(가격-시총)"].abs() > MISMATCH_TOL].copy()
    mis["주식수 변화"] = (mis["주식수비"] - 1).abs() > SHARE_TOL
    mis["크기"] = mis["로그차(가격-시총)"].abs()
    mis = mis.sort_values("크기", ascending=False)
    mis.drop(columns="크기").to_csv(OUT_MISMATCH, index=False, encoding="utf-8-sig")
    have = comp["로그차(가격-시총)"].notna().sum()
    print("=" * 70, f"\n3) 월 수익률 vs 시총 변화율이 |로그차| > {MISMATCH_TOL} (약 ±35%) 어긋난 경우: "
          f"{len(mis)}건 / 비교 가능 {have}건 → {OUT_MISMATCH}")
    print(f"   주식수도 바뀐 달 {int(mis['주식수 변화'].sum())}건, 주식수 그대로 {int((~mis['주식수 변화']).sum())}건")
    print(mis.groupby("종류").size().to_string())
    top = mis.head(TOP_N).copy()
    for c in ["네이버 가격비", "KRX 종가비", "시총비", "주식수비", "로그차(가격-시총)"]:
        top[c] = top[c].map(lambda v: f"{v:.3g}")
    print(top[["월말", "종목코드", "이름", "종류", "네이버 가격비", "KRX 종가비", "시총비", "주식수비", "로그차(가격-시총)"]].to_string(index=False))

    # 4) 2026-10, 2026-11 KRX 원래 종가 vs 네이버
    print("=" * 70, "\n4) 2026-10, 2026-11 월말 KRX 원래 종가 vs 네이버 수정종가")
    out = []
    for m in [x for x in months if x[:7] in ("2026-10", "2026-11")]:
        day = m.replace("-", "")
        for t, p in prices[prices["월말"] == m][["종목코드", "수정종가"]].itertuples(index=False):
            k = caps[m].get(t)
            if not k:
                continue
            row = {"월말": m, "종목코드": t, "이름": names.get(t, ""), "KRX 종가": k[0], "네이버": p, "비율": p / k[0]}
            if abs(p - k[0]) > 0.5:  # 다른 날짜 네이버 종가와 같은지 (날짜 어긋남 점검)
                path = os.path.join(KRX_CACHE, f"naver_{t}_{HISTORY_START}_{END_DAY}.json.gz")
                with gzip.open(path, "rt", encoding="utf-8") as f:
                    series = json.load(f)
                days = [d for d, _ in series]
                i = days.index(day) if day in days else None
                near = [(d, c) for d, c in series[max(0, (i or 0) - 5):(i or 0) + 6]] if i is not None else []
                row["네이버 마지막 날짜"] = series[-1][0] if not i else days[i]
                row["KRX 종가와 같은 네이버 날짜(±5거래일)"] = ",".join(d for d, c in near if abs(c - k[0]) < 0.5)
            out.append(row)
    kn = pd.DataFrame(out)
    kn.to_csv(OUT_KRX_NAVER, index=False, encoding="utf-8-sig")
    for m, g in kn.groupby("월말"):
        diff = g[(g["네이버"] - g["KRX 종가"]).abs() > 0.5]
        shifted = diff[diff["KRX 종가와 같은 네이버 날짜(±5거래일)"].fillna("") != ""]
        print(f"  {m}: 비교 {len(g)}종목, 다름 {len(diff)}종목, 그중 KRX 종가가 다른 날짜 네이버 종가와 같음 {len(shifted)}종목")
    diff = kn[(kn["네이버"] - kn["KRX 종가"]).abs() > 0.5]
    if len(diff):
        print(diff.sort_values(["종목코드", "월말"]).to_string(index=False))
    both = diff.groupby("종목코드")["비율"].agg(["size", "min", "max"])
    both = both[both["size"] == 2]
    print("  월별로 보면 2026-08까지는 다른 비율이 과거로 갈수록 커짐(그 뒤 분할·병합 수정이 쌓인 것, 정상),")
    print("  2026-09~11 세 달만 갑자기 약 80%가 0.3~0.7% 차이 → 네이버가 이 무렵부터 다른 종가(예: 넥스트레이드 포함 통합 종가)를 쓰는 것으로 추정")
    print(f"  두 달 다 다른 종목 {len(both)}개, 그중 두 달 비율이 같음(±0.5%, 이후 수정 이벤트 반영으로 설명됨) "
          f"{int(((both['max'] / both['min'] - 1).abs() < 0.005).sum())}개")

    build(months, types, ext, mis)


def load_daily(code):
    """네이버 일별 [[날짜, 수정종가, 거래량], ...] (monthly_data.py --volumes가 받은 캐시)."""
    path = os.path.join(KRX_CACHE, f"naverv_{code}_{HISTORY_START}_{END_DAY}.json.gz")
    with gzip.open(path, "rt", encoding="utf-8") as f:
        return json.load(f)


def check_volume_cache(codes):
    """5) 거래량 캐시(naverv_)의 날짜·종가가 처음 받은 종가 캐시(naver_)와 같은지."""
    bad = []
    for c in codes:
        with gzip.open(os.path.join(KRX_CACHE, f"naver_{c}_{HISTORY_START}_{END_DAY}.json.gz"), "rt", encoding="utf-8") as f:
            old = json.load(f)
        new = load_daily(c)
        if [d for d, _ in old] != [d for d, _, _ in new] or any(abs(a[1] - b[1]) > 1e-9 for a, b in zip(old, new)):
            bad.append(c)
    return bad


def suspended_at(daily, days):  # noqa: D401
    """{날짜: 그날 정지 여부}. 네이버는 정지일을 거래량 0 행으로 준다. 그날 행이 없으면 None."""
    vol = {d: v for d, _, v in daily}
    return {d: (vol[d] == 0 if d in vol else None) for d in days}


def delisting_check(feats, daily_by_code, months):
    """7) 상장폐지(next_delisted=1) 행의 마지막 수익률이 정리매매 가격까지 반영했는지.

    네이버 일별에서 마지막 행 앞 거래량 0 구간(정지) 뒤에 거래량 있는 날이 이어지면 정리매매가 있었던 것.
    """
    rows = []
    for t, m, r in feats.loc[feats["next_delisted"] == 1, ["종목코드", "월말", "next_ret"]].itertuples(index=False):
        daily = daily_by_code[t]
        nxt = months[months.index(m) + 1]
        upto = [x for x in daily if x[0] <= nxt.replace("-", "")]
        last_trade = max((x[0] for x in upto if x[2] > 0), default="")
        tail = upto[-40:]
        zero_then_trade = any(v == 0 for _, _, v in tail[:-1]) and tail[-1][2] > 0
        stop_idx = max((i for i, x in enumerate(tail) if x[2] == 0), default=None)
        after_stop = len(tail) - 1 - stop_idx if stop_idx is not None else 0
        if upto and upto[-1][2] > 0 and zero_then_trade:
            kind = "정지 후 거래 재개 뒤 끝남 (정리매매 반영)"
        elif upto and upto[-1][2] > 0:
            kind = "정지 없이 마지막 날까지 거래 (정리매매 없이 바로 폐지·이전, 또는 정지 없는 정리매매)"
        else:
            kind = "정지(거래량 0)인 채 끝남 (정리매매 가격 없음: 합병·이전 등이거나 네이버 누락)"
        later = [x for x in daily if x[0] > nxt.replace("-", "")]
        rows.append({"종목코드": t, "월말": m, "다음 월말": nxt, "next_ret": r, "판정": kind,
                     "마지막 행": upto[-1][0] if upto else "", "마지막 거래일(거래량>0)": last_trade,
                     "정지 뒤 거래일 수": after_stop, "다음 월말 뒤에도 네이버 행 있음": len(later)})
    return pd.DataFrame(rows)


def build(months, types, ext, mis):
    """monthly_clean.csv 만들기 (원본 CSV는 읽기만)."""
    print("=" * 70, "\nmonthly_clean.csv 만들기")
    feats = pd.read_csv(FEATURES_CSV, dtype={"종목코드": str}, encoding="utf-8-sig")
    prices = pd.read_csv(PRICES_CSV, dtype={"종목코드": str}, encoding="utf-8-sig")
    caps = cap_tables(months)
    idx = {m: i for i, m in enumerate(months)}
    codes = sorted(feats["종목코드"].unique())

    # 5) 거래량 캐시 확인
    differ = check_volume_cache(codes)
    print(f"5) 거래량 캐시 {len(codes)}종목: 처음 받은 종가와 날짜·종가가 다른 종목 {len(differ)}개 {differ[:10]}")
    assert not differ, "거래량 캐시의 종가가 처음 받은 종가와 다름"
    daily_by_code = {c: load_daily(c) for c in codes}

    common = set(types.loc[types["종류"] == "보통주", "종목코드"])
    steps = [("시작 (monthly_features.csv)", len(feats))]
    df = feats[feats["종목코드"].isin(common)].copy()
    steps.append(("1) 보통주만 (외국기업 7종목 포함)", len(df)))

    # 2~4) 빈칸 처리할 달: (종목, 그 달) = 전월말 → 그 월말 수익률을 못 믿는 달
    blank, kept = {}, set()
    for t, m, kind in ext.loc[ext["판정"] != "진짜", ["종목코드", "월말", "판정"]].itertuples(index=False):
        if t in common:
            blank.setdefault((t, m), f"2) 극단값 {kind}")
    n2 = len(blank)
    shares = {}
    for m in months:
        for t, (_, cap, sh) in caps[m].items():
            shares[(t, m)] = sh
    comp = compare_table(prices, caps)
    comp = comp[comp["종목코드"].isin(common) & comp["시총비"].notna()]
    miss_adj = comp[(comp["주식수비"].map(ln).abs() > MISMATCH_TOL) & (comp["시총비"].map(ln).abs() < MISMATCH_TOL)
                    & ((comp["네이버 가격비"].map(ln) - comp["KRX 종가비"].map(ln)).abs() <= SAME_RATIO_TOL)]
    for t, m in miss_adj[["종목코드", "월말"]].itertuples(index=False):
        blank.setdefault((t, m), "3) 분할·병합 수정 누락")
    n3 = len(blank) - n2

    def share_change_near(t, m):
        i = idx[m]
        for j in range(max(1, i - 2), min(len(months), i + 3)):
            a, b = shares.get((t, months[j])), shares.get((t, months[j - 1]))
            if a and b and abs(a / b - 1) > SHARE_TOL:
                return True
        return False
    same_shares = mis[~mis["주식수 변화"] & mis["종목코드"].isin(common)]
    n4_keep = n4_blank = 0
    for t, m in same_shares[["종목코드", "월말"]].itertuples(index=False):
        if (t, m) in blank:
            continue
        if share_change_near(t, m):
            kept.add((t, m)); n4_keep += 1
        else:
            blank[(t, m)] = "4) 주식수 그대로인데 시총과 어긋남 (앞뒤 2개월 주식수 변화 없음)"; n4_blank += 1
    print(f"빈칸 처리한 달 (보통주): 2) 극단값 {n2}개, 3) 수정 누락 {n3}개 추가, "
          f"4) 주식수 그대로 {len(same_shares)}건 중 빈칸 {n4_blank}개 / 유지·표시 {n4_keep}개 (2·3과 겹침 {len(same_shares) - n4_blank - n4_keep}개)")
    pd.DataFrame([(t, m, r) for (t, m), r in sorted(blank.items())], columns=["종목코드", "월말", "이유"]
                 ).to_csv(OUT_BLANKS, index=False, encoding="utf-8-sig")

    # 6) 월말 거래정지
    end_day = {m: m.replace("-", "") for m in months}
    susp, raw_flag = {}, {}
    for t in df["종목코드"].unique():
        flags = suspended_at(daily_by_code[t], end_day.values())
        for m in months:
            raw_flag[(t, m)] = flags[end_day[m]]
            susp[(t, m)] = flags[end_day[m]] is not False   # 그날 행이 없으면(None) 정지와 같이 취급
    is_susp = pd.Series([susp[(t, m)] for t, m in zip(df["종목코드"], df["월말"])], index=df.index)
    no_row_rows = sum(1 for t, m in zip(df["종목코드"], df["월말"]) if raw_flag[(t, m)] is None)
    df["next_suspended"] = [("" if idx[m] + 1 >= len(months) else int(susp[(t, months[idx[m] + 1])]))
                            for t, m in zip(df["종목코드"], df["월말"])]
    df = df[~is_susp]
    steps.append((f"6) 월말 거래정지 제외 (그중 그날 네이버 행 자체가 없는 경우 {no_row_rows}행)", len(df)))

    # 7) 상장폐지 마지막 수익률
    dl = delisting_check(df, daily_by_code, months)
    dl.to_csv(OUT_DELISTED, index=False, encoding="utf-8-sig")

    # 8) 빈칸 달이 특징(ret_1~12 = 이번 달 포함 12개월, mom_12_1은 그 부분집합)이나 정답(다음 달)에 들어가는 행
    def past_blank(t, m):
        i = idx[m]
        return any((t, months[i - k]) in blank for k in range(LOOKBACK) if i - k >= 0)
    def next_blank(t, m):
        i = idx[m]
        return i + 1 < len(months) and (t, months[i + 1]) in blank
    pb = pd.Series([past_blank(t, m) for t, m in zip(df["종목코드"], df["월말"])], index=df.index)
    df = df[~pb]
    steps.append(("8) 과거 12개월(ret_1~12, mom_12_1)에 빈칸 달 포함", len(df)))
    nb = pd.Series([next_blank(t, m) for t, m in zip(df["종목코드"], df["월말"])], index=df.index)
    df = df[~nb]
    steps.append(("8) 다음 달 정답이 빈칸 달", len(df)))
    df = df[df["next_ret"].notna()]
    steps.append(("라벨 없음 (마지막 달 2026-11, 다음 달 목록에서 빠지고 거래도 없음)", len(df)))

    df["flag_share_change_kept"] = [int(any((t, months[idx[m] - k]) in kept for k in range(-1, LOOKBACK) if 0 <= idx[m] - k < len(months)))
                                    for t, m in zip(df["종목코드"], df["월말"])]

    # 9) 남은 종목끼리 10분위 다시
    ranks = df.groupby("월말")["next_ret"].rank(method="first")
    sizes = df.groupby("월말")["next_ret"].transform("size")
    df["next_decile"] = ((ranks - 1) * 10 // sizes + 1).astype(int)
    df = df[["월말", "종목코드"] + FEATURE_COLUMNS + LABEL_COLUMNS + MARK_COLUMNS]
    df.to_csv(CLEAN_CSV, index=False, encoding="utf-8-sig")

    print("\n단계별 행 수:")
    prev = None
    for name, n in steps:
        print(f"  {name}: {n:,}행" + (f" (−{prev - n:,})" if prev is not None else ""))
        prev = n
    per_month = df.groupby("월말").size()
    print(f"\n최종 {len(df):,}행, 종목 {df['종목코드'].nunique()}개, 월 {len(per_month)}개 ({per_month.index[0]} ~ {per_month.index[-1]})")
    print("월별 종목 수 (연도별 최소/평균/최대):")
    print(per_month.groupby(per_month.index.str[:4]).agg(["min", "mean", "max"]).round(0).astype(int).T.to_string())
    print(f"특징 12개 다 있는 행 {int(df[FEATURE_COLUMNS].notna().all(axis=1).sum()):,}, "
          f"다음 달 정지 표시(next_suspended=1) {int((df['next_suspended'] == 1).sum())}, "
          f"주식수 변화로 유지한 달 포함 표시 {int(df['flag_share_change_kept'].sum())}, "
          f"다음 달 상장폐지(next_delisted=1) {int((df['next_delisted'] == 1).sum())}")

    print("\n7) 상장폐지 행의 마지막 수익률 (6단계 뒤 남은 행 기준, → " + OUT_DELISTED + ")")
    g = dl.groupby("판정")["next_ret"].agg(["size", "mean", "median"])
    g["mean"], g["median"] = (g["mean"] * 100).round(1), (g["median"] * 100).round(1)
    print(g.rename(columns={"size": "건수", "mean": "평균(%)", "median": "중앙(%)"}).to_string())
    print(f"  다음 월말 뒤에도 네이버 일별 행이 있는 경우 {int((dl['다음 월말 뒤에도 네이버 행 있음'] > 0).sum())}건")

    verify(df, feats, blank, susp, months, idx, common)


def verify(df, feats, blank, susp, months, idx, common):
    """검증: 통과 못 하면 AssertionError."""
    orig = feats.set_index(["월말", "종목코드"])
    sub = orig.loc[list(zip(df["월말"], df["종목코드"]))]
    for c in FEATURE_COLUMNS + ["next_ret", "next_delisted"]:
        a, b = df[c].to_numpy(dtype=float), sub[c].to_numpy(dtype=float)
        assert ((a == b) | (pd.isna(a) & pd.isna(b))).all(), f"{c}: 원본 값과 다름"
    assert set(df["종목코드"]) <= common, "보통주 아닌 종목"
    for t, m in zip(df["종목코드"], df["월말"]):
        i = idx[m]
        assert not susp[(t, m)], "월말 정지 행"
        assert not any((t, months[i - k]) in blank for k in range(LOOKBACK) if i - k >= 0), "특징에 빈칸 달"
        assert not (i + 1 < len(months) and (t, months[i + 1]) in blank), "정답에 빈칸 달"
    spread = df.groupby("월말")["next_decile"].value_counts().unstack().fillna(0)
    assert (spread.max(axis=1) - spread.min(axis=1)).max() <= 1, "10분위 개수 불균형"
    assert set(df["next_decile"]) == set(range(1, 11))
    assert not set(FEATURE_COLUMNS) & set(LABEL_COLUMNS + MARK_COLUMNS), "특징에 라벨·표시 열"
    assert df["next_ret"].notna().all() and not df.duplicated(["월말", "종목코드"]).any()
    print("\n검증 통과: 원본 값 그대로, 보통주만, 월말 정지 없음, 특징·정답에 빈칸 달 없음, 10분위 고르게(월별 차이 ≤1), 특징에 라벨 없음")


if __name__ == "__main__":
    main()
