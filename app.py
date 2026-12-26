"""저PBR·고ROE 스크리닝, 10년 백테스트, 딥 모멘텀 재현 결과를 보는 Streamlit 앱 (학습용).

  streamlit run app.py      (설치: pip install -r requirements.txt)

이미 만들어 둔 CSV만 읽는다. KRX·DART·네이버에 접속하거나 로그인하지 않는다
(그래서 ttm·backtest·pykrx·xgboost와 그것을 쓰는 연구 스크립트를 import하지 않는다).
  스크리닝: fundamentals.csv + kospi_YYYYMMDD.csv(PBR) − financials.csv(금융업), screen.py와 같은 순서·경계 규칙.
            이 원본 파일은 git에 없다(원본 시세 재배포 안 함). 없으면 public_data/screening_summary.csv의
            단계별 개수와 방법 설명만 보여준다
  백테스트: backtest_yearly*.csv (연도별 요약)
  딥 모멘텀: public_data/dm_*.csv (make_public_data.py가 robustness_dm.py 함수로 만든 월별·등급별 요약, 종목별 값 없음)
  싼 주식, 진짜일까 함정일까: quality_check.csv (로컬, 회사별 표) 또는 public_data/check_summary.csv (공개판, 개수만)
"""
import glob
import math
import os
import re

import altair as alt
import pandas as pd
import streamlit as st

import check_view as cv


FUNDAMENTALS_CSV = "fundamentals.csv"
FINANCIALS_CSV = "financials.csv"
YEARLY = {  # 전략 이름: (파일, 열)
    "value (저PBR+고ROE)": ("backtest_yearly.csv", "전략(비용 후 %)"),
    "value 시총가중": ("backtest_yearly_cap.csv", "전략(비용 후 %)"),
    "value 부채필터(200%)": ("backtest_yearly_debt200.csv", "전략(비용 후 %)"),
    "momentum": ("backtest_yearly_momentum.csv", "전략(비용 후 %)"),
    "value_mom": ("backtest_yearly_value_mom.csv", "전략(비용 후 %)"),
    "후보 전체": ("backtest_yearly.csv", "후보 전체(비용 후 %)"),
    "KOSPI": ("backtest_yearly.csv", "KOSPI(%)"),
    "예금": ("backtest_yearly.csv", "예금(%)"),
}
DEFAULT_SHOWN = ["value (저PBR+고ROE)", "후보 전체", "KOSPI", "예금"]
COLORS = {  # 전략을 골라도 색이 바뀌지 않게 고정
    "value (저PBR+고ROE)": "#d62728",   # 빨강
    "value 시총가중": "#ff7f0e",         # 주황
    "value 부채필터(200%)": "#9467bd",   # 보라
    "momentum": "#2ca02c",               # 초록
    "value_mom": "#e377c2",              # 분홍
    "후보 전체": "#1f77b4",              # 파랑
    "KOSPI": "#b8860b",                  # 진한 금색 (밝은·어두운 화면 모두 대비 3 이상, 다른 선과 구분)
    "예금": "#b5b5b5",                   # 연한 회색 (점선)
}
DASHES = {"예금": [5, 4]}

PBR_HELP = "PBR(주가순자산비율) = 주가 ÷ 주당 순자산. 1보다 낮으면 회사 장부상 순자산보다 싸게 거래된다는 뜻입니다."
ROE_HELP = "ROE(자기자본이익률) = 순이익 ÷ 자기자본. 주주 돈으로 1년에 몇 %를 벌었는지입니다. 순위는 최근 3년 평균으로 매깁니다."
RECENT_ROE_HELP = ("최근 1년 ROE = TTM(최근 4분기) 순이익 ÷ 자기자본. fundamentals.csv에 자기자본이 없어서 "
                   "PBR ÷ TTM PER × 100으로 구한 근사값입니다 (PBR ÷ PER = 순이익 ÷ 순자산).")
DECLINE_HELP = "📉 이익 감소: 최근 1년 ROE(근사값)가 3년 평균 ROE의 절반보다 낮은 종목. 순위·선별에는 영향 없는 표시입니다."
DECLINE_RATIO = 0.5
ONEOFF_HELP = ("일회성 의심: TTM PER과 KRX PER이 2배 이상 차이 나거나, 3년 평균 ROE는 마이너스인데 최근 흑자인 경우. "
               "최근 실적이 크게 바뀌었으니 공시를 확인해 보라는 표시일 뿐, 종목을 빼지는 않습니다.")


# ---------- 스크리닝 (screen.py와 같은 규칙) ----------

def latest_kospi_csv():
    """가장 최근 kospi_YYYYMMDD.csv, 없으면 None."""
    files = sorted(f for f in glob.glob("kospi_*.csv") if re.fullmatch(r"kospi_\d{8}\.csv", os.path.basename(f)))
    return files[-1] if files else None


SCREEN_SUMMARY_CSV = os.path.join("public_data", "screening_summary.csv")
THN_REPORT = os.path.join("reports", "thn_report.md")
THN_REPORT_URL = "https://github.com/seju0812/kr-quant-dashboard/blob/main/reports/thn_report.md"
SCREEN_METHOD = """
- **대상:** KOSPI 전 종목 중 금융업(은행·보험·증권 등), 적자(TTM 지배주주 순이익 ≤ 0)·계산 실패, PBR·3년 평균 ROE가 없는 회사를 뺀 종목.
- **1단계:** PBR(시가총액 ÷ 지배주주 자본)이 낮은 쪽 30%.
- **2단계:** 그중 3년 평균 ROE(DART 사업보고서, 기초·기말 평균 지배주주지분)가 높은 쪽 30%. 경계값과 같은 종목은 모두 포함.
- **재무:** DART 연결재무제표 TTM(최근 4분기). **PBR·시가총액:** 기준일 KRX 값.
"""


def screening_fallback():
    """원본(fundamentals·financials·kospi_*.csv)이 없을 때: 방법, 단계별 개수, 리포트."""
    st.info("원본 시세는 재배포하지 않습니다. 이 공개판에는 종목별 표 대신 방법과 단계별 개수만 있습니다. "
            "로컬에서 원본 파일을 만들면(README의 실행 방법) 전체 표가 보입니다.")
    st.markdown("**선별 방법 (기본값: PBR 하위 30% → 3년 평균 ROE 상위 30%)**" + SCREEN_METHOD)
    if os.path.exists(SCREEN_SUMMARY_CSV):
        t = pd.read_csv(SCREEN_SUMMARY_CSV, encoding="utf-8-sig")
        n = dict(zip(t["단계"], t["종목 수"]))
        steps = t["종목 수"].tolist()
        st.markdown(f"**단계별 종목 수 (기준일 {t['기준일'].iloc[0]})**: 대상 **{n['대상']}개** → "
                    f"{t['단계'].iloc[-2]} **{steps[-2]}개** → {t['단계'].iloc[-1]} **{steps[-1]}개**")
        st.dataframe(t.drop(columns="기준일").set_index("단계"), width="content")
    if os.path.exists(THN_REPORT):
        st.markdown(f"**종목 리포트 예시:** 티에이치엔(019180) — [GitHub에서 보기]({THN_REPORT_URL})")
        with st.expander("티에이치엔(019180) 리포트 펼쳐 보기"):
            st.markdown(open(THN_REPORT, encoding="utf-8").read().replace("~", "\\~"))


def cutoff_index(count, ratio):
    return max(1, math.ceil(count * ratio))


def take_lowest(df, key, ratio):
    """key 낮은 쪽 ratio 비율 (경계값과 같은 값은 모두 포함)."""
    ordered = df.sort_values(key, kind="stable")
    limit = ordered[key].iloc[cutoff_index(len(ordered), ratio) - 1]
    return ordered[ordered[key] <= limit], limit


def take_highest(df, key, ratio):
    """key 높은 쪽 ratio 비율 (경계값과 같은 값은 모두 포함)."""
    ordered = df.sort_values(key, ascending=False, kind="stable")
    limit = ordered[key].iloc[cutoff_index(len(ordered), ratio) - 1]
    return ordered[ordered[key] >= limit], limit


@st.cache_data
def screening_universe():
    """(대상 DataFrame, PBR 기준일, 단계별 개수)."""
    path = latest_kospi_csv()
    kospi = pd.read_csv(path, dtype={"종목코드": str, "날짜": str}, encoding="utf-8-sig")
    funda = pd.read_csv(FUNDAMENTALS_CSV, dtype={"종목코드": str}, encoding="utf-8-sig")
    fin = set(pd.read_csv(FINANCIALS_CSV, dtype={"종목코드": str}, encoding="utf-8-sig")["종목코드"])
    df = funda.merge(kospi[["종목코드", "PBR"]], on="종목코드", how="left")
    counts = {"전체": len(df)}
    df = df[~df["종목코드"].isin(fin)]
    counts["금융업 제외 후"] = len(df)
    df = df[df["TTM PER"].notna()]
    counts["적자·계산 실패 제외 후"] = len(df)
    df = df[(df["PBR"] > 0) & df["3년 평균 ROE(%)"].notna()]
    counts["대상"] = len(df)
    df["일회성 의심"] = df["일회성 의심"].fillna("")
    df["최근 1년 ROE(%)"] = df["PBR"] / df["TTM PER"] * 100   # 근사값 (자기자본 열이 없음)
    df["이익 감소"] = df["최근 1년 ROE(%)"] < df["3년 평균 ROE(%)"] * DECLINE_RATIO
    day = kospi["날짜"].iloc[0]
    return df, f"{day[:4]}-{day[4:6]}-{day[6:]}", counts


def screen(df, pbr_ratio, roe_ratio):
    low, pbr_limit = take_lowest(df, "PBR", pbr_ratio)
    picked, roe_limit = take_highest(low, "3년 평균 ROE(%)", roe_ratio)
    picked = picked.reset_index(drop=True)
    picked.insert(0, "순위", range(1, len(picked) + 1))
    return picked, len(low), pbr_limit, roe_limit


# ---------- 백테스트 ----------

@st.cache_data
def yearly_returns():
    """기준일 × 전략 연 수익률(%) 표."""
    out = {}
    for name, (path, col) in YEARLY.items():
        t = pd.read_csv(path, encoding="utf-8-sig")
        out[name] = t.set_index("기준일")[col]
    table = pd.DataFrame(out)
    ends = pd.read_csv("backtest_yearly.csv", encoding="utf-8-sig").set_index("기준일")["종료일"]
    return table, ends


def cumulative(table):
    """첫 기준일 0%에서 시작하는 누적 수익률(%), 행은 [시작, 1년 뒤, ..., 끝]."""
    growth = (1 + table / 100).cumprod().reset_index(drop=True)
    start = pd.DataFrame([[1.0] * table.shape[1]], columns=table.columns)
    return (pd.concat([start, growth], ignore_index=True) - 1) * 100


def cumulative_chart(cum, years, dates):
    """연도 가로축, 전략마다 고정 색, 점에 마우스를 올리면 날짜·누적 수익률, 선 끝에 이름과 최종 수익률."""
    long = cum.assign(연도=years, 날짜=dates).melt(id_vars=["연도", "날짜"], var_name="전략", value_name="누적(%)")
    last = long[long["연도"] == years[-1]].sort_values("누적(%)").copy()
    span = max(long["누적(%)"].max() - long["누적(%)"].min(), 1.0)
    gap, ys = span * 0.045, []          # 끝 글자가 겹치지 않게 최소 간격만큼 위로 민다
    for v in last["누적(%)"]:
        ys.append(v if not ys else max(v, ys[-1] + gap))
    last["글자 위치"] = ys
    last["글자"] = [f"{n} {v:+.1f}%" for n, v in zip(last["전략"], last["누적(%)"])]
    domain = list(YEARLY)
    color = alt.Color("전략:N", scale=alt.Scale(domain=domain, range=[COLORS[k] for k in domain]), legend=None)
    dash = alt.StrokeDash("전략:N", scale=alt.Scale(domain=domain, range=[DASHES.get(k, [1, 0]) for k in domain]),
                          legend=None)
    x = alt.X("연도:Q", title=None, scale=alt.Scale(domain=[years[0], years[-1] + (years[-1] - years[0]) * 0.35]),
              axis=alt.Axis(format="d", values=years, grid=False))
    lines = alt.Chart(long).mark_line(point=alt.OverlayMarkDef(size=45, filled=True)).encode(
        x=x, y=alt.Y("누적(%):Q", title="누적 수익률 (%)"), color=color, strokeDash=dash,
        tooltip=[alt.Tooltip("전략:N"), alt.Tooltip("날짜:N", title="기준일"),
                 alt.Tooltip("누적(%):Q", title="누적 수익률(%)", format="+.1f")])
    labels = alt.Chart(last).mark_text(align="left", dx=8, fontSize=12, fontWeight="bold").encode(
        x=x, y=alt.Y("글자 위치:Q"), text="글자:N", color=color)
    zero = alt.Chart(pd.DataFrame({"y": [0]})).mark_rule(color="#dddddd").encode(y="y:Q")
    return (zero + lines + labels).properties(height=430)


# ---------- 딥 모멘텀 (저장된 예측만 읽음) ----------

DEV, TEST = "개발 (2014–2020)", "테스트 (2021–2026)"
PUBLIC_DIR = "public_data"
DM_MONTHS_CSV = os.path.join(PUBLIC_DIR, "dm_months.csv")
DM_DECILES_CSV = os.path.join(PUBLIC_DIR, "dm_deciles.csv")
DM_SUMMARY_CSV = os.path.join(PUBLIC_DIR, "dm_summary.csv")
DM_NEEDED = [DM_MONTHS_CSV, DM_DECILES_CSV, DM_SUMMARY_CSV]
DM_COSTS = [0.003, 0.005, 0.010]   # robustness_dm.py COSTS, BASE_COST, PASS_T와 같은 값
DM_BASE_COST = 0.003
DM_PASS_T = 2.0
DM_COLORS = {DEV: "#7f8c99", TEST: "#d62728"}
DM_TERMS = """
- **점수 10등급:** 모델이 매달 종목마다 낸 점수를 그달 안에서 10등급으로 나눈 것(1 = 가장 낮음, 10 = 가장 높음).
- **상위 10%:** 점수 10등급 종목을 동일 비중으로 한 달 보유한다고 본 가상 포트폴리오.
- **초과수익:** 상위 10% 수익률에서 비교 기준 수익률을 뺀 값(월 평균, %p).
  - 전 종목 대비: 그달 예측한 전 종목의 평균과 비교.
  - 같은 크기 대비: 산 종목마다 같은 달·같은 시가총액 10분위 종목 평균을 빼서 비교. 작은 종목이 많이 올라서 생긴 효과를 뺀다.
- **비용:** 매달 새로 산 비율과 판 비율에 각각 비용률(매수·매도 각 0.3% 등)을 곱해 뺀 것.
- **t값:** 월 초과수익 평균 ÷ (표준편차 ÷ √개월 수). 대략 2 이상이면 우연으로 보기 어렵다고 본다.
- **개발 / 테스트:** 개발은 설정을 정하며 본 구간(예측 월말 2013-12 – 2020-11), 테스트는 설정을 고정한 뒤 한 번만 연 구간(2020-12 – 2026-10).
- **결론 보류:** 계획(`TEST_PLAN.md`)의 판정 규칙. 같은 크기 대비 비용 전이 t ≥ 2면 재현됨, 평균 > 0이지만 t < 2면 결론 보류, 평균 ≤ 0이면 재현 실패.
"""
DM_LIMITS = """
- **소형주 쏠림:** 상위 10%가 작은 종목에 몰립니다(산 종목 평균 시총 10분위: 개발 3.75, 테스트 2.39). 전 종목 대비 초과의 상당 부분이 크기 효과입니다.
- **비용 후 유의하지 않음:** 같은 크기 대비 초과는 비용(각 0.3%)을 빼면 개발·테스트 모두 0과 구분되지 않습니다(t 0.69, 0.33).
- **배당 미포함:** 수익률은 월말 종가 기준이고 배당은 넣지 않았습니다.
"""


DATA_START = "2010-01"       # monthly_clean_all.csv 첫 월말
LAST_PRED_MONTH = "2026-10"  # 마지막 예측 월말 (2026-11은 다음 달 정답이 없음)
SPLIT_COLORS = {"학습": "#4c78a8", "조기 종료": "#f58518", "예측 (개발)": DM_COLORS[DEV], "예측 (미개봉 테스트)": DM_COLORS[TEST]}
VALIDATION_GUARDS = """
- **하이퍼파라미터를 고르지 않았습니다.** 입력 16개는 Deep Momentum 논문(45개국 버전) 설정 그대로이고, XGBoost는 기본값(깊이 6, 학습률 0.3 등)에 시드 42만 지정했습니다. 한 가지 설정만 돌렸습니다.
- **조기 종료:** 해마다 학습 구간 바로 다음 12개월(조기 종료 구간)의 mlogloss가 50번 연속 나아지지 않으면 나무를 그만 늘립니다(최대 3,000). 예측 구간은 쓰지 않습니다.
- **테스트 계획을 먼저 적었습니다.** 모델, 주 가설, 판정 기준(t ≥ 2 재현됨 / 평균 > 0 결론 보류 / 평균 ≤ 0 실패)을 결과를 보기 전에 `TEST_PLAN.md`로 커밋했고, 테스트용 코드도 실행 전에 커밋했습니다.
- **테스트는 한 번만 실행했습니다.** 2026-12-22에 한 번 돌렸고, 결과를 본 뒤 설정·입력·기간·비용·판정 기준을 바꾸지 않았습니다(`test_dm_run.log`).
- **한계:** 개발 구간(2014–2020)은 여러 번 봤습니다. 코스피만 → 코스피+코스닥 합본 순서로 실험한 뒤 계획을 정해서, 합본을 고른 것 자체가 개발 구간 결과의 영향을 받았습니다.
"""


def walk_forward_windows():
    """예측 연도별 학습·조기 종료·예측 구간 (walkforward.windows와 같은 나누기, 월 단위).

    연도 Y: 학습 = 첫 월말 ~ (Y−2)-11, 조기 종료 = (Y−2)-12 ~ (Y−1)-11, 예측 = (Y−1)-12 ~ Y-11 (2026은 10월까지)."""
    rows = []
    for y in range(2014, 2027):
        pred = "예측 (개발)" if y <= 2020 else "예측 (미개봉 테스트)"
        for part, a, b in (("학습", DATA_START, f"{y - 2}-11"), ("조기 종료", f"{y - 2}-12", f"{y - 1}-11"),
                           (pred, f"{y - 1}-12", min(f"{y}-11", LAST_PRED_MONTH))):
            end = pd.Period(b, "M") + 1   # 막대는 끝 달을 포함하도록 다음 달 1일까지
            rows.append({"예측 연도": f"{y} ({'개발' if y <= 2020 else '테스트'})", "구간": part,
                         "시작": pd.Period(a, "M").to_timestamp(), "끝": end.to_timestamp(),
                         "기간": f"{a} ~ {b}".replace("~", "–")})
    return pd.DataFrame(rows)


def validation_chart():
    w = walk_forward_windows()
    order = list(dict.fromkeys(w["예측 연도"]))
    y = alt.Y("예측 연도:N", sort=order, title=None, axis=alt.Axis(labelLimit=200))
    bars = alt.Chart(w).mark_bar(height=14).encode(
        x=alt.X("시작:T", title=None, axis=alt.Axis(format="%Y", tickCount="year")), x2="끝:T", y=y,
        color=alt.Color("구간:N", scale=alt.Scale(domain=list(SPLIT_COLORS), range=list(SPLIT_COLORS.values())),
                        legend=alt.Legend(orient="top", title=None)),
        tooltip=["예측 연도", "구간", "기간"])
    border = pd.DataFrame({"x": [pd.Timestamp("2020-12-01")], "글자": ["미개봉 테스트 시작 (월말 2020-12) →"]})
    rule = alt.Chart(border).mark_rule(color="#808080", strokeWidth=2, strokeDash=[5, 3]).encode(x="x:T")
    label = alt.Chart(border).mark_text(align="left", dx=6, dy=-178, fontSize=12, fontWeight="bold",
                                        color="#808080").encode(x="x:T", text="글자:N")
    return (bars + rule + label).properties(height=380)


def t_value(x):
    """walkforward.t_value와 같은 식: 평균 ÷ (표준편차 ÷ √n)."""
    x = pd.Series(x).dropna()
    return x.mean() / (x.std(ddof=1) / math.sqrt(len(x))) if len(x) > 1 and x.std(ddof=1) > 0 else float("nan")


@st.cache_data
def dm_months():
    """{구간: 달별 표}, {구간: 점수 10등급 평균 수익률(%)}, {구간: 산 종목 평균 시총 10분위} — public_data 요약만 읽음."""
    m = pd.read_csv(DM_MONTHS_CSV, encoding="utf-8-sig")
    d = pd.read_csv(DM_DECILES_CSV, encoding="utf-8-sig")
    c = pd.read_csv(DM_SUMMARY_CSV, encoding="utf-8-sig").set_index("구간")["산 종목 평균 시총 10분위"]
    months = {k: m[m["구간"] == k].set_index("월말")[["전 종목 대비", "같은 크기 대비", "회전"]] for k in (DEV, TEST)}
    deciles = {k: d[d["구간"] == k].set_index("등급")["수익률(%)"].rename_axis("분위") for k in (DEV, TEST)}
    return months, deciles, {k: c[k] for k in (DEV, TEST)}


def dm_tab():
    missing = [f for f in DM_NEEDED if not os.path.exists(f)]
    if missing:
        st.info("딥 모멘텀 결과 파일이 없어 이 탭을 그릴 수 없습니다: " + ", ".join(f"`{f}`" for f in missing)
                + ". 이 앱은 저장된 요약만 읽고 학습하지 않습니다. 로컬에서 `make_public_data.py`로 만듭니다(README 참고).")
        return
    months, deciles, cap_dec = dm_months()
    dev, test = DEV, TEST

    # 1. 판정 카드
    x = months[test]["같은 크기 대비"]
    mean, tm = x.mean(), t_value(x)
    verdict = "재현됨" if tm >= DM_PASS_T else "결론 보류" if mean > 0 else "재현 실패"
    with st.container(border=True):
        st.markdown(f"### 테스트 판정: {verdict}")
        c1, c2, c3 = st.columns(3)
        c1.metric("같은 크기 대비 초과수익 (비용 전, 월)", f"{mean * 100:+.2f}%p")
        c2.metric("t값", f"{tm:.2f}", help="2 이상이면 재현됨으로 보기로 미리 정했습니다.")
        c3.metric("기간", f"{len(x)}개월", help=f"월말 {x.index.min()[:7]} – {x.index.max()[:7]}")
        st.caption("미리 정한 계획(`TEST_PLAN.md`)대로 설정을 고정하고 테스트 기간을 한 번만 실행했습니다.")

    # 1-1. 어떻게 검증했나
    st.subheader("어떻게 검증했나")
    st.markdown("**Expanding walk-forward** (rolling 아님): 예측 연도마다 다시 학습하고, 학습 구간은 첫 월말(2010-01)부터 "
                "시작해 해마다 1년씩 늘어납니다. 학습 → 조기 종료(12개월) → 예측(12개월, 2026년은 11개월) 순서라 예측 구간의 정답은 학습에 쓰지 않습니다. "
                "구간 경계를 넘는 정답(다음 달 수익률)이 있는 행은 각 구간에서 뺐습니다.")
    st.altair_chart(validation_chart(), width="stretch")
    st.caption("개발(예측 연도 2014–2020, 84개월)은 설정을 정하며 본 구간, 미개봉 테스트(2021–2026, 71개월)는 설정을 고정한 뒤 "
               "한 번만 연 구간입니다. 2022년 이후 테스트 연도의 학습·조기 종료에는 앞선 테스트 연도가 들어가는데, "
               "실제로 매년 다시 학습하는 상황과 같습니다.")
    st.markdown("**과적합을 막은 방법**" + VALIDATION_GUARDS)
    n_t = months[test]["같은 크기 대비"] - DM_BASE_COST * months[test]["회전"]
    st.markdown(f"**실전에 쓸 수 있나?** 아직 아닙니다. 테스트 구간 같은 크기 대비 초과수익은 비용(매수·매도 각 {DM_BASE_COST:.1%})을 빼면 "
                f"월 {n_t.mean() * 100:+.2f}%p(t {t_value(n_t):.2f})로 0과 구분되지 않습니다.")

    # 2. 점수 10등급별 다음 달 평균 수익률
    st.subheader("점수 10등급별 다음 달 평균 수익률 (%)")
    d = pd.concat([s.rename("수익률").rename_axis("등급").reset_index().assign(구간=k) for k, s in deciles.items()])
    dm_scale = alt.Scale(domain=list(DM_COLORS), range=list(DM_COLORS.values()))
    color = alt.Color("구간:N", scale=dm_scale,
                      legend=alt.Legend(orient="top", title=None))
    st.altair_chart(alt.Chart(d).mark_bar().encode(
        x=alt.X("등급:O", title="점수 등급 (1 = 가장 낮음, 10 = 가장 높음)", axis=alt.Axis(labelAngle=0)),
        xOffset="구간:N", y=alt.Y("수익률:Q", title="다음 달 평균 수익률 (%)"), color=color,
        tooltip=["구간", "등급", alt.Tooltip("수익률:Q", format="+.2f")]).properties(height=320), width="stretch")
    st.caption("10−1 (10등급 − 1등급): " + ", ".join(f"{k} {s[10] - s[1]:+.2f}%p" for k, s in deciles.items())
               + ". 달마다 등급 평균을 낸 뒤 달 평균.")

    # 3. 상위 10% 초과수익이 줄어드는 과정
    st.subheader("상위 10%의 월 초과수익이 줄어드는 과정")
    base = DM_BASE_COST
    steps = [("① 전 종목 대비\n(비용 전)", lambda m: m["전 종목 대비"]),
             ("② 같은 크기 대비\n(비용 전)", lambda m: m["같은 크기 대비"]),
             (f"③ 같은 크기 대비\n(비용 후, 각 {base:.1%})", lambda m: m["같은 크기 대비"] - base * m["회전"])]
    rows = []
    for name, m in months.items():
        for i, (label, f) in enumerate(steps):
            v = f(m)
            rows.append({"단계": label.replace("\n", " "), "순서": i, "구간": name, "초과": v.mean() * 100, "t": t_value(v)})
    w = pd.DataFrame(rows)
    w["글자"] = w.apply(lambda r: f"{r['초과']:+.2f} (t {r['t']:.2f})", axis=1)
    order = [lab.replace("\n", " ") for lab, _ in steps]
    xs = alt.X("단계:N", sort=order, title=None, axis=alt.Axis(labelAngle=0, labelLimit=220))
    bars = alt.Chart(w).mark_bar().encode(x=xs, xOffset="구간:N", y=alt.Y("초과:Q", title="월 평균 초과수익 (%p)"),
                                          color=color, tooltip=["구간", "단계", alt.Tooltip("초과:Q", format="+.2f"),
                                                                alt.Tooltip("t:Q", format=".2f")])
    text = alt.Chart(w).mark_text(dy=-9, fontSize=13, fontWeight="bold").encode(   # 막대와 같은 색: 밝은·어두운 화면 모두
        x=xs, xOffset="구간:N", y="초과:Q", text="글자:N", color=alt.Color("구간:N", scale=dm_scale, legend=None))
    st.altair_chart((bars + text).properties(height=340), width="stretch")
    st.caption(f"산 종목 평균 시총 10분위: " + ", ".join(f"{k} {v:.2f}" for k, v in cap_dec.items())
               + " (1 = 가장 작음). ①→②에서 줄어든 만큼이 작은 종목 효과, ②→③이 거래 비용입니다.")

    # 4. 같은 크기 대비 누적 초과수익
    st.subheader("같은 크기 대비 누적 초과수익 (%p, 월 초과수익 단순 합)")
    cost = st.radio("비용 (매수·매도 각)", DM_COSTS, index=DM_COSTS.index(base), horizontal=True,
                    format_func=lambda c: f"{c:.1%}")
    allm = pd.concat([months[dev], months[test]])
    cum = pd.DataFrame({"비용 전": allm["같은 크기 대비"].cumsum() * 100,
                        f"비용 후 (각 {cost:.1%})": (allm["같은 크기 대비"] - cost * allm["회전"]).cumsum() * 100})
    cum.index = pd.to_datetime(cum.index)
    long = cum.rename_axis("월말").reset_index().melt("월말", var_name="구분", value_name="누적")
    lines = alt.Chart(long).mark_line().encode(
        x=alt.X("월말:T", title=None, axis=alt.Axis(format="%Y", tickCount="year")), y=alt.Y("누적:Q", title="누적 초과수익 (%p)"),
        color=alt.Color("구분:N", scale=alt.Scale(range=["#1f77b4", "#ff7f0e"]), legend=alt.Legend(orient="top", title=None)),
        tooltip=[alt.Tooltip("월말:T", format="%Y-%m"), "구분", alt.Tooltip("누적:Q", format="+.1f")])
    border = pd.DataFrame({"월말": [pd.to_datetime(months[test].index.min())], "글자": ["← 개발 | 테스트 →"]})
    rule = alt.Chart(border).mark_rule(color="#808080", strokeWidth=2, strokeDash=[5, 3]).encode(x="월말:T")
    label = alt.Chart(border).mark_text(dy=-150, fontSize=13, fontWeight="bold", color="#808080").encode(x="월말:T", text="글자:N")
    zero = alt.Chart(pd.DataFrame({"y": [0]})).mark_rule(color="#dddddd").encode(y="y:Q")
    st.altair_chart((zero + lines + rule + label).properties(height=330), width="stretch")
    rows = []
    for name, m in months.items():
        n = m["같은 크기 대비"] - cost * m["회전"]
        rows.append({"구간": name, "개월": len(m), "비용 전 월 평균(%p)": f"{m['같은 크기 대비'].mean() * 100:+.2f}",
                     "t(전)": f"{t_value(m['같은 크기 대비']):.2f}",
                     f"비용 후 (각 {cost:.1%}) 월 평균(%p)": f"{n.mean() * 100:+.2f}", "t(후)": f"{t_value(n):.2f}",
                     "본전 비용 (각)": f"{m['같은 크기 대비'].mean() / m['회전'].mean():.2%}"})
    st.dataframe(pd.DataFrame(rows).set_index("구간"), width="stretch")

    # 5. 용어와 한계
    with st.expander("용어 설명"):
        st.markdown(DM_TERMS)
    st.markdown("**한계**" + DM_LIMITS)


# ---------- 싼 주식, 진짜일까 함정일까 (CHECK_PLAN.md, quality_check.py 결과만 읽음) ----------

CHECK_CSV = "quality_check.csv"
CHECK_SUMMARY_CSV = os.path.join("public_data", "check_summary.csv")
VIEW_COLORS = {"원래 판정": "#1f77b4", "사후 점검 후": "#e8590c"}   # 밝은·어두운 화면 모두 대비 3.5 이상
CHECK_EXPLAIN = """
세 가지 모두 DART에 공시된 재무제표로 계산했습니다. 기준은 결과를 보기 전에 `CHECK_PLAN.md`에 적어 두었고, 결과를 본 뒤에 바꾸지 않았습니다.

- **현금 — 번 돈이 실제로 통장에 들어오나?** 장부상 이익은 났는데 현금이 안 들어오면(물건을 외상으로만 팔았거나, 재고가 쌓이는 경우) 이익이 부풀려졌을 수 있습니다.
  최근 4분기 **영업으로 들어온 현금이 순이익의 절반도 안 되면** 빨간불입니다. 순이익이 적자면 비교하지 않습니다(비교 불가).
- **최근 이익 — 요즘 장사가 갑자기 나빠졌나?** 주가가 싸 보이는 것은 과거 이익 기준이라, 최근 이익이 꺾였으면 "싼 게 아니라 나빠지는 중"일 수 있습니다.
  2026년 3분기(7~9월) **영업이익이 1년 전 같은 분기보다 30% 이상 줄었거나 적자로 돌아서면** 빨간불입니다. 1년 전이 적자였으면 비교하지 않습니다(비교 불가).
- **빚 — 1년 안에 갚을 빚을 가진 현금으로 갚을 수 있나?** 곧 갚아야 할 빌린 돈이 현금보다 많으면 돈을 새로 빌리거나 자산을 팔아야 할 수 있습니다.
  2026-09-30 기준 **1년 안에 갚을 차입금·사채가 현금과 단기금융상품을 합친 것보다 많으면** 빨간불입니다.
- 자료가 없으면 추측하지 않고 **확인 못 함**으로 둡니다.
"""
CHECK_LIMITS = """
- **빨간불이 없다고 안전하거나 주가가 오른다는 뜻이 아닙니다.** 세 가지만 본 것이고, 다른 위험(소송, 업황, 지배구조 등)은 보지 않았습니다.
- **이 검사로 수익이 나는지는 확인하지 않았습니다.** 수익률을 계산하지 않았고, 빨간불이 있는 회사와 없는 회사의 이후 주가를 비교하지 않았습니다.
- **계정 이름이 달라 빠진 값이 있을 수 있습니다.** 정해 둔 계정 코드·이름으로만 찾았습니다. 그래서 차입금이 다른 이름의 줄에 들어 있으면 빠지고(사후 점검에서 2곳 발견), 단기금융상품이 다른 줄에 들어 있으면 현금이 적게 잡힙니다. 빚 빨간불 중에는 현금을 덜 잡아서 생긴 것이 있을 수 있습니다.
- 빨간불은 함정으로 확정된 것이 아니라 "공시를 더 확인해 보라"는 표시입니다.
- **투자 추천이 아닙니다.**
"""


def check_bar(data, title):
    """구분(가로)별 원래 판정·사후 점검 후 막대 (글자는 테마 색, 막대 색은 두 화면 모두 대비 3.5 이상)."""
    order = list(dict.fromkeys(data["항목"]))
    color = alt.Color("기준:N", scale=alt.Scale(domain=list(VIEW_COLORS), range=list(VIEW_COLORS.values())),
                      legend=alt.Legend(orient="top", title=None))
    return alt.Chart(data, title=title).mark_bar().encode(
        x=alt.X("항목:N", sort=order, title=None, axis=alt.Axis(labelAngle=0, labelLimit=200, labelOverlap=False)),
        xOffset=alt.XOffset("기준:N", sort=list(VIEW_COLORS)), y=alt.Y("회사 수:Q", title="회사 수"),
        color=color, tooltip=["항목", "기준", "회사 수"]).properties(height=320)


def check_tab():
    local = os.path.exists(CHECK_CSV)
    if local:
        q = pd.read_csv(CHECK_CSV, dtype={"종목코드": str}, encoding="utf-8-sig")
        s = cv.summary(q)
    elif os.path.exists(CHECK_SUMMARY_CSV):
        s = pd.read_csv(CHECK_SUMMARY_CSV, encoding="utf-8-sig")
    else:
        st.info(f"검사 결과 파일이 없습니다 (`{CHECK_CSV}` 또는 `{CHECK_SUMMARY_CSV}`). README의 `quality_check.py` 실행 방법을 보세요.")
        return
    n = cv.count(s, "전체", "검사한 회사")
    zero = cv.count(s, "빨간불 개수", cv.BUCKETS[0])
    zero_unk = cv.count(s, "빨간불 개수", cv.BUCKETS[1])
    two = cv.count(s, "빨간불 개수", "2개") + cv.count(s, "빨간불 개수", "3개")
    two_post = cv.count(s, "빨간불 개수", "2개", "사후 점검 후") + cv.count(s, "빨간불 개수", "3개", "사후 점검 후")

    # 1. 한 줄 결론과 숫자 카드 (원래 판정)
    st.subheader(f"싸게 골라진 {n}개 중 세 검사를 모두 통과한 회사는 {zero}개뿐이고, {two}개는 빨간불이 2개 이상입니다")
    c1, c2, c3 = st.columns(3)
    c1.metric("검사한 회사", f"{n}개", help="저PBR·고ROE 선별(스크리닝 탭 기본값) 결과 회사 전부")
    c2.metric("빨간불 0개 (세 검사 모두 통과)", f"{zero}개",
              help=f"빨간불은 없지만 판정 못 한 검사(비교 불가·확인 못 함)가 있는 {zero_unk}개는 따로 셉니다.")
    c3.metric("빨간불 2개 이상", f"{two}개", help=f"사후 점검 후에는 {two_post}개")
    st.caption(f"숫자는 미리 정한 기준 그대로의 **원래 판정**입니다. 결과를 본 뒤 DART 원문과 대조한 **사후 점검 후**에는 "
               f"빨간불 2개 이상이 {two_post}개입니다. 빨간불 0개인데 판정 못 한 검사가 있는 회사 {zero_unk}개는 0개에 넣지 않았습니다.")

    # 2. 막대그래프 2개
    long = s.melt(id_vars=["구분", "항목"], value_vars=cv.VIEWS, var_name="기준", value_name="회사 수")
    b1 = long[(long["구분"] == "빨간불 개수") & long["항목"].isin(cv.BUCKETS)].copy()
    b1["항목"] = b1["항목"].replace({cv.BUCKETS[0]: "0개·모두 통과", cv.BUCKETS[1]: "0개·판정 못 함"})   # 축 글자가 겹치지 않게 짧게
    b2 = long[long["구분"].str.startswith("검사: ") & (long["항목"] == "빨간불")].copy()
    b2["항목"] = b2["구분"].str.replace("검사: ", "", regex=False)
    g1, g2 = st.columns(2)
    g1.altair_chart(check_bar(b1, "빨간불 개수별 회사 수"), width="stretch")
    g2.altair_chart(check_bar(b2, "검사별 빨간불이 켜진 회사 수"), width="stretch")
    st.caption("왼쪽: '0개·모두 통과'는 세 검사를 모두 통과한 회사, '0개·판정 못 함'은 빨간불은 없지만 비교 불가·확인 못 함인 검사가 있어 "
               "따로 센 회사입니다. 오른쪽: 한 회사에 빨간불이 여러 개면 검사마다 한 번씩 셉니다.")
    with st.expander("그래프 숫자 표로 보기 (판정 못 한 검사 포함)"):
        st.dataframe(s[["구분", "항목"] + cv.VIEWS], hide_index=True, width="stretch")

    # 3. 회사별 표 (로컬에만)
    st.subheader("회사별 결과")
    if local:
        t = cv.company_table(q)
        picked = st.multiselect("빨간불 개수로 골라 보기 (원래 판정 기준)", [0, 1, 2, 3], default=[0, 1, 2, 3])
        shown = t[t["빨간불 개수"].isin(picked)]
        st.caption(f"{len(shown)}개 / {len(t)}개. 검사 3개와 빨간불 개수는 **원래 판정 그대로**이고, 결과를 본 뒤 바뀐 내용은 "
                   "**사후 점검** 칸에만 적었습니다.")
        st.dataframe(shown, hide_index=True, width="stretch",
                     column_config={"사후 점검": st.column_config.TextColumn(width="large"),
                                    "판정 못 한 검사": st.column_config.NumberColumn(help="비교 불가·확인 못 함인 검사 수")})
    else:
        st.info("회사별 표는 공개판에 넣지 않았습니다 (회사 이름 대부분이 아직 공개되지 않음). 로컬에서 `quality_check.py`를 실행해 "
                f"`{CHECK_CSV}`가 있으면 보입니다.")

    # 4. 기준 설명, 5. 한계와 기준일
    st.subheader("세 가지 기준")
    st.markdown(CHECK_EXPLAIN)
    st.markdown("**한계**" + CHECK_LIMITS)
    d = s.iloc[0]
    st.caption(f"자료 기준일: 재무 {d['재무 기준']}, 검사 실행 {d['검사 실행']}, 사후 점검 {d['사후 점검']}, "
               f"대상 선별 {d['대상 선별']}. 읽은 파일: `{CHECK_CSV if local else CHECK_SUMMARY_CSV}`")


def screening_full():
    df, day, counts = screening_universe()
    st.caption(f"데이터 기준일: PBR {day} (`{latest_kospi_csv()}`), 재무는 `{FUNDAMENTALS_CSV}` (DART TTM)")
    c1, c2 = st.columns(2)
    pbr_pct = c1.slider("PBR 하위 %", 5, 100, 30, 5, help=PBR_HELP)
    roe_pct = c2.slider("3년 평균 ROE 상위 %", 5, 100, 30, 5, help=ROE_HELP)
    c1.caption(PBR_HELP.replace("PBR(", "**PBR**(", 1))
    c2.caption(ROE_HELP.replace("ROE(", "**ROE**(", 1))
    picked, n_low, pbr_limit, roe_limit = screen(df, pbr_pct / 100, roe_pct / 100)
    q1, q2 = st.columns([2, 3])
    query = q1.text_input("회사명 검색", "")
    decline_view = q2.radio("📉 이익 감소 종목", ["모두 보기", "📉만 보기", "📉 숨기기"], horizontal=True, help=DECLINE_HELP)
    shown = picked[picked["회사명"].str.contains(query, case=False, regex=False)] if query else picked
    if decline_view == "📉만 보기":
        shown = shown[shown["이익 감소"]]
    elif decline_view == "📉 숨기기":
        shown = shown[~shown["이익 감소"]]
    n_flag = int((picked["일회성 의심"] != "").sum())
    n_decline = int(picked["이익 감소"].sum())
    st.markdown(
        f"대상 {counts['대상']}개 (금융업·적자 제외) → PBR 하위 {pbr_pct}% **{n_low}개** (PBR {pbr_limit:g} 이하) "
        f"→ 3년 평균 ROE 상위 {roe_pct}% **{len(picked)}개** (ROE {roe_limit:g}% 이상), 일회성 의심 {n_flag}개, 📉 이익 감소 {n_decline}개"
        + (f" · 보이는 종목 {len(shown)}개" if len(shown) != len(picked) else ""))
    view = shown[["순위", "종목코드", "회사명", "PBR", "3년 평균 ROE(%)", "최근 1년 ROE(%)", "이익 감소",
                  "TTM PER", "KRX PER", "시가총액(보통주+우선주)", "일회성 의심"]].copy()
    view["시가총액(억원)"] = (view.pop("시가총액(보통주+우선주)") / 1e8).round(0).astype(int)
    view["이익 감소"] = view["이익 감소"].map(lambda v: "📉 이익 감소" if v else "")
    view["일회성 의심"] = view["일회성 의심"].map(lambda v: "⚠️ 의심" if v else "")
    num = lambda h=None: st.column_config.NumberColumn(help=h, format="%.2f")  # noqa: E731
    st.dataframe(view, hide_index=True, width="stretch",
                 column_config={"PBR": num(PBR_HELP), "3년 평균 ROE(%)": num(ROE_HELP),
                                "최근 1년 ROE(%)": num(RECENT_ROE_HELP), "TTM PER": num(), "KRX PER": num(),
                                "시가총액(억원)": st.column_config.NumberColumn(format="localized"),
                                "이익 감소": st.column_config.TextColumn(help=DECLINE_HELP),
                                "일회성 의심": st.column_config.TextColumn(help=ONEOFF_HELP)})
    st.caption(RECENT_ROE_HELP)
    st.caption(DECLINE_HELP)
    st.caption(ONEOFF_HELP)


def main():
    st.set_page_config(page_title="한국 주식 퀀트 대시보드", layout="wide")
    st.title("한국 주식 퀀트 대시보드")
    st.caption("가치 스크리닝, 10년 백테스트, 딥 모멘텀 논문 재현")
    tab1, tab2, tab3, tab4 = st.tabs(["스크리닝", "백테스트", "딥 모멘텀", "싼 주식, 진짜일까 함정일까"])

    with tab1:
        if latest_kospi_csv() and os.path.exists(FUNDAMENTALS_CSV) and os.path.exists(FINANCIALS_CSV):
            screening_full()
        else:
            screening_fallback()

    with tab2:
        st.info("고정 규칙을 2016–2026 전체 기간에 적용한 결과이며 IS/OOS를 나누지 않았고, 같은 기간에서 여러 규칙을 비교했습니다.")
        table, ends = yearly_returns()
        st.caption(f"매년 12월 첫 거래일에 사서 1년 보유 ({table.index[0]} → {ends.iloc[-1]}, 기준일 {len(table)}개). "
                   "동일 비중(시총가중 제외), 전략·후보는 매수·매도 비용 0.3%씩 뺀 값, 배당 미포함.")
        chosen = st.multiselect("보고 싶은 전략", list(YEARLY), default=DEFAULT_SHOWN)
        years = [int(table.index[0][:4])] + [int(e[:4]) for e in ends.values]   # 점마다 연도 (2016~2026)
        assert len(set(years)) == len(years)
        start, end = st.slider("기간 (시작 연도 – 끝 연도)", years[0], years[-1], (years[0], years[-1]))
        if start >= end:
            st.warning("끝 연도를 시작 연도보다 뒤로 골라 주세요.")
        elif chosen:
            i0, i1 = years.index(start), years.index(end)   # 기준일 i0 ~ i1-1 의 1년 수익률을 잇는다
            period = table[chosen].iloc[i0:i1]
            dates = ([table.index[0]] + list(ends.values))[i0:i1 + 1]
            cum = cumulative(period)
            st.subheader(f"누적 수익률 (%), {dates[0]} → {dates[-1]}")
            st.altair_chart(cumulative_chart(cum, years[i0:i1 + 1], dates), width="stretch")
            total = cum.iloc[-1]
            annual = ((1 + total / 100) ** (1 / len(period)) - 1) * 100
            st.dataframe(pd.DataFrame({f"{start}→{end} 누적(%)": total.round(1),
                                       f"연평균(%, {len(period)}년)": annual.round(2)}).T, width="stretch")
            st.subheader("연도별 수익률 (%)")
            yearly = period.copy()
            yearly.index = [f"{b} → {e}" for b, e in zip(period.index, ends.values[i0:i1])]
            yearly.index.name = "기준일 → 종료일"
            st.dataframe(yearly.round(2), width="stretch")
        st.subheader("결론: 저PBR+고ROE는 10년간 시장을 이기지 못했다")
        st.caption(f"아래 숫자는 위에서 고른 기간과 상관없이 전체 10년({table.index[0]} → {ends.iloc[-1]}) 기준입니다.")
        st.markdown(
            "- **결과:** value 전략 10년 누적 23.7%(연 2.1%)로 KOSPI 170.4%(연 10.5%)에 크게 뒤졌고, "
            "같은 후보 전체를 동일 비중으로 산 38.7%보다도 낮았습니다. KOSPI를 이긴 해는 10년 중 2년입니다.\n"
            "- **이유 1, 가치함정:** 싸 보이는 종목 중 계속 싼 채로 머문 회사가 많았습니다. 종합 건설업은 40번 선별돼 "
            "평균 −11.7%였고, 한신공영은 8년 연속 선별돼 그 해들만 복리로 −58%였습니다.\n"
            "- **이유 2, 대형주 장세:** 소수 대형주가 지수를 끌어올린 해(2024·2025 기준일)에는 동일 비중으로 산 중소형 "
            "저PBR 종목이 KOSPI보다 25–45%p 뒤졌습니다. 후보 전체를 시총가중하면 205.6%로 KOSPI와 비슷해집니다.\n"
            "- **바꿔 봐도 비슷합니다:** 부채비율 200% 초과 제외 27.6%, 모멘텀 21.1%. value_mom(56.3%)은 남은 종목이 "
            "몇 개뿐인 해가 많아 운일 가능성이 큽니다.")

    with tab3:
        dm_tab()

    with tab4:
        check_tab()

    st.divider()
    st.caption("투자 권유가 아닌 학습용 프로젝트입니다. 과거 결과는 미래 수익을 보장하지 않습니다.")


if __name__ == "__main__":
    main()
