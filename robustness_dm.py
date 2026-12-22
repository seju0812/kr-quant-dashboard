"""DM 재현 결과(replicate_dm_predictions.csv) 견고성 확인. 재학습 안 함, 월말 2020-12 이후 버림.

  .venv/bin/python robustness_dm.py

시가총액은 예측 파일에 없어서 monthly_prices.csv의 그 월말 값만 붙인다 (그 월말까지의 정보).
'상위 10%' = 그달(또는 후보) 안 점수 10분위의 10분위, 동일가중. 비용은 교체된 비율만큼 매수·매도 각각.
시총 10분위는 그달 예측 종목들 사이에서 다시 매긴다 (1 = 가장 작음).
확인 (다른 버전은 추가하지 않음):
  1) 같은 크기끼리: 산 종목마다 같은 달·같은 시총 10분위 종목 평균을 뺀 초과수익 (비용 전/후)
  2) 소형주 단순 전략: 매달 시총 하위 10% 동일가중 vs 모델 상위 10% (둘 다 전 종목 평균 대비)
  3) 시총 하위 20%를 후보에서 빼고 점수 상위 10% vs 같은 후보 평균 (비용 전/후)
  4) 비용 매수·매도 각 0.3%, 0.5%, 1.0%일 때 초과수익과 본전 비용(= 비용 전 초과 / 월 평균 (매수+매도 비율))
  5) 초과수익(비용 전)이 가장 큰 3개월을 뺀 결과
합격: 1) 비용 전 t ≥ 2, 3) 비용 후 초과 > 0

  .venv/bin/python robustness_dm.py --all
코스피+코스닥 합본 예측(replicate_dm_predictions_all.csv)에 같은 확인 1~5. 시총은 두 시장 monthly_prices*.csv,
시총 10분위는 두 시장 합쳐 그달 다시. 참고로 상위 10%의 같은 크기 대비 초과를 산 종목의 시장별로 나눠 보여준다
(같은 상위 10% 중 코스피 종목만 / 코스닥 종목만 동일가중, 비교 기준은 합본 같은 크기 평균, 교체율도 시장별).

  .venv/bin/python robustness_dm.py --all --test
TEST_PLAN.md의 평가: test_dm_predictions_all.csv (월말 2020-12 ~ 2026-10)에 같은 계산. 맨 위에 주 판정
(같은 크기 대비 비용 전: t ≥ 2 재현됨 / 평균 > 0, t < 2 결론 보류 / 평균 ≤ 0 재현 실패), 그 아래 보조 결과
(확인 1~5, 시장별, 연도별). 보조 결과는 판정에 쓰지 않는다.
"""
import sys

import pandas as pd

from model_xgb import TEST_START, month_decile
from walkforward import t_value

PRED_CSV = "replicate_dm_predictions.csv"
PRICES_CSV = "monthly_prices.csv"
ALL_PRED_CSV = "replicate_dm_predictions_all.csv"
ALL_CLEAN_CSV = "monthly_clean_all.csv"
PRICES_KOSDAQ_CSV = "monthly_prices_kosdaq.csv"
TEST_PRED_CSV = "test_dm_predictions_all.csv"
COSTS = [0.003, 0.005, 0.010]
BASE_COST = 0.003
DROP_BEST = 3
PASS_T = 2.0


def portfolio(p, select, bench):
    """select(g) → 산 종목 행, bench(g, sel) → 그달 비교 기준 수익률(스칼라 또는 행별 Series).

    달별 (초과, 매수 비율, 매도 비율, 종목 수)."""
    rows, prev = [], set()
    for m, g in p.groupby("월말"):
        sel = select(g)
        hold = set(sel["종목코드"])
        b = bench(g, sel)
        excess = (sel["next_ret"] - b).mean()
        rows.append({"월말": m, "연도": g["연도"].iloc[0], "초과": excess, "수익": sel["next_ret"].mean(),
                     "매수": len(hold - prev) / len(hold), "매도": len(prev - hold) / len(prev) if prev else 0.0,
                     "종목 수": len(hold)})
        prev = hold
    r = pd.DataFrame(rows).set_index("월말")
    r["회전"] = r["매수"] + r["매도"]
    return r


def net(r, cost):
    return r["초과"] - cost * r["회전"]


def line(name, r, cost=BASE_COST):
    n = net(r, cost)
    return {"전략": name, "종목 수": r["종목 수"].mean(), "초과 비용 전(%p)": r["초과"].mean() * 100, "t(전)": t_value(r["초과"]),
            "초과 비용 후(%p)": n.mean() * 100, "t(후)": t_value(n), "교체율(%)": r["매수"].mean() * 100}


def show(rows):
    t = pd.DataFrame(rows).set_index("전략")
    print(t.assign(**{c: t[c].map(lambda v: f"{v:.2f}") for c in t.columns}).to_string())


def main():
    all_mode = "--all" in sys.argv
    test_mode = "--test" in sys.argv
    assert not test_mode or all_mode, "--test는 --all과 함께만 (TEST_PLAN.md)"
    pred_csv = TEST_PRED_CSV if test_mode else ALL_PRED_CSV if all_mode else PRED_CSV
    p = pd.read_csv(pred_csv, dtype={"종목코드": str}, encoding="utf-8-sig")
    if test_mode:
        assert p["월말"].min() >= TEST_START
        dropped = 0
    else:
        dropped = int((p["월말"] >= TEST_START).sum())
        p = p[p["월말"] < TEST_START].copy()
    caps = pd.concat([pd.read_csv(f, dtype={"종목코드": str}, encoding="utf-8-sig", usecols=["월말", "종목코드", "시가총액"])
                      for f in ([PRICES_CSV, PRICES_KOSDAQ_CSV] if all_mode else [PRICES_CSV])], ignore_index=True)
    p = p.merge(caps, on=["월말", "종목코드"], how="left", validate="one_to_one")
    assert p["시가총액"].notna().all()
    if all_mode:
        mk = pd.read_csv(ALL_CLEAN_CSV, dtype={"종목코드": str}, encoding="utf-8-sig", usecols=["월말", "종목코드", "시장"])
        p = p.merge(mk, on=["월말", "종목코드"], how="left", validate="one_to_one")
        assert p["시장"].notna().all()
    p["cap_dec"] = month_decile(p, "시가총액")
    p["s_dec"] = month_decile(p, "score")
    p["size_mean"] = p.groupby(["월말", "cap_dec"])["next_ret"].transform("mean")
    print(f"{pred_csv}: {len(p):,}행, {p['월말'].nunique()}개월 ({p['월말'].min()} ~ {p['월말'].max()})"
          + ("" if test_mode else f", 2020-12 이후 버린 행 {dropped}"))
    print(f"기본 비용: 매수·매도 각 {BASE_COST:.1%}")

    top = lambda g: g[g["s_dec"] == 10]  # noqa: E731
    all_mean = lambda g, sel: g["next_ret"].mean()  # noqa: E731
    model = portfolio(p, top, all_mean)
    size_adj = portfolio(p, top, lambda g, sel: sel["size_mean"])
    small = portfolio(p, lambda g: g[g["cap_dec"] == 1], all_mean)

    def ex_small_top(g):
        c = g[g["cap_dec"] > 2]
        r = c["score"].rank(method="first")
        return c[((r - 1) * 10 // len(c) + 1) == 10]
    ex_small = portfolio(p, ex_small_top, lambda g, sel: g.loc[g["cap_dec"] > 2, "next_ret"].mean())

    if test_mode:   # 주 판정 (TEST_PLAN.md 3절) — 맨 위
        x = size_adj["초과"]
        tm, mean = t_value(x), x.mean()
        verdict = "재현됨" if tm >= PASS_T else "결론 보류" if mean > 0 else "재현 실패"
        print("\n" + "=" * 70)
        print(f"주 판정: {verdict}")
        print(f"  상위 10%의 같은 크기 대비 초과수익(비용 전): 월 {mean * 100:+.2f}%p, t {tm:.2f}, {len(x)}개월"
              f" (t ≥ {PASS_T:g} 재현됨 / 평균 > 0, t < {PASS_T:g} 결론 보류 / 평균 ≤ 0 재현 실패)")
        print("=" * 70 + "\n아래는 보조 결과 (판정에 쓰지 않음)")
    print(f"\n산 종목 평균 시총 10분위: 모델 상위 10% {p.loc[p['s_dec'] == 10, 'cap_dec'].mean():.2f}, "
          f"하위 20% 뺀 상위 10% {p[p['cap_dec'] > 2].pipe(lambda c: c.loc[month_decile(c, 'score') == 10, 'cap_dec']).mean():.2f}")

    print("\n1) 같은 크기끼리 비교 (같은 달·같은 시총 10분위 평균 대비)")
    show([line("모델 상위 10% (전 종목 평균 대비, 참고)", model), line("모델 상위 10% (같은 크기 평균 대비)", size_adj)])

    print("\n2) 소형주 단순 전략 vs 모델 (전 종목 평균 대비)")
    show([line("시총 하위 10%", small), line("모델 상위 10%", model)])

    print("\n3) 시총 하위 20% 뺀 후보에서 상위 10% (같은 후보 평균 대비)")
    show([line("하위 20% 제외 후 상위 10%", ex_small)])

    print("\n4) 비용별 초과수익 (월 평균 %p, 괄호는 t) 과 본전 비용")
    rows = []
    for name, r in (("모델 상위 10% (전 종목 대비)", model), ("1) 같은 크기 대비", size_adj),
                    ("2) 시총 하위 10%", small), ("3) 하위 20% 제외 후", ex_small)):
        row = {"전략": name}
        for c in COSTS:
            n = net(r, c)
            row[f"각 {c:.1%}"] = f"{n.mean() * 100:+.2f} ({t_value(n):.2f})"
        row["본전 비용(각, %)"] = f"{r['초과'].mean() / r['회전'].mean() * 100:.2f}"
        row["월 매수+매도 비율"] = f"{r['회전'].mean():.2f}"
        rows.append(row)
    print(pd.DataFrame(rows).set_index("전략").to_string())

    print(f"\n5) 비용 전 초과수익이 가장 큰 {DROP_BEST}개월을 뺀 결과 (비용 각 {BASE_COST:.1%})")
    rows = []
    for name, r in (("모델 상위 10% (전 종목 대비)", model), ("1) 같은 크기 대비", size_adj), ("3) 하위 20% 제외 후", ex_small)):
        best = r["초과"].nlargest(DROP_BEST)
        rest = r.drop(best.index)
        n = net(r, BASE_COST).drop(best.index)
        rows.append({"전략": name, "뺀 달(초과 %p)": ", ".join(f"{m[:7]}({v * 100:+.1f})" for m, v in best.items()),
                     "비용 전": f"{rest['초과'].mean() * 100:+.2f} (t {t_value(rest['초과']):.2f})",
                     "비용 후": f"{n.mean() * 100:+.2f} (t {t_value(n):.2f})"})
    print(pd.DataFrame(rows).set_index("전략").to_string())

    if all_mode:
        print("\n참고) 상위 10%의 같은 크기 대비 초과수익을 산 종목의 시장별로 (합격 판정에 안 씀)")
        print("   상위 10% 중 시장별 평균 종목 수: " + ", ".join(
            f"{k} {v:.1f}" for k, v in p[p["s_dec"] == 10].groupby(["월말", "시장"]).size().groupby("시장").mean().items())
            + " | 그달 전체 중 비율: " + ", ".join(
            f"{k} {v:.1%}" for k, v in p.groupby("시장").size().div(len(p)).items()))
        rows = [line("합본 상위 10% 전체 (= 1)", size_adj)]
        for mkt in ("KOSPI", "KOSDAQ"):
            sub = p[p["시장"] == mkt]   # 같은 크기 평균(size_mean)은 합본 기준 그대로
            empty = int((sub.groupby("월말")["s_dec"].apply(lambda x: (x == 10).sum()) == 0).sum())
            r = portfolio(sub, top, lambda g, sel: sel["size_mean"])
            rows.append(line(f"그중 {mkt} 종목만" + (f" (빈 달 {empty})" if empty else ""), r))
        show(rows)

    if test_mode:
        print(f"\n연도별 (비용 각 {BASE_COST:.1%}, 월 평균 %p)")
        rows = []
        for y in sorted(p["연도"].unique()):
            g = p[p["연도"] == y]
            sa, md = size_adj[size_adj["연도"] == y], model[model["연도"] == y]
            dec = g.groupby(["월말", "s_dec"])["next_ret"].mean().unstack()
            spread = (dec[10] - dec[1]) * 100
            ic = g.groupby("월말").apply(lambda h: h["score"].corr(h["next_ret"], method="spearman"), include_groups=False)
            rows.append({"연도": y, "달": len(sa), "10−1": f"{spread.mean():+.2f}", "IC": f"{ic.mean():+.4f}",
                         "같은 크기 대비 비용 전": f"{sa['초과'].mean() * 100:+.2f}",
                         "같은 크기 대비 비용 후": f"{net(sa, BASE_COST).mean() * 100:+.2f}",
                         "전 종목 대비 비용 후": f"{net(md, BASE_COST).mean() * 100:+.2f}",
                         "교체율(%)": f"{md['매수'].mean() * 100:.1f}"})
        print(pd.DataFrame(rows).set_index("연도").to_string())
        return

    t1 = t_value(size_adj["초과"])
    n3 = net(ex_small, BASE_COST).mean()
    print("\n합격 기준:")
    print(f"  1) 같은 크기 대비 비용 전 t ≥ {PASS_T:g}: t {t1:.2f} → {'통과' if t1 >= PASS_T else '탈락'}")
    print(f"  3) 하위 20% 제외 후 비용 후 초과 > 0: {n3 * 100:+.2f}%p → {'통과' if n3 > 0 else '탈락'}")


if __name__ == "__main__":
    main()
