"""모델 확률을 위험 필터로 쓸 수 있는지 비교 (저장된 walk-forward 예측만 쓰고 재학습 안 함).

  .venv/bin/python risk_filter.py

비교 (고정):
  기준: 그달 예측 종목 전부 동일비중
  M:    (P10 + P1) 상위 20%를 빼고 동일비중          (P = walk-forward 예측 확률)
  S:    과거 12개월 월수익률(ret_1~12) 표준편차 상위 20%를 빼고 동일비중
        (ret_1~12는 예측 파일에 없어서 monthly_clean.csv에서 월말·종목코드로 붙인다. 둘 다 그 월말까지의 정보)
비용: 매달 목표 비중(동일비중)으로 다시 맞추는 거래 전부에 매수·매도 각 0.3%.
  지난달 비중이 한 달 수익률로 흘러간 비중 → 이번 달 목표 비중의 차이만큼 사고판다. 첫 달은 전부 매수.
  교체율 = 한쪽 거래량 (Σ|목표 − 흘러간 비중| / 2).
  정답이 여러 달에 걸친 행(정지 후 매도·상장폐지)도 그 달 한 달 수익률로 넣는다 (walkforward.py와 같음).
무위험 수익률: 월말 t가 속한 달의 한국은행 기준금리 / 12. macro.csv(2015-01~)에 없는 2013-12~2014-12는
  ECOS(722Y001 한국은행 기준금리)에서 받아 base_rate_201312_201412.csv에 따로 저장 (있으면 그 파일을 씀).
샤프 = 월 (수익률 − 무위험) 평균 / 표준편차 × √12.
부트스트랩: 84개월 월별 초과수익(무위험 차감) 쌍을 BLOCK개월 블록째 (겹치는 블록, 원형) 다시 뽑아 샤프 차이의 95% 구간.
합격: 1) M 샤프 > 기준이고 (M − 기준) 95% 구간 하한 > 0, 2) (M − S) 95% 구간 하한 > 0
월말 2020-12 이후는 버린다.
"""
import csv
import math
import os

import numpy as np
import pandas as pd

from model_xgb import CLEAN_CSV, RET_COLUMNS, TEST_START
from walkforward import COST, OUT_CSV

CUT = 0.20
BLOCK = 6              # 부트스트랩 블록 길이(개월)
N_BOOT = 10000
SEED = 42
MACRO_CSV = "macro.csv"
RATE_CSV = "base_rate_201312_201412.csv"
RATE_FROM, RATE_TO = "201312", "201412"


def base_rates():
    """{YYYY-MM: 기준금리(%)}. 2013-12~2014-12는 ECOS에서 받아 따로 저장한 파일."""
    if not os.path.exists(RATE_CSV):
        import ecos
        spec = {**ecos.SERIES["base_rate"]}
        ecos.check_table(spec["stat_code"], spec["table_word"])
        spec["item_code"] = ecos.find_item(spec["stat_code"], spec["item_name"])["ITEM_CODE"]
        values = ecos.fetch_monthly(spec, RATE_FROM, RATE_TO)
        months = [ecos.shift_month(RATE_FROM, k) for k in range(13)]
        assert all(m in values for m in months), f"ECOS 기준금리 빠진 달: {[m for m in months if m not in values]}"
        with open(RATE_CSV, "w", newline="", encoding="utf-8-sig") as f:
            w = csv.writer(f)
            w.writerow(["날짜", "base_rate"])
            for m in months:
                w.writerow([f"{m[:4]}-{m[4:]}", values[m]])
        print(f"ECOS에서 기준금리 {RATE_FROM}~{RATE_TO} 받아 {RATE_CSV}에 저장")
    rates = {}
    for path in (RATE_CSV, MACRO_CSV):
        with open(path, encoding="utf-8-sig") as f:
            for r in csv.DictReader(f):
                if r["base_rate"]:
                    rates[r["날짜"]] = float(r["base_rate"])
    return rates


def keep_mask(g, column):
    """그달 column 상위 20%가 아니면 True."""
    r = g[column].rank(method="first")
    return ((r - 1) * 5 // len(g) + 1) < 5


def run(p, method):
    """달별 (총수익, 비용, 교체율)."""
    rows, drift = [], {}
    for m, g in p.groupby("월말"):
        if method == "기준":
            hold = g
        else:
            hold = g[keep_mask(g, "vol" if method == "M" else "past_std")]
        target = dict.fromkeys(hold["종목코드"], 1 / len(hold))
        codes = set(target) | set(drift)
        trades = {c: target.get(c, 0.0) - drift.get(c, 0.0) for c in codes}
        buy = sum(v for v in trades.values() if v > 0)
        sell = -sum(v for v in trades.values() if v < 0)
        cost = COST * (buy + sell)
        ret = hold["next_ret"].to_numpy()
        gross = ret.mean()
        grown = {c: target[c] * (1 + r) for c, r in zip(hold["종목코드"], ret)}
        total = sum(grown.values())
        drift = {c: v / total for c, v in grown.items()} if total > 0 else {}
        rows.append({"월말": m, "연도": g["연도"].iloc[0], "종목 수": len(hold), "총수익": gross, "비용": cost,
                     "교체율": (buy + sell) / 2, "순수익": gross - cost})
    return pd.DataFrame(rows).set_index("월말")


def sharpe(excess):
    excess = np.asarray(excess)
    sd = excess.std(ddof=1)
    return excess.mean() / sd * math.sqrt(12) if sd > 0 else float("nan")


def mdd(returns):
    wealth = np.cumprod(1 + np.asarray(returns))
    peak = np.maximum.accumulate(np.concatenate([[1.0], wealth]))[1:]
    return (wealth / peak - 1).min()


def block_bootstrap_diff(a, b, rng):
    """원형 겹침 블록 부트스트랩으로 sharpe(a) − sharpe(b)의 2.5%, 97.5% 점."""
    n = len(a)
    a, b = np.asarray(a), np.asarray(b)
    blocks = math.ceil(n / BLOCK)
    diffs = np.empty(N_BOOT)
    for k in range(N_BOOT):
        starts = rng.integers(0, n, blocks)
        idx = (starts[:, None] + np.arange(BLOCK)[None, :]).ravel()[:n] % n
        diffs[k] = sharpe(a[idx]) - sharpe(b[idx])
    return np.percentile(diffs, [2.5, 97.5])


def main():
    p = pd.read_csv(OUT_CSV, dtype={"종목코드": str}, encoding="utf-8-sig")
    dropped = int((p["월말"] >= TEST_START).sum())
    p = p[p["월말"] < TEST_START].copy()
    clean = pd.read_csv(CLEAN_CSV, dtype={"종목코드": str}, encoding="utf-8-sig",
                        usecols=["월말", "종목코드"] + RET_COLUMNS)
    clean = clean[clean["월말"] < TEST_START]
    clean["past_std"] = clean[RET_COLUMNS].std(axis=1, ddof=1)
    p = p.merge(clean[["월말", "종목코드", "past_std"]], on=["월말", "종목코드"], how="left", validate="one_to_one")
    assert p["past_std"].notna().all(), "과거 변동성 못 붙인 행"
    print(f"예측 {len(p):,}행, {p['월말'].nunique()}개월 ({p['월말'].min()} ~ {p['월말'].max()}), 2020-12 이후 버린 행 {dropped}")
    m_vs_s = p.groupby("월말").apply(lambda g: g["vol"].corr(g["past_std"], method="spearman"), include_groups=False)
    print(f"참고: 달마다 (P10+P1)과 과거 12개월 변동성의 순위상관 평균 {m_vs_s.mean():.3f}")

    rates = base_rates()
    rf = pd.Series({m: rates[m[:7]] / 100 / 12 for m in sorted(p["월말"].unique())})
    print(f"무위험: 기준금리 월말 달 값 / 12 (평균 연 {rf.mean() * 12 * 100:.2f}%)")

    res = {k: run(p, k) for k in ("기준", "M", "S")}
    rows = []
    for k, r in res.items():
        ex = r["순수익"] - rf.loc[r.index]
        n = len(r)
        rows.append({"방법": k, "월 평균 종목 수": r["종목 수"].mean(),
                     "연 수익률(%)": ((1 + r["순수익"]).prod() ** (12 / n) - 1) * 100,
                     "연 변동성(%)": r["순수익"].std(ddof=1) * math.sqrt(12) * 100,
                     "샤프": sharpe(ex), "MDD(%)": mdd(r["순수익"]) * 100,
                     "최악의 달(%)": r["순수익"].min() * 100, "최악 월말": r["순수익"].idxmin(),
                     "교체율(%)": r["교체율"].mean() * 100, "월 비용(%)": r["비용"].mean() * 100,
                     "연 수익률 비용 전(%)": ((1 + r["총수익"]).prod() ** (12 / n) - 1) * 100})
    t = pd.DataFrame(rows).set_index("방법")
    num = t.select_dtypes("number").columns
    print(f"\n=== 84개월 (비용 후, 첫 달 전부 매수 포함) ===")
    print(t.assign(**{c: t[c].map(lambda v: f"{v:.2f}") for c in num}).T.to_string())

    yearly = pd.DataFrame({k: r.assign(ex=r["순수익"] - rf.loc[r.index]).groupby("연도")["ex"].apply(sharpe)
                           for k, r in res.items()})
    print("\n연도별 샤프 (12개월씩, 연도 = 정답이 끝나는 해):")
    print(yearly.round(2).to_string())

    rng = np.random.default_rng(SEED)
    ex = {k: (r["순수익"] - rf.loc[r.index]).to_numpy() for k, r in res.items()}
    ci_mb = block_bootstrap_diff(ex["M"], ex["기준"], rng)
    ci_ms = block_bootstrap_diff(ex["M"], ex["S"], rng)
    d_mb = t.loc["M", "샤프"] - t.loc["기준", "샤프"]
    d_ms = t.loc["M", "샤프"] - t.loc["S", "샤프"]
    print(f"\n샤프 차이 (블록 {BLOCK}개월 원형 블록 부트스트랩 {N_BOOT:,}번, 시드 {SEED}):")
    print(f"  M − 기준: {d_mb:+.3f}, 95% 구간 [{ci_mb[0]:+.3f}, {ci_mb[1]:+.3f}]")
    print(f"  M − S:    {d_ms:+.3f}, 95% 구간 [{ci_ms[0]:+.3f}, {ci_ms[1]:+.3f}]")

    pass1 = d_mb > 0 and ci_mb[0] > 0
    pass2 = ci_ms[0] > 0
    print("\n합격 기준:")
    print(f"  1) 위험 필터로 쓸모 있음 (M 샤프 > 기준, 95% 구간 > 0): {'통과' if pass1 else '탈락'}")
    print(f"  2) ML을 쓸 이유 있음 (M − S 95% 구간 > 0): {'통과' if pass2 else '탈락'}")


if __name__ == "__main__":
    main()
