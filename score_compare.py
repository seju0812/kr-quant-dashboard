"""walk-forward 예측(walkforward_predictions.csv)으로 종목 고르는 방법 4가지 비교. 모델은 다시 학습하지 않는다.

  .venv/bin/python score_compare.py

방법 (고정, 다른 것 추가 안 함):
  A: 점수(score) 상위 10%
  B: (P10 − P1) 상위 10%
  C: 매달 (P10 + P1)로 5그룹을 나누고, 그룹마다 B 점수 상위 10%
  D: C와 같은 그룹·종목 수. 이미 가진 종목이 자기 그룹 B 점수 상위 30% 안이면 계속 보유하고 빈자리만
     그룹 B 점수 높은 순으로 채운다 (그룹마다 C가 고르는 수만큼, 계속 보유가 그보다 많으면 B 점수 높은 것부터)
'상위 10%'는 그달(또는 그룹) 안 10분위의 10분위 (walkforward.py와 같은 나누기).
성과: 동일가중, 매수·매도 각 0.3% (교체된 비율만큼), 전 종목 평균(그달 예측 종목 전체) 대비 초과.
  이긴 연도: 그 해 비용 후 누적 수익률이 전 종목 평균 누적보다 높은 해.
실제 1·10등급: 그달 예측 종목들 사이 next_ret 10분위 (파일에 등급 열이 없어서 다시 계산).
합격: 비용 후 초과수익 평균 > 0 이고 t ≥ 2.
월말 2020-12 이후 행은 (혹시 있더라도) 버린다.
"""
import math

import numpy as np
import pandas as pd

from model_xgb import TEST_START, month_decile
from walkforward import COST, OUT_CSV, t_value

GROUPS = 5
KEEP_TOP = 0.30
PASS_T = 2.0


def top_decile_in(g, column):
    """g 안에서 column 10분위의 10분위에 드는 종목코드 (B 점수 높은 순)."""
    r = g[column].rank(method="first")
    n = len(g)
    picked = g[((r - 1) * 10 // n + 1) == 10]
    return list(picked.sort_values(column, ascending=False)["종목코드"])


def vol_groups(g):
    """(P10 + P1)으로 5그룹 (1 = 변동성 예상 낮음)."""
    r = g["vol"].rank(method="first")
    return ((r - 1) * GROUPS // len(g) + 1).astype(int)


def pick(p, method):
    """{월말: [종목코드, ...]}."""
    out, prev = {}, set()
    for m, g in p.groupby("월말"):
        if method == "A":
            hold = top_decile_in(g, "score")
        elif method == "B":
            hold = top_decile_in(g, "dir")
        else:
            g = g.assign(그룹=vol_groups(g))
            hold = []
            for _, gg in g.groupby("그룹"):
                target = top_decile_in(gg, "dir")
                if method == "C":
                    hold += target
                    continue
                ranked = list(gg.sort_values("dir", ascending=False)["종목코드"])
                keep_zone = set(ranked[:max(1, math.ceil(len(ranked) * KEEP_TOP))])
                kept = [c for c in ranked if c in prev and c in keep_zone][:len(target)]
                fill = [c for c in ranked if c not in kept][:len(target) - len(kept)]
                hold += kept + fill
        out[m] = hold
        prev = set(hold)
    return out


def evaluate(p, picks):
    rows, prev = [], set()
    for m, g in p.groupby("월말"):
        hold = picks[m]
        sel = g[g["종목코드"].isin(hold)]
        assert len(sel) == len(hold)
        h = set(hold)
        bought = len(h - prev) / len(h)
        sold = len(prev - h) / len(prev) if prev else 0.0
        cost = COST * (bought + sold)
        rows.append({"월말": m, "연도": g["연도"].iloc[0], "종목 수": len(h), "수익": sel["next_ret"].mean(),
                     "전체": g["next_ret"].mean(), "교체율": bought, "비용": cost,
                     "실제1": (sel["실제등급"] == 1).mean(), "실제10": (sel["실제등급"] == 10).mean()})
        prev = h
    r = pd.DataFrame(rows)
    r["비용 후"] = r["수익"] - r["비용"]
    r["초과"] = r["수익"] - r["전체"]
    r["비용 후 초과"] = r["비용 후"] - r["전체"]
    return r


def main():
    p = pd.read_csv(OUT_CSV, dtype={"종목코드": str}, encoding="utf-8-sig")
    dropped = int((p["월말"] >= TEST_START).sum())
    p = p[p["월말"] < TEST_START].copy()
    p["실제등급"] = month_decile(p, "next_ret")
    months = p["월말"].nunique()
    print(f"{OUT_CSV}: {len(p):,}행, {months}개월 ({p['월말'].min()} ~ {p['월말'].max()}), 2020-12 이후 버린 행 {dropped}")

    table, detail = [], {}
    for method in "ABCD":
        r = evaluate(p, pick(p, method))
        detail[method] = r
        cum = lambda x: (1 + x).prod()  # noqa: E731
        years = r.groupby("연도").apply(lambda y: cum(y["비용 후"]) > cum(y["전체"]), include_groups=False)
        worst = r.loc[r["비용 후"].idxmin()]
        net, t_net = r["비용 후 초과"].mean(), t_value(r["비용 후 초과"])
        table.append({
            "방법": method, "월 평균 종목 수": r["종목 수"].mean(),
            "초과(비용 전, %p)": r["초과"].mean() * 100, "t(전)": t_value(r["초과"]),
            "초과(비용 후, %p)": net * 100, "t(후)": t_net,
            "교체율(%)": r["교체율"].mean() * 100, "월 비용(%)": r["비용"].mean() * 100,
            "월 변동성(비용 후, %)": r["비용 후"].std(ddof=1) * 100,
            "최악의 달(%)": worst["비용 후"] * 100, "최악 월말": worst["월말"],
            "이긴 연도": f"{int(years.sum())}/{len(years)}",
            "실제 1등급(%)": r["실제1"].mean() * 100, "실제 10등급(%)": r["실제10"].mean() * 100,
            "합격": "통과" if net > 0 and t_net >= PASS_T else "탈락"})
    bench = detail["A"]
    t = pd.DataFrame(table).set_index("방법")
    print(f"\n전 종목 평균: 월 {bench['전체'].mean() * 100:+.2f}%, 변동성 {bench['전체'].std(ddof=1) * 100:.2f}%, "
          f"최악의 달 {bench['전체'].min() * 100:+.2f}% ({bench.loc[bench['전체'].idxmin(), '월말']})")
    num = t.select_dtypes("number").columns
    print(t.assign(**{c: t[c].map(lambda v: f"{v:.2f}") for c in num}).T.to_string())

    print("\n연도별 비용 후 초과 (%p, 월 평균):")
    yearly = pd.DataFrame({m: d.groupby("연도")["비용 후 초과"].mean() * 100 for m, d in detail.items()})
    print(yearly.round(2).to_string())

    passed = t.index[t["합격"] == "통과"].tolist()
    print(f"\n합격 기준 (비용 후 초과 > 0, t ≥ {PASS_T:g}): " + (", ".join(passed) + " 통과" if passed else "통과한 방법 없음"))


if __name__ == "__main__":
    main()
