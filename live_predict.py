"""월별 실시간 예측 (LIVE_PLAN.md). 모델은 replicate_dm.py --all 설정 그대로.

  .venv/bin/python live_predict.py --month 2026-12 --data live_data/2026-12   # 그달 월말 예측 → live/예측_2026-12.csv (이미 있으면 멈춤)
  .venv/bin/python live_predict.py --verify 2026-10     # 검증만: 저장된 test_dm_predictions_all.csv와 점수 비교, 아무것도 저장 안 함

이 스크립트는 데이터를 받지 않는다. 그달 월말까지의 데이터(monthly_*.csv, clean_*_all.csv, krx_cache의 네이버 일별 캐시)가
먼저 준비돼 있어야 한다 (LIVE_PLAN.md 6절). 입력 파일 위치는 --data DIR (파일 이름은 연구용과 같음).
--month는 --data live_data/YYYY-MM이 필요하다 (연구용 파일로 예측하지 않음). --verify는 연구용 파일(현재 폴더)을 읽는다.

모델 (예측 연도 Y = 그달이 12월이면 다음 해, 아니면 그해. walkforward.windows와 같은 나누기):
  학습 = 월말 ~ (Y−2)-11, 조기 종료 = (Y−2)-12 ~ (Y−1)-11 (monthly_clean_all.csv, 정답 있는 행).
  입력 16개·XGBoost 설정·점수(Σ 등급 확률 × 학습 기간 등급별 월평균 수익률)는 replicate_dm.py 함수 그대로.
  연도 Y의 모델은 그해 첫 예측 때 한 번 학습해 live/models/에 저장하고, 그해 나머지 달은 저장된 모델을 쓴다
  (나중에 데이터가 바뀌어도 그해 모델은 바뀌지 않음).
예측 대상 (그달 월말 행): monthly_clean_all.csv를 만드는 clean_data.py 규칙 중 정답이 필요 없는 것만 적용한다.
  1) 보통주만 (clean_share_types_all.csv)  6) 월말 거래정지 제외 (네이버 일별 거래량 0 또는 행 없음)
  8) 과거 12개월(ret_1~12)에 빈칸 달(clean_blank_months_all.csv) 포함 제외   그리고 과거 12개월 특징이 다 있는 행.
  정답에 기대는 제외(다음 달 결과 모름, 보유 기간 빈칸 달)는 그달에는 알 수 없어서 하지 않는다 (LIVE_PLAN.md 한계).
저장 (live/예측_YYYY-MM.csv): 종목코드, 종목명, 점수 등급(그달 10분위, 10 = 가장 높음), A 보유, B 보유 (1/0).
  가격·시가총액·점수 값은 넣지 않는다.
  A = 점수 등급 10.  B = 등급 10이면 사고, 이미 B로 갖고 있으면 등급 9 이상인 동안 유지 (상위 20% 밖이면 판다).
  live/log.csv에 생성 시각·모델 정보를 한 줄 추가한다 (기존 줄은 고치지 않음).
"""
import argparse
import datetime as dt
import json
import os

import numpy as np
import pandas as pd
import xgboost as xgb

import clean_data as cd
from model_xgb import EARLY_STOP, MAX_ROUNDS, month_decile
from replicate_dm import DM_INPUTS, DM_PARAMS, add_inputs, monthly_class_mean
from walkforward import windows

LIVE_DIR = "live"
MODEL_DIR = os.path.join(LIVE_DIR, "models")
LOG_CSV = os.path.join(LIVE_DIR, "log.csv")
FIRST_MONTH = "2026-12"          # 첫 실시간 예측 달 (LIVE_PLAN.md)
KST = dt.timezone(dt.timedelta(hours=9))
FILES = {"clean": "monthly_clean_all.csv", "feat_kospi": "monthly_features.csv", "feat_kosdaq": "monthly_features_kosdaq.csv",
         "price_kospi": "monthly_prices.csv", "price_kosdaq": "monthly_prices_kosdaq.csv",
         "types": "clean_share_types_all.csv", "blanks": "clean_blank_months_all.csv"}
OUT_COLUMNS = ["종목코드", "종목명", "점수 등급", "A 보유", "B 보유"]


def read(data, key, **kw):
    return pd.read_csv(os.path.join(data, FILES[key]), dtype={"종목코드": str}, encoding="utf-8-sig", **kw)


def prediction_year(month):
    y, m = int(month[:4]), int(month[5:7])
    return y + 1 if m == 12 else y


def prev_month(month):
    p = pd.Period(month, "M") - 1
    return f"{p.year}-{p.month:02d}"


def caps(data):
    return pd.concat([read(data, k, usecols=["월말", "종목코드", "시가총액"]) for k in ("price_kospi", "price_kosdaq")],
                     ignore_index=True)


def training_frame(data):
    """replicate_dm.py main() --all과 같은 준비: 정답 있는 행 + 시가총액 + 입력 16개."""
    df = read(data, "clean")
    df = df.merge(caps(data), on=["월말", "종목코드"], how="left", validate="one_to_one")
    assert df["시가총액"].notna().all()
    df = add_inputs(df)
    assert df[DM_INPUTS].notna().all().all()
    return df


def train(df, y):
    """replicate_dm.walk()의 한 해와 같은 학습. (모델, 등급별 수익률, 정보)."""
    tr, stop, _, cuts = windows(df, y)
    model = xgb.train(DM_PARAMS, xgb.DMatrix(tr[DM_INPUTS], label=tr["next_decile"] - 1), num_boost_round=MAX_ROUNDS,
                      evals=[(xgb.DMatrix(stop[DM_INPUTS], label=stop["next_decile"] - 1), "stop")],
                      early_stopping_rounds=EARLY_STOP, verbose_eval=False)
    info = {"예측 연도": y, "학습 행": len(tr), "조기 종료 행": len(stop), "학습 월말": [tr["월말"].min(), tr["월말"].max()],
            "조기 종료 월말": [stop["월말"].min(), stop["월말"].max()], "경계로 뺀 행": list(cuts[:2]),
            "나무 수": model.best_iteration + 1, "조기 종료 logloss": model.best_score}
    return model, monthly_class_mean(tr), info


def year_model(data, y):
    """연도 y 모델: live/models에 있으면 읽고, 없으면 학습해 저장 (그해 첫 예측 때 한 번)."""
    path, meta = os.path.join(MODEL_DIR, f"dm_{y}.json"), os.path.join(MODEL_DIR, f"dm_{y}_info.json")
    if os.path.exists(path):
        model = xgb.Booster()
        model.load_model(path)
        info = json.load(open(meta, encoding="utf-8"))
        return model, np.array(info["등급별 수익률"]), info
    model, class_ret, info = train(training_frame(data), y)
    os.makedirs(MODEL_DIR, exist_ok=True)
    model.save_model(path)
    info["등급별 수익률"] = list(map(float, class_ret))
    info["학습 시각"] = dt.datetime.now(KST).isoformat(timespec="seconds")
    json.dump(info, open(meta, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    return model, class_ret, info


def live_rows(data, month):
    """그달 월말 예측 대상 (정답이 필요 없는 clean_data 규칙만). (행, 단계별 개수)."""
    cd.configure_all()
    if os.path.normpath(data) != ".":   # 실시간 폴더: 그 달 END_DAY와 캐시 순서 (live_data/YYYY-MM/info.json)
        cd.configure_dirs(data)
    feats = pd.concat([read(data, "feat_kospi").assign(시장="KOSPI"), read(data, "feat_kosdaq").assign(시장="KOSDAQ")],
                      ignore_index=True)
    months = sorted(feats["월말"].unique())
    end = [m for m in months if m[:7] == month]
    assert len(end) == 1, f"{month} 월말이 monthly_features에 없음 (데이터 먼저)"
    end = end[0]
    i = months.index(end)
    df = feats[feats["월말"] == end].copy()
    steps = [("그달 행 (monthly_features 두 시장)", len(df))]
    types = read(data, "types")
    common = set(types.loc[types["종류"] == "보통주", "종목코드"])
    df = df[df["종목코드"].isin(common)]
    steps.append(("1) 보통주만", len(df)))
    day = end.replace("-", "")
    susp = {t: cd.suspended_at(cd.load_daily(t), [day])[day] is not False for t in df["종목코드"]}
    df = df[~df["종목코드"].map(susp)]
    steps.append(("6) 월말 거래정지 제외", len(df)))
    blanks = read(data, "blanks")
    past = set(months[max(0, i - cd.LOOKBACK + 1):i + 1])
    bad = set(blanks.loc[blanks["월말"].isin(past), "종목코드"])
    df = df[~df["종목코드"].isin(bad)]
    steps.append(("8) 과거 12개월에 빈칸 달", len(df)))
    df = df[df[cd.FEATURE_COLUMNS].notna().all(axis=1)]
    steps.append(("과거 12개월 특징이 다 있는 행", len(df)))
    df = df.merge(caps(data), on=["월말", "종목코드"], how="left", validate="one_to_one")
    assert df["시가총액"].notna().all(), "시가총액 없는 행"
    df["종목명"] = df["종목코드"].map(dict(zip(types["종목코드"], types["이름"])))
    return df.drop(columns=["next_ret", "next_decile", "next_delisted"]), steps


def score(rows, model, class_ret, n_trees):
    x = add_inputs(rows.copy())
    assert x[DM_INPUTS].notna().all().all()
    proba = model.predict(xgb.DMatrix(x[DM_INPUTS]), iteration_range=(0, n_trees))
    x["score"] = proba @ class_ret
    return x


def verify(data, month):
    """저장된 테스트 예측과 같은 점수인지 (그달 행은 monthly_clean_all.csv의 행 그대로). 저장하지 않음."""
    y = prediction_year(month)
    df = training_frame(data)
    model, class_ret, info = train(df, y)
    rows = df[df["월말"].str[:7] == month]
    got = score(rows.drop(columns=DM_INPUTS), model, class_ret, info["나무 수"])
    saved = pd.read_csv("test_dm_predictions_all.csv", dtype={"종목코드": str}, encoding="utf-8-sig")
    saved = saved[saved["월말"].str[:7] == month]
    m = got.merge(saved, on=["월말", "종목코드"], how="outer", suffixes=("", "_저장"), indicator=True)
    print(f"검증 {month}: 예측 연도 {y}, 학습 {info['학습 행']:,}행 {info['학습 월말']}, 조기 종료 {info['조기 종료 행']:,}행 "
          f"{info['조기 종료 월말']}, 나무 {info['나무 수']}개")
    print(f"  종목: 다시 만든 것 {len(got)}, 저장된 것 {len(saved)}, 양쪽 다 {int((m['_merge'] == 'both').sum())}")
    both = m[m["_merge"] == "both"]
    diff = (both["score"] - both["score_저장"]).abs()
    print(f"  점수 최대 차이 {diff.max():.3e}, 완전히 같은 행 {int((diff == 0).sum())}/{len(both)}")
    dec_same = (month_decile(both, "score") == month_decile(both, "score_저장")).all()
    print(f"  점수 등급(10분위) 모두 같음: {dec_same}")

    live, steps = live_rows(data, month)   # 실시간 규칙으로 만든 그달 대상과 비교 (점수·성과는 계산하지 않음)
    print("  실시간 규칙으로 만든 그달 대상: " + " → ".join(f"{k} {n:,}" for k, n in steps))
    a, b = set(live["종목코드"]), set(rows["종목코드"])
    print(f"  monthly_clean_all 그달 {len(b)}개 중 실시간 대상에 있음 {len(a & b)}, 실시간에만 있음 {len(a - b)}, "
          f"clean에만 있음 {len(b - a)}")
    same = live.merge(rows, on="종목코드", suffixes=("", "_c"))
    feat_same = all((same[c] - same[c + "_c"]).abs().max() < 1e-12 for c in cd.FEATURE_COLUMNS)
    print(f"  겹치는 종목의 ret_1~12·mom_12_1 같음: {feat_same}")
    return diff.max(), sorted(a - b), sorted(b - a)


def predict(data, month):
    out = os.path.join(LIVE_DIR, f"예측_{month}.csv")
    if os.path.exists(out):
        raise SystemExit(f"{out}가 이미 있습니다. 덮어쓰지 않습니다 (LIVE_PLAN.md: 결과 삭제·수정 금지).")
    assert month >= FIRST_MONTH, f"실시간 기록은 {FIRST_MONTH}부터"
    prev = os.path.join(LIVE_DIR, f"예측_{prev_month(month)}.csv")
    if month > FIRST_MONTH and not os.path.exists(prev):
        raise SystemExit(f"{prev}가 없습니다. B 보유를 이어가려면 전달 예측이 필요합니다.")
    y = prediction_year(month)
    model, class_ret, info = year_model(data, y)
    rows, steps = live_rows(data, month)
    x = score(rows, model, class_ret, info["나무 수"])
    x["점수 등급"] = month_decile(x, "score")
    b_prev = set()
    if os.path.exists(prev):
        p = pd.read_csv(prev, dtype={"종목코드": str}, encoding="utf-8-sig")
        b_prev = set(p.loc[p["B 보유"] == 1, "종목코드"])
    x["A 보유"] = (x["점수 등급"] == 10).astype(int)
    x["B 보유"] = ((x["점수 등급"] == 10) | (x["종목코드"].isin(b_prev) & (x["점수 등급"] >= 9))).astype(int)
    os.makedirs(LIVE_DIR, exist_ok=True)
    x.sort_values(["점수 등급", "종목코드"], ascending=[False, True])[OUT_COLUMNS].to_csv(out, index=False, encoding="utf-8-sig")
    now = dt.datetime.now(KST).isoformat(timespec="seconds")
    log = pd.DataFrame([{"월말": x["월말"].iloc[0], "생성 시각(KST)": now, "예측 연도": y, "나무 수": info["나무 수"],
                         "학습 마지막 월말": info["학습 월말"][1], "종목 수": len(x), "A 수": int(x["A 보유"].sum()),
                         "B 수": int(x["B 보유"].sum()), "단계": " → ".join(f"{k} {n}" for k, n in steps)}])
    log.to_csv(LOG_CSV, mode="a", header=not os.path.exists(LOG_CSV), index=False, encoding="utf-8-sig")
    print(f"{out}: {len(x)}종목, A {int(x['A 보유'].sum())}, B {int(x['B 보유'].sum())} (모델 {y}, 나무 {info['나무 수']}개)")
    print("다음 거래일 09:00(KST) 전에 커밋·push 하세요 (LIVE_PLAN.md 3절).")


def main():
    ap = argparse.ArgumentParser()
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--month", help="예측할 월말 YYYY-MM")
    g.add_argument("--verify", help="검증만: 이 달을 저장된 테스트 예측과 비교 (저장 안 함)")
    ap.add_argument("--data", help="입력 CSV 폴더: --month는 live_data/YYYY-MM (필수), --verify는 기본 현재 폴더")
    a = ap.parse_args()
    if a.verify:
        verify(a.data or ".", a.verify)
    else:
        if not a.data or os.path.abspath(a.data) == os.path.abspath("."):
            raise SystemExit("--data live_data/YYYY-MM 를 주세요 (연구용 파일로 예측하지 않음).")
        predict(a.data, a.month)


if __name__ == "__main__":
    main()
