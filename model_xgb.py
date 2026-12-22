"""첫 딥 모멘텀 모델: XGBoost로 다음 달 수익률 10분위 확률 예측 (검증 결과만 출력).

  .venv/bin/python model_xgb.py

데이터: monthly_clean.csv (clean_data.py가 만든 것)
입력: ret_1 ~ ret_12를 그달 종목들 사이 순위(0 = 최하위, 1 = 최상위)로 바꾼 값 12개만.
      next_*, flag_*, exit_date, mom_12_1은 입력에 넣지 않는다 (mom_12_1은 비교용으로만 씀).
출력: 다음 달 10분위(1~10) 확률 (multi:softprob)
나누기 (정답이 끝나는 날 exit_date 기준, 경계에 걸친 행은 버린다):
  학습: exit_date가 2018-12 안에 끝난 행
  검증: 월말이 2018-12 ~ 2020-11이고 exit_date가 2020-12 안에 끝난 행
  테스트: 월말 2020-12 이후 → 이 파일은 예측도 채점도 하지 않는다 (읽자마자 버림)
설정: max_depth 3, 학습률 0.05, 시드 고정, 검증 mlogloss로 조기 종료. 설정 탐색은 하지 않는다.
점수 = Σ 등급별 확률 × 학습 기간의 등급별 평균 다음 달 수익률
"""
import math

import numpy as np
import pandas as pd
import xgboost as xgb

CLEAN_CSV = "monthly_clean.csv"
LOOKBACK = 12
RET_COLUMNS = [f"ret_{k}" for k in range(1, LOOKBACK + 1)]
INPUT_COLUMNS = [f"rank_{c}" for c in RET_COLUMNS]
FORBIDDEN = ("next_", "flag_", "exit_", "mom_")
TRAIN_LABEL_END = "2018-12-31"
VALID_START, VALID_END, VALID_LABEL_END = "2018-12-01", "2020-11-30", "2020-12-31"
TEST_START = "2020-12-01"
SEED = 42
PARAMS = {
    "objective": "multi:softprob", "num_class": 10, "eval_metric": "mlogloss",
    "max_depth": 3, "eta": 0.05, "seed": SEED, "tree_method": "hist", "nthread": 4,
}
MAX_ROUNDS = 3000
EARLY_STOP = 50


def month_rank(df, column):
    """그달 종목들 사이 순위를 0~1로 (동점은 평균 순위)."""
    r = df.groupby("월말")[column].rank(method="average")
    n = df.groupby("월말")[column].transform("size")
    return (r - 1) / (n - 1)


def month_decile(df, column):
    """그달 안에서 column 값 10분위 (1 = 최하위)."""
    r = df.groupby("월말")[column].rank(method="first")
    n = df.groupby("월말")[column].transform("size")
    return ((r - 1) * 10 // n + 1).astype(int)


def decile_returns(df, column):
    """column 10분위별 다음 달 평균 수익률 (%): 달마다 분위 평균 → 달 평균."""
    d = df.assign(분위=month_decile(df, column))
    by_month = d.groupby(["월말", "분위"])["next_ret"].mean().unstack()
    return by_month.mean() * 100


def main():
    df = pd.read_csv(CLEAN_CSV, dtype={"종목코드": str}, encoding="utf-8-sig")
    total = len(df)
    test = df["월말"] >= TEST_START
    n_test = int(test.sum())
    df = df[~test].copy()   # 테스트 구간은 여기서 버린다

    for c, out in zip(RET_COLUMNS, INPUT_COLUMNS):
        df[out] = month_rank(df, c)
    assert not any(c.startswith(FORBIDDEN) for c in INPUT_COLUMNS)

    train = df[df["exit_date"] <= TRAIN_LABEL_END]
    train_cut = df[(df["월말"] < VALID_START) & (df["exit_date"] > TRAIN_LABEL_END)]
    in_valid = (df["월말"] >= VALID_START) & (df["월말"] <= VALID_END)
    valid = df[in_valid & (df["exit_date"] <= VALID_LABEL_END)]
    valid_cut = df[in_valid & (df["exit_date"] > VALID_LABEL_END)]
    assert len(train) + len(train_cut) + len(valid) + len(valid_cut) == len(df)
    assert train["exit_date"].max() <= valid["월말"].min(), "학습 정답이 검증 시작 뒤까지 이어짐"

    print(f"monthly_clean.csv {total:,}행 → 테스트(월말 {TEST_START[:7]} 이후, 손대지 않음) {n_test:,}행 제외")
    print(f"학습: {len(train):,}행 (월말 {train['월말'].min()} ~ {train['월말'].max()}, 정답 끝 ≤ {train['exit_date'].max()})")
    print(f"  경계로 빠짐: 월말이 {VALID_START[:7]} 전인데 정답이 {TRAIN_LABEL_END[:7]} 뒤에 끝남 {len(train_cut):,}행"
          f" (월말 {', '.join(sorted(train_cut['월말'].unique()))})")
    print(f"검증: {len(valid):,}행 (월말 {valid['월말'].min()} ~ {valid['월말'].max()}, 정답 끝 ≤ {valid['exit_date'].max()})")
    print(f"  경계로 빠짐: 정답이 {VALID_LABEL_END[:7]} 뒤에 끝남 {len(valid_cut):,}행")

    dtrain = xgb.DMatrix(train[INPUT_COLUMNS], label=train["next_decile"] - 1)
    dvalid = xgb.DMatrix(valid[INPUT_COLUMNS], label=valid["next_decile"] - 1)
    model = xgb.train(PARAMS, dtrain, num_boost_round=MAX_ROUNDS, evals=[(dvalid, "valid")],
                      early_stopping_rounds=EARLY_STOP, verbose_eval=False)
    best = model.best_iteration
    proba = model.predict(dvalid, iteration_range=(0, best + 1))

    # 점수: 등급별 확률 × 학습 기간 등급별 평균 수익률
    class_ret = train.groupby("next_decile")["next_ret"].mean().reindex(range(1, 11)).to_numpy()
    valid = valid.assign(score=proba @ class_ret, mom=valid["mom_12_1"])

    y = valid["next_decile"].to_numpy() - 1
    logloss = -np.mean(np.log(np.clip(proba[np.arange(len(y)), y], 1e-15, 1)))
    print(f"\n조기 종료: {best + 1}번째 나무에서 최고 (최대 {MAX_ROUNDS}, {EARLY_STOP}번 개선 없으면 멈춤)")
    print(f"검증 logloss {logloss:.4f}  (찍기 기준 ln 10 = {math.log(10):.4f}, 차이 {logloss - math.log(10):+.4f})")
    print(f"학습 기간 등급별 평균 수익률(%): " + ", ".join(f"{k}:{v * 100:.2f}" for k, v in zip(range(1, 11), class_ret)))

    table = pd.DataFrame({"점수 10분위": decile_returns(valid, "score"), "12-1 모멘텀 10분위": decile_returns(valid, "mom")})
    table.index.name = "분위"
    print(f"\n검증 기간 10분위별 다음 달 평균 수익률(%) (달마다 분위 평균 → {valid['월말'].nunique()}개월 평균, 1 = 최하위)")
    print(table.round(2).to_string())
    spread = table.loc[10] - table.loc[1]
    print("10분위 − 1분위: " + ", ".join(f"{c} {v:+.2f}%p" for c, v in spread.items()))

    print(f"\n검증 행 평균 확률: 1등급 {proba[:, 0].mean():.4f}, 10등급 {proba[:, 9].mean():.4f} (기준 0.1)")


if __name__ == "__main__":
    main()
