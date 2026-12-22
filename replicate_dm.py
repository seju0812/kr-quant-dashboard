"""Deep Momentum 논문(45개국 버전) 입력 설정을 코스피에 한 가지 설정으로 재현하고 기존 walk-forward와 나란히 비교.

  .venv/bin/python replicate_dm.py

입력 16개 (모두 그 월말까지의 정보):
  MOM1 = ret_1, MOM3/6/9/12 = 가장 최근 달을 뺀 누적수익률 Π(1 + ret_2..ret_m) − 1
  - z_MOMk  : 그달 종목들의 평균·표준편차로 표준화한 값 5개
  - mean_MOMk, std_MOMk : 그달 종목들 MOMk의 평균·표준편차 (그달 모든 종목에 같은 값) 10개
  - cap_decile : 월말 시가총액(monthly_prices.csv) 그달 10분위 1개
모델: XGBoost 10등급 분류(multi:softprob). 하이퍼파라미터는 xgboost 기본값(깊이 6, 학습률 0.3 등),
  조기 종료(검증 mlogloss, 50번)와 시드 42만 지정. 스레드 수는 재현을 위해 4로 고정 (모델 설정 아님).
점수: Σ 등급별 확률 × 학습 기간 등급별 월평균 수익률 (달마다 등급 평균 → 달 평균).
기간·나누기: walkforward.py의 windows() 그대로 (예측 연도 2014~2020, 84개월, 월말 2020-12 이후 버림).
비교 대상(기존): walkforward_predictions.csv. 기존 모델의 입력 중요도는 저장된 게 없어서 walkforward.py와 같은
  설정으로 다시 학습해 뽑는다 (예측이 저장된 것과 같은지 확인한 뒤에만 씀).
보조: 실제 수익률을 매달 상하위 1%에서 누른(윈저라이즈) 값으로 본 10−1 차이.
예측은 replicate_dm_predictions.csv에 저장.
--all: 코스피+코스닥 합본(monthly_clean_all.csv, 시가총액은 두 시장 monthly_prices*.csv)으로 같은 설정 한 번.
  표준화·그달 평균·표준편차·시총 10분위는 두 시장을 합친 그달 종목들로 계산. 비교 대상은 저장된 코스피 DM 예측.
  예측은 replicate_dm_predictions_all.csv.
--all --test: TEST_PLAN.md의 테스트 (한 번만). 같은 설정·같은 나누기로 예측 연도 2021~2026 (월말 2020-12 ~ 2026-10).
  바뀌는 것은 예측 연도와 '월말 2020-12 이후 버림'뿐. 예측은 test_dm_predictions_all.csv (이미 있으면 멈춤).
  평가는 robustness_dm.py --all --test.
"""
import os
import sys

import numpy as np
import pandas as pd
import xgboost as xgb

from model_xgb import CLEAN_CSV, EARLY_STOP, INPUT_COLUMNS, MAX_ROUNDS, PARAMS, RET_COLUMNS, TEST_START, month_decile, month_rank
from walkforward import OUT_CSV as OLD_CSV
from walkforward import YEARS, decile_table, monthly_spearman, t_value, top_portfolio, windows

PRICES_CSV = "monthly_prices.csv"
OUT_CSV = "replicate_dm_predictions.csv"
OUT_ALL_CSV = "replicate_dm_predictions_all.csv"
TEST_OUT_CSV = "test_dm_predictions_all.csv"
TEST_YEARS = range(2021, 2027)
PRICES_KOSDAQ_CSV = "monthly_prices_kosdaq.csv"
HORIZONS = [1, 3, 6, 9, 12]
MOM = [f"MOM{h}" for h in HORIZONS]
DM_INPUTS = [f"z_{m}" for m in MOM] + [f"mean_{m}" for m in MOM] + [f"std_{m}" for m in MOM] + ["cap_decile"]
DM_PARAMS = {"objective": "multi:softprob", "num_class": 10, "eval_metric": "mlogloss", "seed": 42, "nthread": 4}
WINSOR = 0.01


def add_inputs(df):
    df["MOM1"] = df["ret_1"]
    for h in HORIZONS[1:]:
        df[f"MOM{h}"] = np.prod([1 + df[f"ret_{k}"] for k in range(2, h + 1)], axis=0) - 1
    g = df.groupby("월말")
    for m in MOM:
        mean, std = g[m].transform("mean"), g[m].transform("std")
        df[f"z_{m}"] = (df[m] - mean) / std
        df[f"mean_{m}"], df[f"std_{m}"] = mean, std
    df["cap_decile"] = month_decile(df, "시가총액")
    return df


def monthly_class_mean(train):
    """학습 기간 등급별 월평균 수익률 (달마다 등급 평균 → 달 평균)."""
    return train.groupby(["월말", "next_decile"])["next_ret"].mean().groupby("next_decile").mean().reindex(range(1, 11)).to_numpy()


def walk(df, inputs, params, class_ret_fn, years=YEARS):
    """연도마다 학습·조기 종료·예측. (예측 DataFrame, 연도별 중요도 dict, 연도별 정보)."""
    preds, imps, info = [], {}, []
    for y in years:
        train, stop, pred, cuts = windows(df, y)
        dtrain = xgb.DMatrix(train[inputs], label=train["next_decile"] - 1)
        dstop = xgb.DMatrix(stop[inputs], label=stop["next_decile"] - 1)
        model = xgb.train(params, dtrain, num_boost_round=MAX_ROUNDS, evals=[(dstop, "stop")],
                          early_stopping_rounds=EARLY_STOP, verbose_eval=False)
        proba = model.predict(xgb.DMatrix(pred[inputs]), iteration_range=(0, model.best_iteration + 1))
        out = pred[["월말", "종목코드", "next_ret", "mom_12_1"]].copy()
        out["연도"] = y
        out["score"] = proba @ class_ret_fn(train)
        preds.append(out)
        gain = model.get_score(importance_type="total_gain")
        total = sum(gain.values())
        imps[y] = {c: gain.get(c, 0.0) / total for c in inputs}
        info.append((y, len(train), len(stop), len(pred), cuts, model.best_iteration + 1, model.best_score))
    return pd.concat(preds, ignore_index=True), imps, info


def winsor_spread(p):
    """실제 수익률을 그달 상하위 1%에서 누른 뒤 점수 10−1 (달별 Series, %p)."""
    q = p.groupby("월말")["next_ret"]
    lo, hi = q.transform(lambda s: s.quantile(WINSOR)), q.transform(lambda s: s.quantile(1 - WINSOR))
    w = p.assign(next_ret=p["next_ret"].clip(lo, hi))
    return decile_table(w, "score")[1]


def report_row(p):
    table, spread = decile_table(p, "score")
    ic = monthly_spearman(p, "score", "next_ret")
    port = top_portfolio(p)
    return table, spread, ic, port


def main():
    all_mode = "--all" in sys.argv   # 코스피+코스닥 합본: monthly_clean_all.csv → replicate_dm_predictions_all.csv
    test_mode = "--test" in sys.argv
    assert not test_mode or all_mode, "--test는 --all과 함께만 (TEST_PLAN.md)"
    clean_csv, out_csv = ("monthly_clean_all.csv", OUT_ALL_CSV) if all_mode else (CLEAN_CSV, OUT_CSV)
    if test_mode:
        out_csv = TEST_OUT_CSV
        assert not os.path.exists(out_csv), f"{out_csv}가 이미 있음: 테스트는 한 번만 (TEST_PLAN.md 5절)"
    df = pd.read_csv(clean_csv, dtype={"종목코드": str}, encoding="utf-8-sig")
    n_test = int((df["월말"] >= TEST_START).sum())
    if not test_mode:
        df = df[df["월말"] < TEST_START].copy()
    caps = pd.concat([pd.read_csv(f, dtype={"종목코드": str}, encoding="utf-8-sig", usecols=["월말", "종목코드", "시가총액"])
                      for f in ([PRICES_CSV, PRICES_KOSDAQ_CSV] if all_mode else [PRICES_CSV])], ignore_index=True)
    df = df.merge(caps, on=["월말", "종목코드"], how="left", validate="one_to_one")
    assert df["시가총액"].notna().all()
    df = add_inputs(df)
    assert df[DM_INPUTS].notna().all().all()
    assert not any(c.startswith(("next_", "flag_", "exit_")) for c in DM_INPUTS)
    if test_mode:
        print(f"테스트 실행: 월말 {TEST_START[:7]} 이후 {n_test:,}행 포함, 예측 연도 {TEST_YEARS[0]}~{TEST_YEARS[-1]}. "
              f"DM 설정: {DM_PARAMS}, 최대 {MAX_ROUNDS}, 조기 종료 {EARLY_STOP}")
    else:
        print(f"테스트(월말 {TEST_START[:7]} 이후) {n_test:,}행 버림. DM 설정: {DM_PARAMS}, 최대 {MAX_ROUNDS}, 조기 종료 {EARLY_STOP}")

    dm, dm_imp, dm_info = walk(df, DM_INPUTS, DM_PARAMS, monthly_class_mean, TEST_YEARS if test_mode else YEARS)
    if test_mode:
        assert dm["월말"].min() >= TEST_START
    dm.to_csv(out_csv, index=False, encoding="utf-8-sig")
    print(f"입력 {clean_csv} → 예측 {out_csv}")
    print("\n연도  학습행  조기종료행  예측행 | 경계로 뺀 행 | DM 나무 수  조기종료 logloss")
    for y, a, b, c, cuts, n, s in dm_info:
        print(f"{y}  {a:>6,}  {b:>8,}  {c:>6,} | {cuts[0]} / {cuts[1]} / {cuts[2]} | {n:>5}  {s:.4f}")

    if test_mode:
        pairs, same = (("DM 합본 테스트", dm),), None
        print(f"\n=== 테스트 {dm['월말'].nunique()}개월 ({dm['월말'].min()} ~ {dm['월말'].max()}) DM 코스피+코스닥 ===")
    elif all_mode:   # 비교: 코스피만으로 돌린 DM (저장된 예측, 다시 학습 안 함)
        old = pd.read_csv(OUT_CSV, dtype={"종목코드": str}, encoding="utf-8-sig")
        old = old[old["월말"] < TEST_START]
        names, same = ("DM 코스피", "DM 합본"), None
        print(f"\n=== 84개월 ({dm['월말'].min()} ~ {dm['월말'].max()}) DM 코스피(저장된 {OUT_CSV}) vs DM 코스피+코스닥 ===")
    else:
        old = pd.read_csv(OLD_CSV, dtype={"종목코드": str}, encoding="utf-8-sig")
        old = old[old["월말"] < TEST_START]
        assert len(old) == len(dm) and (old[["월말", "종목코드"]].to_numpy() == dm[["월말", "종목코드"]].to_numpy()).all()
        names = ("기존", "DM")

        # 기존 모델 중요도: 같은 설정으로 다시 학습해 예측이 저장된 것과 같은지 확인
        for c, out in zip(RET_COLUMNS, INPUT_COLUMNS):
            df[out] = month_rank(df, c)
        pooled = lambda tr: tr.groupby("next_decile")["next_ret"].mean().reindex(range(1, 11)).to_numpy()  # noqa: E731
        redo, old_imp, _ = walk(df, INPUT_COLUMNS, PARAMS, pooled)
        same = np.abs(redo["score"].to_numpy() - old["score"].to_numpy()).max()
        print(f"\n기존 모델 다시 학습: 저장된 점수와 최대 차이 {same:.2e}" + (" → 같음, 중요도 사용" if same < 1e-6 else " → 다름, 중요도 버림"))
        print(f"\n=== 84개월 ({dm['월말'].min()} ~ {dm['월말'].max()}) 기존(ret_1~12 순위, 깊이 3) vs DM(입력 16개, 기본값) ===")
    if not test_mode:
        pairs = ((names[0], old), (names[1], dm))
    rows = {}
    for name, p in pairs:
        rows[name] = report_row(p)
    print("점수 10분위별 다음 달 평균 수익률(%, 1 = 최하위):")
    print(pd.DataFrame({k: v[0] for k, v in rows.items()}).round(2).to_string())
    summary = []
    for name, (table, spread, ic, port) in rows.items():
        w = winsor_spread(dict(pairs)[name])
        summary.append({"모델": name, "10−1(%p)": spread.mean(), "t": t_value(spread),
                        "IC": ic.mean(), "IC t": t_value(ic), "IC 양수 달": f"{int((ic > 0).sum())}/{len(ic)}",
                        "상위10% 초과 비용 전(%p)": port["초과"].mean() * 100, "t(전)": t_value(port["초과"]),
                        "비용 후(%p)": port["비용 뺀 초과"].mean() * 100, "t(후)": t_value(port["비용 뺀 초과"]),
                        "교체율(%)": port["교체율"].mean() * 100,
                        "보조: 상하위 1% 누른 10−1(%p)": w.mean(), "보조 t": t_value(w)})
    s = pd.DataFrame(summary).set_index("모델")
    num = s.select_dtypes("number").columns
    print(s.assign(**{c: s[c].map(lambda v: f"{v:+.4f}" if c == "IC" else f"{v:.2f}") for c in num}).T.to_string())

    print("\n연도별:")
    yr = []
    for name, p in pairs:
        for y, g in p.groupby("연도"):
            _, spread, ic, port = report_row(g)
            yr.append({"연도": y, "모델": name, "10−1": spread.mean(), "IC": ic.mean(),
                       "상위10% 비용 후 초과": port["비용 뺀 초과"].mean() * 100, "교체율": port["교체율"].mean() * 100})
    yr = pd.DataFrame(yr).pivot(index="연도", columns="모델")
    print(yr.round({"10−1": 2, "IC": 4, "상위10% 비용 후 초과": 2, "교체율": 1}).to_string())

    print(f"\n입력 중요도 (total gain 비율, {len(dm_imp)}개 연도 평균, %):")
    dm_i = pd.DataFrame(dm_imp).mean(axis=1).sort_values(ascending=False) * 100
    print("DM:   " + ", ".join(f"{k} {v:.1f}" for k, v in dm_i.items()))
    if same is not None and same < 1e-6:
        old_i = pd.DataFrame(old_imp).mean(axis=1).sort_values(ascending=False) * 100
        print("기존: " + ", ".join(f"{k.replace('rank_', '')} {v:.1f}" for k, v in old_i.items()))


if __name__ == "__main__":
    main()
