"""model_xgb.py 설정 그대로 연도별 walk-forward (예측 연도 2014~2020, 84개월).

  .venv/bin/python walkforward.py

연도 Y의 행 = 정답(다음 달)이 Y년 안에 끝나는 행 = 월말이 (Y-1)-12 ~ Y-11 (model_xgb.py와 같은 나누기).
  학습:     정답이 Y-2년 말까지 끝나는 행 (월말 ~ (Y-2)-11)
  조기 종료: 월말 (Y-2)-12 ~ (Y-1)-11, 정답이 Y-1년 안에 끝나는 행
  예측:     월말 (Y-1)-12 ~ Y-11, 정답이 Y년 안에 끝나는 행
  각 구간에서 정답(exit_date)이 다음 구간으로 넘어가는 행은 뺀다 (개수 출력).
  월말 2020-12 이후(테스트)는 읽자마자 버린다.
모델 설정(PARAMS, 최대 나무 수, 조기 종료)과 입력(ret_1~12 그달 순위)은 model_xgb.py에서 그대로 가져온다.

결과(84개월 전체·연도별):
  - 점수 / 12-1 모멘텀 10분위별 다음 달 평균 수익률, 10-1 차이와 t값 (달마다 분위 평균 → 달 평균, t = 평균 / (표준편차/√달 수))
  - IC: 달마다 점수와 다음 달 수익률의 순위상관(스피어만) → 평균과 t값
  - 방향 vs 변동성: (P10 − P1) vs 수익률, (P10 + P1) vs |수익률| 의 달별 순위상관 평균과 t값
  - 상위 10% 동일가중 매수: 그달 전 종목 평균 대비 초과수익, 월 교체율, 매수·매도 각 0.3% 비용 뺀 결과
    (정답이 여러 달에 걸친 행(정지 후 매도)도 한 달 수익률처럼 그 달에 넣는다)
예측 결과는 walkforward_predictions.csv에 저장.
"""
import math

import numpy as np
import pandas as pd
import xgboost as xgb

from model_xgb import (CLEAN_CSV, EARLY_STOP, INPUT_COLUMNS, MAX_ROUNDS, PARAMS, RET_COLUMNS, TEST_START,
                       month_decile, month_rank)

YEARS = range(2014, 2021)
COST = 0.003          # 매수·매도 각각
TOP = 10              # 상위 10분위 매수
OUT_CSV = "walkforward_predictions.csv"


def t_value(x):
    x = pd.Series(x).dropna()
    return x.mean() / (x.std(ddof=1) / math.sqrt(len(x))) if len(x) > 1 and x.std(ddof=1) > 0 else float("nan")


def windows(df, y):
    """(학습, 조기 종료, 예측, 경계로 뺀 행 수 3개)."""
    def part(month_from, month_to, label_end):
        inside = (df["월말"] >= month_from) & (df["월말"] <= month_to)
        keep = inside & (df["exit_date"] <= label_end)
        return df[keep], int((inside & ~keep).sum())
    train, c1 = part("0000", f"{y - 2}-11-31", f"{y - 2}-12-31")
    stop, c2 = part(f"{y - 2}-12-01", f"{y - 1}-11-31", f"{y - 1}-12-31")
    pred, c3 = part(f"{y - 1}-12-01", f"{y}-11-31", f"{y}-12-31")
    return train, stop, pred, (c1, c2, c3)


def monthly_spearman(df, a, b):
    return df.groupby("월말").apply(lambda g: g[a].corr(g[b], method="spearman"), include_groups=False)


def decile_table(df, column):
    """(분위별 달 평균 수익률 %, 10−1 달별 차이 Series)."""
    by_month = df.assign(분위=month_decile(df, column)).groupby(["월말", "분위"])["next_ret"].mean().unstack()
    return by_month.mean() * 100, (by_month[10] - by_month[1]) * 100


def top_portfolio(df):
    """상위 10% 동일가중: 달별 (상위 평균, 전체 평균, 교체율, 비용)."""
    rows, prev = [], set()
    d = df.assign(분위=month_decile(df, "score"))
    for m, g in d.groupby("월말"):
        hold = set(g.loc[g["분위"] == TOP, "종목코드"])
        bought = len(hold - prev) / len(hold)
        sold = len(prev - hold) / len(prev) if prev else 0.0
        rows.append({"월말": m, "상위": g.loc[g["분위"] == TOP, "next_ret"].mean(), "전체": g["next_ret"].mean(),
                     "교체율": bought, "비용": COST * (bought + sold)})
        prev = hold
    p = pd.DataFrame(rows).set_index("월말")
    p["초과"] = p["상위"] - p["전체"]
    p["비용 뺀 초과"] = p["초과"] - p["비용"]
    p["비용 뺀 상위"] = p["상위"] - p["비용"]
    return p


def summarize(pred, label):
    """한 기간(전체 또는 연도)의 요약 한 줄."""
    _, s = decile_table(pred, "score")
    _, mo = decile_table(pred, "mom_12_1")
    ic = monthly_spearman(pred, "score", "next_ret")
    dr = monthly_spearman(pred, "dir", "next_ret")
    vo = monthly_spearman(pred, "vol", "abs_ret")
    p = top_portfolio(pred)
    return {"기간": label, "달": pred["월말"].nunique(),
            "점수 10−1(%p)": s.mean(), "t": t_value(s),
            "모멘텀 10−1(%p)": mo.mean(), "t ": t_value(mo),
            "IC": ic.mean(), "IC t": t_value(ic),
            "방향 상관": dr.mean(), "방향 t": t_value(dr),
            "변동성 상관": vo.mean(), "변동성 t": t_value(vo),
            "상위10% 초과(%)": p["초과"].mean() * 100, "초과 t": t_value(p["초과"]),
            "교체율(%)": p["교체율"].mean() * 100,
            "비용 뺀 초과(%)": p["비용 뺀 초과"].mean() * 100, "비용 뺀 t": t_value(p["비용 뺀 초과"])}


def main():
    df = pd.read_csv(CLEAN_CSV, dtype={"종목코드": str}, encoding="utf-8-sig")
    n_test = int((df["월말"] >= TEST_START).sum())
    df = df[df["월말"] < TEST_START].copy()   # 테스트 구간은 버린다
    for c, out in zip(RET_COLUMNS, INPUT_COLUMNS):
        df[out] = month_rank(df, c)
    print(f"테스트(월말 {TEST_START[:7]} 이후) {n_test:,}행은 읽자마자 버림. 설정: {PARAMS}, 최대 {MAX_ROUNDS}, 조기 종료 {EARLY_STOP}")

    preds, cut_rows = [], []
    print("\n연도  학습행  조기종료행  예측행 (월말 범위)        | 경계로 뺀 행: 학습 / 조기종료 / 예측 | 나무 수  조기종료 logloss")
    for y in YEARS:
        train, stop, pred, cuts = windows(df, y)
        assert train["exit_date"].max() <= stop["월말"].min() and stop["exit_date"].max() <= pred["월말"].min()
        assert pred["월말"].max() < TEST_START
        dtrain = xgb.DMatrix(train[INPUT_COLUMNS], label=train["next_decile"] - 1)
        dstop = xgb.DMatrix(stop[INPUT_COLUMNS], label=stop["next_decile"] - 1)
        model = xgb.train(PARAMS, dtrain, num_boost_round=MAX_ROUNDS, evals=[(dstop, "stop")],
                          early_stopping_rounds=EARLY_STOP, verbose_eval=False)
        proba = model.predict(xgb.DMatrix(pred[INPUT_COLUMNS]), iteration_range=(0, model.best_iteration + 1))
        class_ret = train.groupby("next_decile")["next_ret"].mean().reindex(range(1, 11)).to_numpy()
        out = pred[["월말", "종목코드", "next_ret", "mom_12_1"]].copy()
        out["연도"] = y
        out["score"] = proba @ class_ret
        out["p1"], out["p10"] = proba[:, 0], proba[:, 9]
        preds.append(out)
        cut_rows.append(cuts)
        print(f"{y}  {len(train):>6,}  {len(stop):>8,}  {len(pred):>6,} ({pred['월말'].min()}~{pred['월말'].max()}) | "
              f"{cuts[0]:>4} / {cuts[1]:>4} / {cuts[2]:>4} | {model.best_iteration + 1:>5}  {model.best_score:.4f}")

    p = pd.concat(preds, ignore_index=True)
    p["dir"], p["vol"], p["abs_ret"] = p["p10"] - p["p1"], p["p10"] + p["p1"], p["next_ret"].abs()
    p.to_csv(OUT_CSV, index=False, encoding="utf-8-sig")
    total_cuts = np.sum(cut_rows, axis=0)
    print(f"경계로 뺀 행 합계: 학습 {total_cuts[0]}, 조기 종료 {total_cuts[1]}, 예측 {total_cuts[2]}"
          " (학습은 해마다 다시 세서 겹침)")

    print(f"\n=== 84개월 전체 ({p['월말'].min()} ~ {p['월말'].max()}, {p['월말'].nunique()}개월, {len(p):,}행) ===")
    s, s_spread = decile_table(p, "score")
    mo, mo_spread = decile_table(p, "mom_12_1")
    table = pd.DataFrame({"점수": s, "12-1 모멘텀": mo}).round(2)
    table.index.name = "분위"
    print("10분위별 다음 달 평균 수익률(%, 1 = 최하위):")
    print(table.to_string())
    print(f"10−1: 점수 {s_spread.mean():+.2f}%p (t {t_value(s_spread):.2f}), 12-1 모멘텀 {mo_spread.mean():+.2f}%p (t {t_value(mo_spread):.2f})")
    ic = monthly_spearman(p, "score", "next_ret")
    dr = monthly_spearman(p, "dir", "next_ret")
    vo = monthly_spearman(p, "vol", "abs_ret")
    print(f"IC (점수 vs 다음 달 수익률): 평균 {ic.mean():+.4f}, t {t_value(ic):.2f}, 양수인 달 {int((ic > 0).sum())}/{len(ic)}")
    print(f"방향: (P10 − P1) vs 수익률 순위상관 평균 {dr.mean():+.4f}, t {t_value(dr):.2f}")
    print(f"변동성: (P10 + P1) vs |수익률| 순위상관 평균 {vo.mean():+.4f}, t {t_value(vo):.2f}")
    port = top_portfolio(p)
    cum = lambda r: (1 + r).prod() - 1  # noqa: E731
    print(f"상위 10% 매수 (달마다 약 {int(p.groupby('월말').size().mean() / 10)}종목):")
    print(f"  월평균 상위 {port['상위'].mean() * 100:+.2f}%, 전 종목 평균 {port['전체'].mean() * 100:+.2f}%, "
          f"초과 {port['초과'].mean() * 100:+.2f}%p (t {t_value(port['초과']):.2f})")
    print(f"  월 평균 교체율 {port['교체율'].mean() * 100:.1f}% (첫 달 100% 포함), 월 평균 비용 {port['비용'].mean() * 100:.2f}%")
    print(f"  비용 뺀 초과 {port['비용 뺀 초과'].mean() * 100:+.2f}%p (t {t_value(port['비용 뺀 초과']):.2f})")
    print(f"  84개월 누적: 상위(비용 전) {cum(port['상위']) * 100:+.1f}%, 상위(비용 후) {cum(port['비용 뺀 상위']) * 100:+.1f}%, "
          f"전 종목 평균 {cum(port['전체']) * 100:+.1f}%")

    print("\n=== 연도별 (정답이 그 해에 끝나는 행) ===")
    rows = [summarize(g, str(y)) for y, g in p.groupby("연도")] + [summarize(p, "전체")]
    yearly = pd.DataFrame(rows).set_index("기간")
    fmt = {c: (lambda v: f"{v:+.4f}") if c in ("IC", "방향 상관", "변동성 상관") else (lambda v: f"{v:.2f}") for c in yearly.columns}
    fmt["달"] = lambda v: f"{int(v)}"
    print(yearly.apply(lambda col: col.map(fmt[col.name])).to_string())


if __name__ == "__main__":
    main()
