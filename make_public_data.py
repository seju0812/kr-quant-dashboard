"""공개용 요약 파일(public_data/)을 만든다. 앱(app.py)은 원본 시세 대신 이 파일만 읽어도 돌아간다.

  .venv/bin/python make_public_data.py

로컬에 있는 결과 파일을 읽기만 한다 (재학습 없음, KRX·DART·네이버 접속 없음).
종목별 값(종목코드, 가격, 종목별 수익률·점수)은 넣지 않는다. 이미 있는 파일은 덮어쓰지 않는다.

  public_data/dm_months.csv   : 구간·월말별 상위 10%의 초과수익(전 종목 대비, 같은 크기 대비, 비용 전)과 회전(매수+매도 비율)
                                (robustness_dm.portfolio로 계산, robustness_dm.py main()과 같은 준비)
  public_data/dm_deciles.csv  : 구간·점수 10등급별 다음 달 평균 수익률(%) (model_xgb.decile_returns)
  public_data/dm_summary.csv  : 구간별 산 종목(상위 10%) 평균 시총 10분위
  public_data/screening_summary.csv : 스크리닝 기본값(PBR 하위 30%, ROE 상위 30%)의 기준일·단계별 개수·경계값
                                (app.py와 같은 규칙. 종목 목록은 넣지 않음)
입력: replicate_dm_predictions_all.csv(개발, 월말 < 2020-12), test_dm_predictions_all.csv(테스트),
      monthly_prices.csv, monthly_prices_kosdaq.csv(시가총액), fundamentals.csv, financials.csv, kospi_YYYYMMDD.csv
"""
import os

import pandas as pd

import robustness_dm as rdm
from model_xgb import TEST_START, decile_returns, month_decile

OUT_DIR = "public_data"
DEV, TEST = "개발 (2014–2020)", "테스트 (2021–2026)"
DM_FILES = {DEV: rdm.ALL_PRED_CSV, TEST: rdm.TEST_PRED_CSV}
SCREEN_RATIO = 0.30   # app.py 슬라이더 기본값 (PBR 하위 30%, ROE 상위 30%)


def dm_tables():
    caps = pd.concat([pd.read_csv(f, dtype={"종목코드": str}, encoding="utf-8-sig", usecols=["월말", "종목코드", "시가총액"])
                      for f in (rdm.PRICES_CSV, rdm.PRICES_KOSDAQ_CSV)], ignore_index=True)
    months, deciles, summary = [], [], []
    for name, path in DM_FILES.items():
        p = pd.read_csv(path, dtype={"종목코드": str}, encoding="utf-8-sig")
        p = p[p["월말"] >= TEST_START] if path == rdm.TEST_PRED_CSV else p[p["월말"] < TEST_START]
        p = p.merge(caps, on=["월말", "종목코드"], how="left", validate="one_to_one")
        assert p["시가총액"].notna().all()
        p["cap_dec"] = month_decile(p, "시가총액")
        p["s_dec"] = month_decile(p, "score")
        p["size_mean"] = p.groupby(["월말", "cap_dec"])["next_ret"].transform("mean")
        top = lambda g: g[g["s_dec"] == 10]  # noqa: E731
        model = rdm.portfolio(p, top, lambda g, sel: g["next_ret"].mean())
        size_adj = rdm.portfolio(p, top, lambda g, sel: sel["size_mean"])
        assert (model["회전"] == size_adj["회전"]).all()
        months.append(pd.DataFrame({"구간": name, "전 종목 대비": model["초과"], "같은 크기 대비": size_adj["초과"],
                                    "회전": size_adj["회전"]}).rename_axis("월말").reset_index())
        d = decile_returns(p, "score")
        deciles.append(pd.DataFrame({"구간": name, "등급": d.index, "수익률(%)": d.values}))
        summary.append({"구간": name, "산 종목 평균 시총 10분위": p.loc[p["s_dec"] == 10, "cap_dec"].mean()})
    return pd.concat(months, ignore_index=True), pd.concat(deciles, ignore_index=True), pd.DataFrame(summary)


def screening_summary():
    """app.py 스크리닝과 같은 규칙으로 단계별 개수만 (app.py를 import하지 않으려고 규칙을 여기 다시 씀 → 앱 화면과 대조)."""
    import glob
    import math
    import re
    path = sorted(f for f in glob.glob("kospi_*.csv") if re.fullmatch(r"kospi_\d{8}\.csv", os.path.basename(f)))[-1]
    kospi = pd.read_csv(path, dtype={"종목코드": str, "날짜": str}, encoding="utf-8-sig")
    funda = pd.read_csv("fundamentals.csv", dtype={"종목코드": str}, encoding="utf-8-sig")
    fin = set(pd.read_csv("financials.csv", dtype={"종목코드": str}, encoding="utf-8-sig")["종목코드"])
    df = funda.merge(kospi[["종목코드", "PBR"]], on="종목코드", how="left")
    rows = [("전체 (fundamentals.csv)", len(df))]
    df = df[~df["종목코드"].isin(fin)]
    rows.append(("금융업 제외", len(df)))
    df = df[df["TTM PER"].notna()]
    rows.append(("적자·계산 실패 제외", len(df)))
    df = df[(df["PBR"] > 0) & df["3년 평균 ROE(%)"].notna()]
    rows.append(("대상", len(df)))

    def take(d, key, low):
        o = d.sort_values(key, ascending=low, kind="stable")
        limit = o[key].iloc[max(1, math.ceil(len(o) * SCREEN_RATIO)) - 1]
        return (o[o[key] <= limit] if low else o[o[key] >= limit]), limit
    low, pbr_limit = take(df, "PBR", True)
    rows.append((f"PBR 하위 {SCREEN_RATIO:.0%} (PBR {pbr_limit:g} 이하)", len(low)))
    picked, roe_limit = take(low, "3년 평균 ROE(%)", False)
    rows.append((f"3년 평균 ROE 상위 {SCREEN_RATIO:.0%} (ROE {roe_limit:g}% 이상)", len(picked)))
    day = kospi["날짜"].iloc[0]
    return pd.DataFrame(rows, columns=["단계", "종목 수"]).assign(기준일=f"{day[:4]}-{day[4:6]}-{day[6:]}")


def save(df, name):
    path = os.path.join(OUT_DIR, name)
    if os.path.exists(path):
        raise SystemExit(f"{path}가 이미 있습니다. 덮어쓰지 않습니다 (지우고 다시 실행).")
    df.to_csv(path, index=False, encoding="utf-8-sig")
    print(f"{path}: {len(df)}행, 열 {list(df.columns)}")


def main():
    os.makedirs(OUT_DIR, exist_ok=True)
    months, deciles, summary = dm_tables()
    for d in (months, deciles, summary):
        assert "종목코드" not in d.columns
    save(months, "dm_months.csv")
    save(deciles, "dm_deciles.csv")
    save(summary, "dm_summary.csv")
    save(screening_summary(), "screening_summary.csv")


if __name__ == "__main__":
    main()
