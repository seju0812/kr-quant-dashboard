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
  - 빈칸 달이 ret_1~12(이번 달 포함 12개월, mom_12_1은 그 부분집합)에 들어가는 행은 뺀다
  - 정답 next_ret: 월말 종가에 사서, 다음 월말부터 처음으로 거래(거래량>0)가 있는 월말 종가에 판 수익률.
    그 전에 상장폐지되면 마지막 거래일 종가(정리매매 포함). 판 날짜는 exit_date.
    정지 후 한 번도 거래 없이 사라진 경우(clean_vanished.csv): 합병(VANISHED_MERGERS)은 0%,
    나머지는 KRX 개별종목 원래 종가(--fetch-vanished로 1번 조회해 krxraw_ 캐시)에 정리매매가 있으면 그 마지막 종가,
    없으면 보수적으로 −100% (판 날짜는 다음 월말).
    2026-11까지 정지 중(결과 모름), 보유 기간에 빈칸 달이 낀 행, 마지막 달은 뺀다
  - 과거 12개월 특징이 다 있는 행만 남긴다
  - next_decile: 남은 종목끼리 매달 다시 계산
  - next_suspended: 다음 월말에 정지(또는 네이버 행 없음, 상장폐지 포함) → 미래 정보라 표시만, 모델 입력 금지

비교에 쓰는 값 (모두 krx_cache/marketcap_KOSPI_{월말}.json.gz, 그날 KRX 전종목 시가총액):
  KRX 원래 종가, 시가총액, 상장주식수. 네이버 수정종가 월 수익률(1+r)과 시총 비율(시총_t / 시총_t-1)을 로그로 비교한다.
  주식수가 그대로인데 둘이 다르면 네이버 가격 쪽 문제, 주식수가 바뀌었으면 분할·병합·증자·감자 영향이다.

연구용 결과 파일(이 폴더의 clean_*.csv, monthly_clean*.csv)은 덮어쓰지 않는다: 하나라도 있으면 멈춘다.

실시간 (LIVE_PLAN.md): monthly_data.py --out live_data/YYYY-MM 결과로
  .venv/bin/python clean_data.py --all --end-month 2026-12 --out live_data/2026-12 [--fetch-vanished]
  입력 monthly_*.csv와 결과 clean_*.csv·monthly_clean_all.csv는 모두 그 폴더 (이름은 연구용과 같음).
  캐시는 그 폴더의 cache/ → 이전 달 live_data/*/cache/ → krx_cache/ 순서로 읽고, 새로 받는 KRX 원래 종가(--fetch-vanished)는
  그 폴더의 cache/에만 쓴다.
  실시간 --fetch-vanished는 pykrx 대신 KRX Open API 일별매매정보(날짜별 전 종목)로 같은 형식의 krxraw_를 만든다 (2026-12-28).
  요청은 하나씩 1초 간격, 하루 2,000번 이하. 실패하면 저장하지 않고 멈추고, 다시 실행하면 받은 날짜부터 이어받는다.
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
OUT_VANISHED = "clean_vanished.csv"
OUT_VANISHED_TODO = "clean_vanished_todo.csv"
VANISHED_MERGERS = {"008560": "메리츠금융지주에 흡수합병 (2023-04 주식교환)"}  # 0% 그대로 두는 합병
EXIT_NEXT, EXIT_RESUMED = "다음 월말에 거래", "정지 뒤 나중 월말에 거래 재개"
EXIT_DELISTED, EXIT_VANISHED = "그 전에 상장폐지 (마지막 거래일)", "정지 후 거래 없이 사라짐"
EXIT_UNKNOWN, EXIT_LAST = "2026-11까지 정지 (결과 모름)", "마지막 달 (다음 월말 없음)"
EXIT_KRX_LIQ, EXIT_ZERO = "네이버엔 없고 KRX에 정리매매 있음", "정리매매 자료 없음 → −100%"
EXIT_KINDS = [EXIT_NEXT, EXIT_RESUMED, EXIT_DELISTED, EXIT_VANISHED, EXIT_KRX_LIQ, EXIT_ZERO, EXIT_UNKNOWN, EXIT_LAST]
FEATURES_CSV = "monthly_features.csv"
CLEAN_CSV = "monthly_clean.csv"
ALL = False                     # --all: 코스피 + 코스닥 합본 (파일 이름에 _all)
KOSDAQ_FILES = {"monthly_prices.csv": "monthly_prices_kosdaq.csv", "monthly_features.csv": "monthly_features_kosdaq.csv",
                "monthly_extremes.csv": "monthly_extremes_kosdaq.csv"}
DATA_DIR = "."                  # 입력 monthly_*.csv와 결과 파일 폴더 (실시간: live_data/YYYY-MM)
CACHE_DIRS = [KRX_CACHE]        # 캐시를 읽는 순서. 새로 쓰는 캐시는 WRITE_CACHE
WRITE_CACHE = KRX_CACHE
END_LABEL = "2026-11"           # 마지막 달 (안내 문구용)
LIVE_ROOT = "live_data"


def configure_dirs(data_dir, end_month=None):
    """실시간: 입력·결과는 data_dir(live_data/YYYY-MM), 캐시는 data_dir/cache → 이전 달 → krx_cache. END_DAY는 info.json."""
    global DATA_DIR, CACHE_DIRS, WRITE_CACHE, END_DAY, END_LABEL, EXIT_UNKNOWN, EXIT_LAST, EXIT_KINDS
    folder = os.path.normpath(data_dir)
    if not re.fullmatch(rf"{LIVE_ROOT}/\d{{4}}-\d{{2}}", folder) or (end_month and folder != os.path.join(LIVE_ROOT, end_month)):
        raise SystemExit(f"실시간 폴더는 {LIVE_ROOT}/YYYY-MM(끝 달) 이어야 합니다: {data_dir}")
    info = json.load(open(os.path.join(data_dir, "info.json"), encoding="utf-8"))
    if folder != os.path.join(LIVE_ROOT, f"{info['end_month'][:4]}-{info['end_month'][4:]}"):
        raise SystemExit(f"{data_dir}/info.json의 끝 달은 {info['end_month']}")
    DATA_DIR, END_DAY = data_dir, info["end_day"]
    END_LABEL = f"{END_DAY[:4]}-{END_DAY[4:6]}"
    WRITE_CACHE = os.path.join(data_dir, "cache")
    import glob
    others = sorted((d for d in glob.glob(os.path.join(LIVE_ROOT, "*", "cache")) if os.path.normpath(d) != WRITE_CACHE), reverse=True)
    CACHE_DIRS = [WRITE_CACHE] + others + [KRX_CACHE]
    EXIT_UNKNOWN, EXIT_LAST = f"{END_LABEL}까지 정지 (결과 모름)", f"마지막 달 (다음 월말 없음)"
    EXIT_KINDS = [EXIT_NEXT, EXIT_RESUMED, EXIT_DELISTED, EXIT_VANISHED, EXIT_KRX_LIQ, EXIT_ZERO, EXIT_UNKNOWN, EXIT_LAST]


def inp(name):
    return os.path.join(DATA_DIR, name)


def out(name):
    return os.path.join(DATA_DIR, name)


def cache_file(name):
    """CACHE_DIRS에서 처음 찾은 경로 (없으면 쓰기 폴더 경로)."""
    for d in CACHE_DIRS:
        p = os.path.join(d, name)
        if os.path.exists(p):
            return p
    return os.path.join(WRITE_CACHE, name)


def research_guard():
    """연구용 폴더에서는 결과 파일을 덮어쓰지 않는다."""
    if DATA_DIR != ".":
        return
    names = [CLEAN_CSV, OUT_TYPES, OUT_EXTREMES, OUT_MISMATCH, OUT_KRX_NAVER, OUT_BLANKS, OUT_VANISHED] + ([OUT_UNNAMED] if ALL else [])
    exists = [n for n in names if os.path.exists(n)]
    if exists:
        raise SystemExit(f"연구용 결과 {exists}가 이미 있습니다. 덮어쓰지 않습니다 (실시간은 --end-month/--out).")


def configure_all():
    """합본 모드: 입력은 코스피·코스닥 CSV를 합쳐 읽고, 결과 파일 이름에 _all을 붙인다 (코스피 결과는 그대로)."""
    global ALL, OUT_UNNAMED, CLEAN_CSV, OUT_TYPES, OUT_EXTREMES, OUT_MISMATCH, OUT_KRX_NAVER, OUT_BLANKS, OUT_VANISHED, OUT_VANISHED_TODO
    ALL = True
    CLEAN_CSV = "monthly_clean_all.csv"
    OUT_TYPES, OUT_EXTREMES = "clean_share_types_all.csv", "clean_extremes_all.csv"
    OUT_MISMATCH, OUT_KRX_NAVER = "clean_cap_mismatch_all.csv", "clean_krx_vs_naver_all.csv"
    OUT_BLANKS, OUT_VANISHED, OUT_VANISHED_TODO = "clean_blank_months_all.csv", "clean_vanished_all.csv", "clean_vanished_todo_all.csv"
    OUT_UNNAMED = "clean_unnamed_all.csv"


def read_market_csv(name):
    """코스피 CSV (합본 모드면 코스닥 CSV를 아래에 붙이고 '시장' 열을 단다)."""
    kospi = pd.read_csv(inp(name), dtype={"종목코드": str}, encoding="utf-8-sig")
    if not ALL:
        return kospi
    kosdaq = pd.read_csv(inp(KOSDAQ_FILES[name]), dtype={"종목코드": str}, encoding="utf-8-sig")
    return pd.concat([kospi.assign(시장="KOSPI"), kosdaq.assign(시장="KOSDAQ")], ignore_index=True)
LOOKBACK = 12
FEATURE_COLUMNS = [f"ret_{k}" for k in range(1, LOOKBACK + 1)] + ["mom_12_1"]
LABEL_COLUMNS = ["next_ret", "next_decile", "next_delisted", "exit_date"]  # 정답 (모델 입력 금지)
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
    files = {n: os.path.join(d, n) for d in CACHE_DIRS[::-1] if os.path.isdir(d) for n in os.listdir(d)}
    for n in sorted(files):  # 날짜순: 나중 이름이 앞 이름을 덮는다
        if n.startswith("tickers_KOSPI_") or (ALL and n.startswith(("tickers_KOSDAQ_", "tickers_KONEX_"))):
            with gzip.open(files[n], "rt", encoding="utf-8") as f:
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
        out[m] = {}
        for market in (("KOSPI", "KOSDAQ") if ALL else ("KOSPI",)):
            path = cache_file(f"marketcap_{market}_{m.replace('-', '')}.json.gz")
            with gzip.open(path, "rt", encoding="utf-8") as f:
                part = json.load(f)
            assert not set(part) & set(out[m]), f"{m}: 두 시장에 같은 종목"
            out[m].update(part)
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
    research_guard()
    prices = read_market_csv(PRICES_CSV)
    extremes = read_market_csv(EXTREMES_CSV)
    assert not prices.duplicated(["월말", "종목코드"]).any(), "같은 월말·종목이 두 번 (두 시장에 동시 상장?)"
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
    types.to_csv(out(OUT_TYPES), index=False, encoding="utf-8-sig")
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
    if ALL:   # 이름 없는 종목 목록: 시장·기간과 '스팩 같은 가격 모양'(참고, 제외 기준 아님)
        un = types[types["이름"] == ""][["종목코드", "종류", "행 수"]].copy()
        g = prices.sort_values("월말").groupby("종목코드")
        info = pd.DataFrame({"시장": g["시장"].agg(lambda x: "/".join(dict.fromkeys(x))), "첫 달": g["월말"].min(),
                             "마지막 달": g["월말"].max(), "중앙 종가": g["수정종가"].median(),
                             "월 변동 중앙(%)": g["수정종가"].apply(lambda x: (x.pct_change().abs().median() or 0) * 100)})
        un = un.join(info, on="종목코드")
        un["스팩 같은 가격"] = un["중앙 종가"].between(1900, 2600) & (un["월 변동 중앙(%)"] < 1.5)
        un.to_csv(out(OUT_UNNAMED), index=False, encoding="utf-8-sig")
        print(f"이름을 못 찾은 종목 {len(un)}개 (corp_codes.csv·KRX 종목 목록 캐시에 없음) → {OUT_UNNAMED}")
        print(f"  시장별 {un['시장'].value_counts().to_dict()}, 종류(코드 기준) {un['종류'].value_counts().to_dict()}, "
              f"스팩 같은 가격(중앙 종가 1,900~2,600원, 월 변동 중앙 1.5% 미만) {int(un['스팩 같은 가격'].sum())}개")
        print(un.round(1).to_string(index=False))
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
    whole = lambda x: bool(x == x and x > 0) and abs(x - round(x)) < 2e-3 * x and round(x) >= 3  # noqa: E731  (NaN이면 아님)
    ext["정수배"] = [whole(x) or whole(1 / x) for x in r]
    ext["꼭 볼 종목"] = ext["종목코드"].isin(MUST_CHECK)
    cols = ["월말", "종목코드", "이름", "종류", "수익률(%)", "판정", "근거", "정수배", "꼭 볼 종목",
            "전월 네이버", "이번 달 네이버", "전월 KRX 종가", "이번 달 KRX 종가", "시총비", "주식수비"]
    ext[cols].to_csv(out(OUT_EXTREMES), index=False, encoding="utf-8-sig")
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
    mis.drop(columns="크기").to_csv(out(OUT_MISMATCH), index=False, encoding="utf-8-sig")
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
    print("=" * 70, f"\n4) {months[-2][:7]}, {months[-1][:7]} 월말 KRX 원래 종가 vs 네이버 수정종가")
    rows4 = []
    for m in months[-2:]:
        day = m.replace("-", "")
        for t, p in prices[prices["월말"] == m][["종목코드", "수정종가"]].itertuples(index=False):
            k = caps[m].get(t)
            if not k:
                continue
            row = {"월말": m, "종목코드": t, "이름": names.get(t, ""), "KRX 종가": k[0], "네이버": p, "비율": p / k[0]}
            if abs(p - k[0]) > 0.5:  # 다른 날짜 네이버 종가와 같은지 (날짜 어긋남 점검)
                series = [[d, c] for d, c, _ in load_daily(t)]
                days = [d for d, _ in series]
                i = days.index(day) if day in days else None
                near = [(d, c) for d, c in series[max(0, (i or 0) - 5):(i or 0) + 6]] if i is not None else []
                row["네이버 마지막 날짜"] = series[-1][0] if not i else days[i]
                row["KRX 종가와 같은 네이버 날짜(±5거래일)"] = ",".join(d for d, c in near if abs(c - k[0]) < 0.5)
            rows4.append(row)
    kn = pd.DataFrame(rows4)
    kn.to_csv(out(OUT_KRX_NAVER), index=False, encoding="utf-8-sig")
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
    path = cache_file(f"naverv_{code}_{HISTORY_START}_{END_DAY}.json.gz")
    if ALL and not os.path.exists(path):   # 코스닥 종목 (코스피로 옮긴 종목은 코스피 캐시와 종가가 같음을 확인함)
        path = cache_file(f"naverv_kosdaq_{code}_{HISTORY_START}_{END_DAY}.json.gz")
    with gzip.open(path, "rt", encoding="utf-8") as f:
        return json.load(f)


def check_volume_cache(codes):
    """5) 거래량 캐시(naverv_)의 날짜·종가가 처음 받은 종가 캐시(naver_)와 같은지."""
    bad = []
    for c in codes:
        if not os.path.exists(cache_file(f"naver_{c}_{HISTORY_START}_{END_DAY}.json.gz")):
            continue   # 코스닥은 처음부터 거래량까지 한 번에 받아서 옛 종가 캐시가 없다 (실시간 달도 없음)
        with gzip.open(cache_file(f"naver_{c}_{HISTORY_START}_{END_DAY}.json.gz"), "rt", encoding="utf-8") as f:
            old = json.load(f)
        new = load_daily(c)
        if [d for d, _ in old] != [d for d, _, _ in new] or any(abs(a[1] - b[1]) > 1e-9 for a, b in zip(old, new)):
            bad.append(c)
    return bad


def suspended_at(daily, days):  # noqa: D401
    """{날짜: 그날 정지 여부}. 네이버는 정지일을 거래량 0 행으로 준다. 그날 행이 없으면 None."""
    vol = {d: v for d, _, v in daily}
    return {d: (vol[d] == 0 if d in vol else None) for d in days}


def build(months, types, ext, mis):
    """monthly_clean.csv 만들기 (원본 CSV는 읽기만)."""
    print("=" * 70, "\nmonthly_clean.csv 만들기")
    feats = read_market_csv(FEATURES_CSV)
    prices = read_market_csv(PRICES_CSV)
    if ALL:   # 다음 월말에 두 시장 어느 목록에도 없을 때만 상장폐지 (코스닥 → 코스피 이전은 계속 거래)
        listed = {m: set(g) for m, g in prices.groupby("월말")["종목코드"]}
        mi = {m: i for i, m in enumerate(months)}
        new = [(float("nan") if mi[m] + 1 >= len(months) else float(t not in listed[months[mi[m] + 1]]))
               for t, m in zip(feats["종목코드"], feats["월말"])]
        moved = int(((feats["next_delisted"] == 1) & (pd.Series(new) == 0)).sum())
        other = int(((feats["next_delisted"] == 0) & (pd.Series(new) == 1)).sum())
        print(f"next_delisted 두 시장 합쳐 다시: 1 → 0 (다른 시장으로 이전) {moved}행, 0 → 1 {other}행")
        assert other == 0
        feats["next_delisted"] = new
    caps = cap_tables(months)
    idx = {m: i for i, m in enumerate(months)}
    codes = sorted(feats["종목코드"].unique())

    # 5) 거래량 캐시 확인
    differ = check_volume_cache(codes)
    print(f"5) 거래량 캐시 (옛 종가 캐시 있는 종목만 비교) {len(codes)}종목: 처음 받은 종가와 날짜·종가가 다른 종목 {len(differ)}개 {differ[:10]}")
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
                 ).to_csv(out(OUT_BLANKS), index=False, encoding="utf-8-sig")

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

    # 8) 빈칸 달이 과거 12개월 특징(ret_1~12 = 이번 달 포함 12개월, mom_12_1은 그 부분집합)에 들어가는 행
    def past_blank(t, m):
        i = idx[m]
        return any((t, months[i - k]) in blank for k in range(LOOKBACK) if i - k >= 0)
    pb = pd.Series([past_blank(t, m) for t, m in zip(df["종목코드"], df["월말"])], index=df.index)
    df = df[~pb]
    steps.append(("8) 과거 12개월(ret_1~12, mom_12_1)에 빈칸 달 포함", len(df)))

    # 정답 다시: 다음 월말부터 처음으로 거래가 있는 월말 종가에 판다. 그 전에 상장폐지되면 마지막 거래일 종가
    month_pos = {m[:7]: i for i, m in enumerate(months)}
    info = {t: ({d: (c, v) for d, c, v in daily_by_code[t]}, daily_by_code[t][-1][0],
                [(d, c) for d, c, v in daily_by_code[t] if v > 0]) for t in df["종목코드"].unique()}
    exits = [exit_for(info[t], idx[m], months, month_pos) for t, m in zip(df["종목코드"], df["월말"])]
    df["hold_end"] = [e[3] for e in exits]
    df["exit_kind"] = [e[0] for e in exits]
    df["exit_date"] = [e[1] for e in exits]
    entry = [info[t][0][m.replace("-", "")][0] for t, m in zip(df["종목코드"], df["월말"])]
    df["entry_close"] = entry
    df["next_ret"] = [round(e[2] / p - 1, 6) if e[2] else float("nan") for e, p in zip(exits, entry)]
    # 정지 후 거래 없이 사라진 행: 합병은 0% 그대로, 나머지는 KRX 원래 종가로 정리매매 확인 (없으면 −100%)
    missing = []
    for ix in df.index[df["exit_kind"] == EXIT_VANISHED]:
        t, m = df.at[ix, "종목코드"], df.at[ix, "월말"]
        if t in VANISHED_MERGERS:
            continue
        raw = load_krx_raw(t, m)
        if raw is None:
            missing.append((t, m))
            continue
        start = m.replace("-", "")
        base = [c for d, c, v in raw if d == start]
        after = [(d, c) for d, c, v in raw if d > start and v > 0]
        if base and after:
            d, c = after[-1]
            df.loc[ix, ["exit_kind", "exit_date", "next_ret", "hold_end"]] = [
                EXIT_KRX_LIQ, bt_dash(d), round(c / base[0] - 1, 6), month_pos[bt_dash(d)[:7]]]
        else:
            df.loc[ix, ["exit_kind", "exit_date", "next_ret", "hold_end"]] = [EXIT_ZERO, months[idx[m] + 1], -1.0, idx[m] + 1]
    if missing:
        pd.DataFrame(missing, columns=["종목코드", "월말"]).to_csv(out(OUT_VANISHED_TODO), index=False, encoding="utf-8-sig")
        raise SystemExit(f"KRX 원래 종가 캐시가 없는 행 {len(missing)}개 → {out(OUT_VANISHED_TODO)}. "
                         "먼저 같은 인자에 --fetch-vanished를 붙여 실행 (실시간: KRX Open API 일별매매정보, 연구용: pykrx)")
    hold_blank = pd.Series([any((t, months[j]) in blank for j in range(idx[m] + 1, int(e) + 1))
                            for t, m, e in zip(df["종목코드"], df["월말"], df["hold_end"])], index=df.index)
    kinds = df["exit_kind"].value_counts()
    print("\n정답 판정 (8단계 뒤 행 기준):")
    for k in EXIT_KINDS:
        print(f"  {k}: {int(kinds.get(k, 0)):,}행")

    vanished = df[df["exit_kind"].isin([EXIT_VANISHED, EXIT_KRX_LIQ, EXIT_ZERO])]
    names = dict(zip(types["종목코드"], types["이름"]))
    van = vanished[["종목코드", "월말", "exit_kind", "exit_date", "next_ret", "next_delisted"]].copy()
    van.insert(1, "이름", van["종목코드"].map(names))
    van["네이버 마지막 행"] = [bt_dash(daily_by_code[t][-1][0]) for t in van["종목코드"]]
    van["합병 메모"] = van["종목코드"].map(VANISHED_MERGERS).fillna("")
    van.to_csv(out(OUT_VANISHED), index=False, encoding="utf-8-sig")

    df = df[df["exit_kind"] != EXIT_UNKNOWN]
    steps.append((f"1) {END_LABEL}까지 정지 중이라 결과 모름", len(df)))
    df = df[~hold_blank.reindex(df.index)]
    steps.append(("1) 보유 기간에 빈칸 달(수정 누락 등)", len(df)))
    df = df[df["exit_kind"] != EXIT_LAST]
    steps.append((f"라벨 없음 (마지막 달 {END_LABEL})", len(df)))
    df = df[df[FEATURE_COLUMNS].notna().all(axis=1)]
    steps.append(("2) 과거 12개월 특징이 다 있는 행만", len(df)))

    df["flag_share_change_kept"] = [int(any((t, months[idx[m] - k]) in kept for k in range(-1, LOOKBACK) if 0 <= idx[m] - k < len(months)))
                                    for t, m in zip(df["종목코드"], df["월말"])]

    # 9) 남은 종목끼리 10분위 다시
    ranks = df.groupby("월말")["next_ret"].rank(method="first")
    sizes = df.groupby("월말")["next_ret"].transform("size")
    df["next_decile"] = ((ranks - 1) * 10 // sizes + 1).astype(int)
    checked = df.copy()
    df = df[["월말", "종목코드"] + (["시장"] if ALL else []) + FEATURE_COLUMNS + LABEL_COLUMNS + MARK_COLUMNS]
    df.to_csv(out(CLEAN_CSV), index=False, encoding="utf-8-sig")

    print("\n단계별 행 수:")
    prev = None
    for name, n in steps:
        print(f"  {name}: {n:,}행" + (f" (−{prev - n:,})" if prev is not None else ""))
        prev = n
    per_month = df.groupby("월말").size()
    print(f"\n최종 {len(df):,}행, 종목 {df['종목코드'].nunique()}개, 월 {len(per_month)}개 ({per_month.index[0]} ~ {per_month.index[-1]})")
    print("월별 종목 수 (연도별 최소/평균/최대):")
    print(per_month.groupby(per_month.index.str[:4]).agg(["min", "mean", "max"]).round(0).astype(int).T.to_string())
    k = checked.groupby("exit_kind")["next_ret"].agg(["size", "mean", "median"])
    k["mean"], k["median"] = (k["mean"] * 100).round(1), (k["median"] * 100).round(1)
    print("최종 행의 정답 종류:")
    print(k.rename(columns={"size": "행", "mean": "평균(%)", "median": "중앙(%)"}).to_string())
    print(f"표시: next_suspended=1 {int((df['next_suspended'] == 1).sum())}, flag_share_change_kept=1 {int(df['flag_share_change_kept'].sum())}, "
          f"next_delisted=1 {int((df['next_delisted'] == 1).sum())}")
    print(f"\n정지 후 한 번도 거래 없이 사라진 경우 {len(van)}행 ({van['종목코드'].nunique()}종목) → {OUT_VANISHED} (합병은 0%, 나머지는 KRX 정리매매 가격 또는 −100%)")
    print(van.to_string(index=False))

    verify(checked, feats, prices, blank, susp, months, idx, common)


def krx_raw_path(code, month_end):
    start = month_end.replace("-", "")
    end = f"{int(start[:4]) + 1}{start[4:]}"
    return cache_file(f"krxraw_{code}_{start}_{end}.json.gz"), start, end


class VanishedFetchError(SystemExit):
    """KRX 원래 종가 조회 실패. '자료 없음'(−100%)으로 처리하지 않고 멈춘다."""


def load_krx_raw(code, month_end):
    """KRX 개별종목 원래 종가 [[날짜, 종가, 거래량], ...] (월말부터 1년). 아직 안 받았으면 None.
    조회는 됐는데 자료가 없으면 [] (진짜 자료 없음). 조회 실패로 저장된 예전 캐시(note '조회 실패')면 멈춘다:
    실패를 자료 없음으로 보면 −100%가 되기 때문 (2026-12-28 수정)."""
    path, _, _ = krx_raw_path(code, month_end)
    if not os.path.exists(path):
        return None
    with gzip.open(path, "rt", encoding="utf-8") as f:
        d = json.load(f)
    if str(d.get("note", "")).startswith("조회 실패"):
        raise VanishedFetchError(f"{code} {month_end}: KRX 원래 종가 캐시가 '조회 실패'로 저장돼 있음 ({path}). "
                                 "자료 없음(−100%)으로 처리하지 않고 멈춥니다. 파일을 확인하고 지운 뒤 --fetch-vanished를 다시 실행하세요.")
    return d["rows"]


def log_received(path):
    """새로 받은 캐시 파일 이름과 받은 시각(KST)을 같은 폴더의 received.csv에 추가 (monthly_data.py와 같은 형식)."""
    import csv
    import datetime as _dt
    log = os.path.join(os.path.dirname(path), "received.csv")
    new = not os.path.exists(log)
    with open(log, "a", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        if new:
            w.writerow(["파일", "받은 시각(KST)"])
        w.writerow([os.path.basename(path), _dt.datetime.now(_dt.timezone(_dt.timedelta(hours=9))).isoformat(timespec="seconds")])


def krx_raw_query(code, start, end):
    """KRX 개별종목 시세(원래 종가) 1번 조회 → ([[날짜, 종가, 거래량], ...], 메모). 실패하면 예외 (잡지 않음)."""
    import contextlib
    import io
    with contextlib.redirect_stdout(io.StringIO()):   # 로그인 안내문(아이디 포함) 숨김
        import backtest as bt
        from pykrx.website.krx.market.core import 개별종목시세
        from pykrx.website.krx.market.ticker import get_stock_ticker_isin
    bt.set_request_timeout(bt.REQUEST_TIMEOUT)
    isin = get_stock_ticker_isin(code)
    out = 개별종목시세().read(isuCd=isin, strtDd=start, endDd=end, adjStkPrc=1)["output"]
    rows = [[r["TRD_DD"].replace("/", ""), float(r["TDD_CLSPRC"].replace(",", "")), int(r["ACC_TRDVOL"].replace(",", ""))]
            for r in out if r["TDD_CLSPRC"].replace(",", "").replace("-", "")]
    return rows, f"ISIN {isin}"


CALENDAR_CODE = "005930"   # 거래일 달력 (monthly_data.py와 같은 삼성전자 네이버 일별)


def openapi_raw_query(code, start, end):
    """실시간 경로 (2026-12-28부터): KRX Open API 일별매매정보(날짜별 전 종목)로 [[날짜, 원래 종가, 거래량], ...].
    pykrx를 쓰지 않는다. 기간은 start ~ end, 단 거래일 달력(이번 달 네이버 삼성전자 일별)의 마지막 거래일까지.
    날짜별 응답은 cache/openapi_*_bydd_trd_{날짜}에 저장돼 여러 종목이 같이 쓰고, 멈췄다 다시 실행하면 이어받는다."""
    import krx_openapi as ko
    cal = [d for d, _, _ in load_daily(CALENDAR_CODE)]
    return ko.raw_series(code, start, end, WRITE_CACHE, [d for d in CACHE_DIRS if d != WRITE_CACHE], trading_days=cal)


def fetch_vanished(query=None):
    """OUT_VANISHED_TODO의 행마다 KRX 원래 종가를 조회해 캐시 (krxraw_{코드}_{월말}_{1년 뒤}: rows [[날짜, 원래 종가, 거래량]], note).
    - 실시간 폴더(--out live_data/YYYY-MM): KRX Open API 일별매매정보 (openapi_raw_query). 연구용 폴더: 예전 pykrx (krx_raw_query).
    - 조회가 되면 결과를 저장 (빈 결과도 '조회 성공, 자료 없음'으로 저장 → 정리매매 없음 → −100%).
    - 조회가 실패하면(예외) 저장하지 않고 바로 멈춘다 (2026-12-28 수정). 실패를 '자료 없음'으로 저장하면 −100%가 되기 때문.
      다음 단계(clean_data, 채점)로 가지 않는다. 다시 실행하면 저장한 종목·날짜는 건너뛰고 이어받는다."""
    query = query or (openapi_raw_query if os.path.normpath(DATA_DIR) != "." else krx_raw_query)
    todo = pd.read_csv(out(OUT_VANISHED_TODO), dtype={"종목코드": str}, encoding="utf-8-sig")
    failed = []
    for code, m in todo[["종목코드", "월말"]].itertuples(index=False):
        path, start, end = krx_raw_path(code, m)
        if os.path.exists(path):
            print(f"  {code} {m}: 이미 받음")
            continue
        try:
            rows, note = query(code, start, end)
        except Exception as e:   # pykrx 메시지에는 아이디 등이 들어갈 수 있어 종류만 (Open API 메시지는 키를 지운 것)
            why = str(e)[:200] if type(e).__name__ == "KrxOpenApiError" else type(e).__name__
            failed.append((code, m, why))
            print(f"  {code} {m}: 조회 실패 ({why}) → 저장하지 않고 멈춤")
            break
        if not rows:
            note += " (조회 성공, 자료 없음)"
        os.makedirs(os.path.dirname(path), exist_ok=True)   # 없던 캐시는 쓰기 폴더(실시간: live_data/YYYY-MM/cache)에
        with gzip.open(path, "wt", encoding="utf-8") as f:
            json.dump({"rows": sorted(rows), "note": note}, f, ensure_ascii=False)
        log_received(path)   # 받은 시각 (LIVE_PLAN.md 8절)
        traded = [r for r in rows if r[0] > start and r[2] > 0]
        print(f"  {code} {m}: {note}, {len(rows)}행, 월말 뒤 거래 {len(traded)}일"
              + (f" ({traded[0][0]}~{traded[-1][0]}, 마지막 종가 {traded[-1][1]:,.0f})" if traded else ""))
    if failed:
        raise VanishedFetchError(f"KRX 원래 종가 조회 실패 {failed}: 저장하지 않았고 멈춥니다. "
                                 "자료 없음(−100%)으로 처리하지 않습니다. 채점하지 마세요. 같은 명령을 다시 실행하면 이어받습니다.")


def bt_dash(day):
    return f"{day[:4]}-{day[4:6]}-{day[6:]}"


def next_row_date(daily, exit_dash):
    day = exit_dash.replace("-", "")
    later = [d for d, _, _ in daily if d > day]
    return bt_dash(later[0]) if later else ""


def exit_for(info, i, months, month_pos):
    """i번째 월말에 산 행의 (종류, 판 날짜, 판 가격, 보유 마지막 달 번호).

    다음 월말부터 차례로 보며 그 월말에 거래(거래량>0)가 있으면 그 종가에 판다.
    그 월말이 네이버 일별의 마지막 날보다 뒤면 그 사이 상장폐지 → 마지막 거래일(거래량>0) 종가.
    """
    vol, last_day, trades = info   # {날짜: (종가, 거래량)}, 네이버 마지막 날, 거래량>0인 [(날짜, 종가)]
    if i + 1 >= len(months):
        return EXIT_LAST, "", None, i
    for j in range(i + 1, len(months)):
        e = months[j].replace("-", "")
        if e > last_day:   # 이 월말 전에 사라짐
            d, c = trades[-1]
            end_pos = month_pos[bt_dash(last_day)[:7]]
            kind = EXIT_VANISHED if d <= months[i].replace("-", "") else EXIT_DELISTED
            return kind, bt_dash(d), c, end_pos
        if e in vol and vol[e][1] > 0:
            return (EXIT_NEXT if j == i + 1 else EXIT_RESUMED), months[j], vol[e][0], j
    return EXIT_UNKNOWN, "", None, len(months) - 1


def verify(df, feats, prices, blank, susp, months, idx, common):
    """검증: 통과 못 하면 AssertionError."""
    orig = feats.set_index(["월말", "종목코드"])
    sub = orig.loc[list(zip(df["월말"], df["종목코드"]))]
    for c in FEATURE_COLUMNS + ["next_delisted"]:
        a, b = df[c].to_numpy(dtype=float), sub[c].to_numpy(dtype=float)
        assert ((a == b) | (pd.isna(a) & pd.isna(b))).all(), f"{c}: 원본 값과 다름"
    px = prices.set_index(["월말", "종목코드"])["수정종가"]
    assert (abs(df["entry_close"].to_numpy() - px.loc[list(zip(df["월말"], df["종목코드"]))].to_numpy()) < 1e-9).all(), "산 가격이 월말 종가와 다름"
    same = (df["exit_kind"] == EXIT_NEXT).to_numpy() & (df["next_delisted"] == 0).to_numpy()
    assert (abs(df["next_ret"].to_numpy()[same] - sub["next_ret"].to_numpy(dtype=float)[same]) < 1e-6).all(), "다음 월말 거래 행의 정답이 원본과 다름"
    assert df[FEATURE_COLUMNS].notna().all().all(), "특징 빈 값"
    assert set(df["종목코드"]) <= common, "보통주 아닌 종목"
    for t, m, kind, ex, end in zip(df["종목코드"], df["월말"], df["exit_kind"], df["exit_date"], df["hold_end"]):
        i = idx[m]
        assert not susp[(t, m)], "월말 정지 행"
        assert not any((t, months[i - k]) in blank for k in range(LOOKBACK) if i - k >= 0), "특징에 빈칸 달"
        assert kind not in (EXIT_UNKNOWN, EXIT_LAST)
        assert (ex > m) if kind != EXIT_VANISHED else (ex <= m and t in VANISHED_MERGERS), "판 날짜 순서"
        if kind == EXIT_NEXT:
            assert ex == months[i + 1]
        assert end >= (i if kind == EXIT_VANISHED else i + 1), "보유 마지막 달"
        assert kind in (EXIT_DELISTED, EXIT_VANISHED, EXIT_KRX_LIQ) or months[end] == ex, "판 월말"
        assert not any((t, months[j]) in blank for j in range(i + 1, end + 1)), "보유 기간에 빈칸 달"
    spread = df.groupby("월말")["next_decile"].value_counts().unstack().fillna(0)
    assert (spread.max(axis=1) - spread.min(axis=1)).max() <= 1, "10분위 개수 불균형"
    assert set(df["next_decile"]) == set(range(1, 11))
    assert not set(FEATURE_COLUMNS) & set(LABEL_COLUMNS + MARK_COLUMNS), "특징에 라벨·표시 열"
    assert df["next_ret"].notna().all() and not df.duplicated(["월말", "종목코드"]).any()
    print(f"\n검증 통과 ({len(df):,}행): 특징 원본 그대로·빈 값 없음, 산 가격 = 월말 종가, 다음 월말 거래 행 정답 = 원본, 보통주만, "
          "월말 정지 없음, 특징·보유 기간에 빈칸 달 없음, 판 날짜 순서, 10분위 고르게(월별 차이 ≤1), 특징에 라벨 없음")


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--all", action="store_true", help="코스피 + 코스닥 합본 (파일 이름에 _all)")
    ap.add_argument("--fetch-vanished", action="store_true",
                    help="vanished_todo의 KRX 원래 종가 조회 (실시간: KRX Open API 일별매매정보, 연구용: pykrx)")
    ap.add_argument("--end-month", metavar="YYYY-MM", help="실시간: 끝 달 (--out과 같이)")
    ap.add_argument("--out", metavar="DIR", help="실시간: live_data/YYYY-MM (입력도 이 폴더)")
    a = ap.parse_args()
    if bool(a.end_month) != bool(a.out):
        raise SystemExit("--end-month와 --out은 같이 주세요.")
    if a.all:
        configure_all()
    if a.out:
        configure_dirs(a.out, a.end_month)
    if a.fetch_vanished:
        fetch_vanished()
    else:
        main()
