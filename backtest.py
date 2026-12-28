"""저PBR·고ROE 선별(screen.py 규칙)을 과거 기준일로 되돌려 1년 수익률을 확인한다.

  .venv/bin/python backtest.py                    # 기준일 = BASE_MONTH(2025년 12월) 첫 거래일
  .venv/bin/python backtest.py --base 202212      # 다른 달
  .venv/bin/python backtest.py --years 2016-2025  # 해마다 12월 첫 거래일 기준으로 반복
  .venv/bin/python backtest.py --limit 20         # 앞 20개 회사로만 시험
  .venv/bin/python backtest.py --years 2016-2025 --weight cap  # 시가총액 가중 (결과는 *_cap.csv)
  .venv/bin/python backtest.py --years 2016-2025 --max-debt 200  # 부채비율 200% 초과 제외 (*_debt200.csv)
  .venv/bin/python backtest.py --years 2016-2025 --strategy momentum   # 12-1 모멘텀 상위 10% (*_momentum.csv)
  .venv/bin/python backtest.py --years 2016-2025 --strategy value_mom  # 저PBR·고ROE 중 모멘텀 ≤ 0 제외

기준일 = 그 달의 첫 거래일. 그날 장 마감 때 알 수 있던 정보만 쓴다.
  - 종목 목록·시가총액: 기준일의 KOSPI 상장 종목과 종가 기준 시가총액 (KRX)
  - 재무제표: DART 접수번호(rcept_no) 앞 8자리 = 접수일. 기준일 이전 접수 보고서만 쓴다.
              나중에 정정공시가 나와 DART에 정정본만 남은 보고서는 원본을 볼 수 없어서
              더 오래된 보고서로 내려가거나(자기자본·TTM), 그 회사를 제외한다(ROE).
  - ROE: 기준일 전년까지 ROE_YEARS개 사업보고서, 기초·기말 평균 지배주주지분 (ttm.py와 같은 방식).
         DART 전체 재무제표는 DART_FIRST_YEAR 사업보고서부터 있어서, 그 이전 해는 빼고 있는 해만 평균
  - PBR: 기준일 시가총액(보통주+우선주) ÷ 기준일 전에 공시된 가장 최근 지배주주지분
  - 적자 제외: 기준일 전에 공시된 가장 최근 분기 기준 TTM 지배주주 순이익 ≤ 0
               (작년 같은 분기 보고서가 없으면 더 이전 보고서 → 마지막엔 직전 사업보고서 연간 순이익)
  - 금융업: DART 업종 코드 64~66 (649 지주회사는 위 재무상태표의 유동자산 구분으로 판단)
  - --max-debt N: 부채비율(부채총계 ÷ 자본총계 × 100, 비지배지분 포함 자본총계)이 N%를 넘는 회사를
                  PBR·ROE 선별 전에 후보에서 뺀다. PBR에 쓴 것과 같은 '기준일 전에 공시된 가장 최근
                  재무상태표'를 쓴다. 부채 값을 못 구한 회사는 빼지 않고 개수만 센다

--strategy (선별 방법, 후보 = 위 제외 조건을 통과한 회사):
  - value(기본): PBR 하위 PBR_RATIO → 그중 3년 평균 ROE 상위 ROE_RATIO
  - momentum: 후보 전체에서 12-1 모멘텀 상위 MOMENTUM_RATIO
  - value_mom: value 선별 종목 중 12-1 모멘텀 ≤ 0 인 종목을 뺀다 (모멘텀을 못 구한 종목은 남기고 센다)
  12-1 모멘텀 = 기준일 12개월 전 종가 → 1개월 전 종가 수익률 (각각 그날 또는 그 전 마지막 거래일 종가).
  1개월 전 이후 가격은 읽지 않는다. 12개월 전에 상장돼 있지 않았으면 모멘텀 없음

선별된 종목을 기준일 종가에 같은 금액씩 사서 HOLD_YEARS년 뒤(또는 최신 거래일) 종가에 판다.
  - --weight cap: 같은 금액 대신 기준일 보통주 시가총액에 비례해서 산다 (전략·후보 전체 모두).
                  기준일 이후 시가총액은 쓰지 않는다 (미래 정보 차단). 가격 없는 종목은 빼고 나머지로 비중을 다시 나눈다
  - 매수·매도 때 각각 BUY_COST, SELL_COST를 뗀다
  - 그 사이 상장폐지된 종목은 −100%
  - 비교: 후보(선별 전 대상) 전체 동일 비중, KOSPI 지수, macro.csv 기준금리로 굴린 예금(단리, 세전)

주가 출처 (pykrx):
  - 종목 목록·시가총액·KOSPI 지수·상장 여부: KRX 정보데이터시스템 → 로그인 필요.
    collect.py와 같은 환경 변수 KRX_ID, KRX_PW를 쓴다 (터미널에서 export, 또는 .env에 저장)
  - 종목별 일별 종가: 네이버 금융 수정주가 (액면분할 등 반영, 배당은 미포함)
"""

import argparse
import contextlib
import csv
import datetime
import gzip
import io
import json
import os
import statistics
import sys
import time
import warnings

import requests
from dotenv import load_dotenv

load_dotenv()  # pykrx가 KRX_ID, KRX_PW 환경 변수를 읽으므로 import 전에 불러온다
warnings.filterwarnings("ignore")

class _LazyStock:
    """pykrx.stock을 처음 쓸 때 import한다 (pykrx는 import만 해도 KRX에 로그인할 수 있음).
    BLOCK_PYKRX가 True면 import하지 않고 멈춘다: 실시간 경로는 KRX Open API(krx_openapi.py)만 쓰고,
    실패해도 조용히 pykrx로 돌아가지 않는다 (LIVE_PLAN.md 9절)."""

    def __getattr__(self, name):
        if BLOCK_PYKRX:
            raise KrxError(f"pykrx 사용 금지 경로에서 pykrx.stock.{name}을 부름 (KRX Open API 실패 시 pykrx로 대신하지 않음)")
        from pykrx import stock as real
        return getattr(real, name)


BLOCK_PYKRX = False
stock = _LazyStock()

import ttm  # noqa: E402
from screen import FINANCIAL_PREFIXES, PBR_RATIO, ROE_RATIO, take_highest, take_lowest  # noqa: E402
from ttm import DartError, DartLimitError  # noqa: E402

# ---------------------------------------------------------------
# 조건 값
# ---------------------------------------------------------------
BASE_MONTH = "202512"    # 이 달의 첫 거래일이 기준일(매수일)
HOLD_YEARS = 1           # 보유 기간
BUY_COST = 0.003         # 매수 비용 0.3%
SELL_COST = 0.003        # 매도 비용 0.3%
ROE_YEARS = 3            # 기준일 전년까지 몇 개 사업보고서로 ROE 평균을 낼지
DART_FIRST_YEAR = 2015   # DART 전체 재무제표(fnlttSinglAcntAll)가 있는 첫 사업연도
CALENDAR_TICKER = "005930"  # 거래일 달력을 만들 때 쓰는 종목 (삼성전자)
KOSPI_INDEX = "1001"        # KRX 지수 코드: 코스피

KRX_CACHE = "krx_cache"
CACHE_READ_DIRS = []     # 읽기만 하는 캐시 폴더 (실시간 실행: 새 캐시는 live_data/YYYY-MM/cache에 쓰고 krx_cache는 읽기만)
OFFLINE = False          # True면 캐시에 없을 때 받지 않고 오류 (리허설용)
MACRO_CSV = "macro.csv"
PICKS_CSV = "backtest_picks.csv"
UNIVERSE_CSV = "backtest_universe.csv"
YEARLY_CSV = "backtest_yearly.csv"
PICKS_ALL_CSV = "backtest_picks_all.csv"
UNIVERSE_ALL_CSV = "backtest_universe_all.csv"
WEIGHTS = {"equal": "동일 비중", "cap": "시가총액 가중"}
STRATEGIES = {"value": "저PBR·고ROE", "momentum": "12-1 모멘텀", "value_mom": "저PBR·고ROE + 모멘텀 > 0"}
MOMENTUM_RATIO = 0.10    # momentum: 후보 중 12-1 모멘텀 상위 비율

PICKS_HEADER = ["기준일", "순위", "종목코드", "회사명", "업종코드", "PBR", "3년 평균 ROE(%)", "TTM 순이익(억원)",
                "시가총액(억원)", "매수일", "매수가", "매도일", "매도가", "상태",
                "수익률(비용 전 %)", "수익률(비용 후 %)", "사용 공시 최신 접수일"]
PICKS_CAP_HEADER = PICKS_HEADER + ["보통주 시가총액(억원)", "시총 비중(%)"]
DEBT_COLUMNS = ["부채비율(%)", "부채 출처"]  # --max-debt 때만 결과 파일에 붙인다
MOMENTUM_COLUMNS = ["12-1 모멘텀(%)", "모멘텀 시작일", "모멘텀 끝일"]  # --strategy momentum/value_mom 때만
YEARLY_MOMENTUM_COLUMNS = ["모멘텀 기준(%)", "모멘텀 ≤ 0 제외(value 선별 중)", "모멘텀 없음"]
UNIVERSE_HEADER = ["기준일", "종목코드", "회사명", "업종코드", "시가총액(억원)", "지배주주지분(억원)", "자기자본 출처",
                   "PBR", "TTM 순이익(억원)", "TTM 출처", "3년 평균 ROE(%)", "ROE 연도", "사용 공시 최신 접수일",
                   "결과", "이유", "상태", "수익률(비용 후 %)"]
YEARLY_HEADER = ["기준일", "종료일", "기준금리 시작(%)", "기준금리 끝(%)", "기준금리 변화(%p)",
                 "ROE 연도", "대상 수", "선별 수", "PBR 기준", "ROE 기준(%)",
                 "전략(비용 후 %)", "전략(비용 전 %)", "후보 전체(비용 후 %)", "KOSPI(%)", "예금(%)",
                 "전략−KOSPI(%p)", "전략−후보(%p)", "전략(상폐=마지막가 %)", "후보 전체(상폐=마지막가 %)",
                 "상장폐지(선별)", "상장폐지(후보)", "가격 없음(후보)",
                 "기준일 이후 정정 제외"]
YEARLY_DEBT_COLUMNS = ["부채비율 기준(%)", "부채비율 초과 제외", "부채 데이터 없음(후보)"]

# 분기 보고서의 손익 누적 칸: 3분기·반기는 thstrm_add_amount(누적), 1분기는 thstrm_amount(3개월 = 누적)
CUM_FIELD = {"11014": "thstrm_add_amount", "11012": "thstrm_add_amount", "11013": "thstrm_amount"}


class KrxError(Exception):
    """KRX 데이터를 받지 못했을 때."""


class LookAheadError(DartError):
    """기준일 이후에 접수된 보고서라 쓸 수 없을 때."""


# ---------------------------------------------------------------
# 날짜
# ---------------------------------------------------------------

def ymd(d):
    return d.strftime("%Y%m%d")


def to_date(text):
    return datetime.date(int(text[:4]), int(text[4:6]), int(text[6:]))


def dash(text):
    return f"{text[:4]}-{text[4:6]}-{text[6:]}"


def add_years(text, years):
    d = datetime.date(int(text[:4]) + years, int(text[4:6]), 1)
    day = int(text[6:])
    while True:  # 2월 29일 같은 날짜가 없으면 하루씩 당긴다
        try:
            return ymd(d.replace(day=day))
        except ValueError:
            day -= 1


def add_months(text, months):
    """YYYYMMDD에 months달을 더한다 (음수면 뺀다). 그 달에 같은 날이 없으면 말일."""
    total = int(text[:4]) * 12 + int(text[4:6]) - 1 + months
    year, month, day = total // 12, total % 12 + 1, int(text[6:])
    while True:
        try:
            return ymd(datetime.date(year, month, day))
        except ValueError:
            day -= 1


def recent_periods(base_date):
    """기준일 기준으로 가장 최근 보고서부터 차례대로: (연도, 보고서 코드)."""
    year = int(base_date[:4])
    periods = []
    for y in (year, year - 1, year - 2):
        # 결산기 말 기준 최신순: 3분기(9월) → 반기(6월) → 1분기(3월) → 전년 사업보고서(12월)
        periods += [(y, "11014"), (y, "11012"), (y, "11013"), (y - 1, "11011")]
    return periods


def roe_years(base_date):
    """기준일 전년까지 ROE_YEARS개 사업연도 중 DART에 있는 해."""
    last = int(base_date[:4]) - 1
    return [y for y in range(last - ROE_YEARS + 1, last + 1) if y >= DART_FIRST_YEAR]


# ---------------------------------------------------------------
# KRX / 네이버 주가 (pykrx) + 캐시
# ---------------------------------------------------------------

def cached(name, fetch):
    """krx_cache/{name}.json.gz에 저장된 값이 있으면 쓰고, 없으면 fetch()로 받아 저장한다.

    과거 날짜의 시세는 바뀌지 않으므로 기한 없이 재사용한다 (빈 결과는 저장하지 않음).
    """
    path = os.path.join(KRX_CACHE, name + ".json.gz")
    for p in [path] + [os.path.join(d, name + ".json.gz") for d in CACHE_READ_DIRS]:
        if os.path.exists(p):
            with gzip.open(p, "rt", encoding="utf-8") as f:
                return json.load(f)
    if OFFLINE:
        raise KrxError(f"오프라인 실행인데 캐시에 없음: {name}")
    with contextlib.redirect_stdout(io.StringIO()):  # pykrx의 로그인·오류 안내문은 숨긴다
        data = fetch()
    if data:
        os.makedirs(KRX_CACHE, exist_ok=True)
        tmp = path + ".tmp"
        with gzip.open(tmp, "wt", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)
        os.replace(tmp, path)
    return data


def closes(ticker, start, end):
    """네이버 수정주가 종가 [(YYYYMMDD, 종가), ...]. 로그인 없이 받을 수 있다. 못 받으면 []."""
    def fetch():
        for attempt in range(3):  # 네이버 응답이 가끔 비거나 끊겨서 세 번까지 시도
            try:
                df = stock.get_market_ohlcv(start, end, ticker)
                if len(df):
                    return [[ymd(d), float(c)] for d, c in zip(df.index, df["종가"])]
            except Exception:
                pass
            time.sleep(1 + attempt)
        return []
    # 과거 구간만 영구 캐시. 오늘이 들어간 구간은 날짜까지 이름에 넣어 매일 새로 받는다
    suffix = "" if end < ymd(datetime.date.today()) else "_" + ymd(datetime.date.today())
    return cached(f"ohlcv_{ticker}_{start}_{end}{suffix}", fetch)


def cached_series(ticker, start, end):
    """krx_cache에 이미 있는 이 종목의 종가 파일 중 [start, end]를 덮는 것. 없으면 None.

    backtest가 해마다 받아 둔 '기준일 한 달 전 ~ 1년 뒤' 파일을 다음 해 모멘텀 계산에 다시 쓰기 위한 것.
    """
    prefix = f"ohlcv_{ticker}_"
    for name in sorted(os.listdir(KRX_CACHE)):
        if not (name.startswith(prefix) and name.endswith(".json.gz")):
            continue
        parts = name[len(prefix):-len(".json.gz")].split("_")
        if len(parts) >= 2 and parts[0] <= start and parts[1] >= end:
            with gzip.open(os.path.join(KRX_CACHE, name), "rt", encoding="utf-8") as f:
                return json.load(f)
    return None


def momentum_12_1(ticker, base_date):
    """12-1 모멘텀 (12개월 전 종가 → 1개월 전 종가 수익률, 시작일, 끝일). 못 구하면 (None, '', '').

    1개월 전 날짜보다 뒤의 가격은 잘라 버리고 본다 (기준일 이후는 물론 직전 한 달도 쓰지 않는다).
    """
    t12, t1 = add_months(base_date, -12), add_months(base_date, -1)
    series = [(d, p) for d, p in (cached_series(ticker, t12, t1) or []) if d <= t1]
    d12, p12 = price_on_or_before(series, t12)
    if not p12:  # 캐시가 없거나, 있어도 12개월 전 종가가 없으면 (그날 거래정지 등) 한 달 앞부터 새로 받는다
        start = ymd(to_date(t12) - datetime.timedelta(days=31))
        series = [(d, p) for d, p in closes(ticker, start, t1) if d <= t1]
        d12, p12 = price_on_or_before(series, t12)
    d1, p1 = price_on_or_before(series, t1)
    if not p12 or not p1:  # 12개월 전에 아직 상장 전 등
        return None, "", ""
    assert d1 < base_date, f"{ticker}: 모멘텀에 기준일 이후 가격 사용 {d1}"
    return p1 / p12 - 1, dash(d12), dash(d1)


def trading_days(start, end):
    return [d for d, _ in closes(CALENDAR_TICKER, start, end)]


def need_login(what):
    return KrxError(f"KRX에서 {what}을(를) 받지 못했습니다. .env에 KRX_ID, KRX_PW를 넣었는지 확인하세요.")


def listed_tickers(date, market):
    """그날 그 시장에 상장된 종목 {코드: 이름}."""
    def fetch():
        return {t: stock.get_market_ticker_name(t) for t in stock.get_market_ticker_list(date, market=market)}
    data = cached(f"tickers_{market}_{date}", fetch)
    if not data:
        raise need_login(f"{date} {market} 종목 목록")
    return data


def market_caps(date, market="KOSPI"):
    """그날 market(KOSPI/KOSDAQ) 종목별 {코드: [종가, 시가총액, 상장주식수]}."""
    def fetch():
        df = stock.get_market_cap(date, market=market)
        return {t: [float(r["종가"]), float(r["시가총액"]), float(r["상장주식수"])] for t, r in df.iterrows()}
    try:
        data = cached(f"marketcap_{market}_{date}", fetch)
    except Exception:
        data = None
    if not data:
        raise need_login(f"{date} {market} 시가총액")
    return data


def kospi_closes(start, end):
    def fetch():
        df = stock.get_index_ohlcv(start, end, KOSPI_INDEX)
        return [[ymd(d), float(c)] for d, c in zip(df.index, df["종가"])]
    try:
        data = cached(f"index_{KOSPI_INDEX}_{start}_{end}", fetch)
    except Exception:
        data = None
    if not data:
        raise need_login("KOSPI 지수")
    return data


# ---------------------------------------------------------------
# DART: 기준일 이전 공시만 쓰기
# ---------------------------------------------------------------

def filed_date(corp_code, year, reprt_code):
    """보고서 접수일(YYYYMMDD). 보고서가 없으면 DartError."""
    rows, _ = ttm.load_report(corp_code, year, reprt_code)
    return rows[0]["rcept_no"][:8]


def require_before(corp_code, year, reprt_code, base_date, used):
    """보고서가 기준일 이전 접수인지 확인하고 접수일을 used에 모은다. 아니면 LookAheadError."""
    date = filed_date(corp_code, year, reprt_code)
    if date >= base_date:
        raise LookAheadError(f"{year}년 {ttm.REPORT_NAMES[reprt_code]} 접수일 {dash(date)} ≥ 기준일 "
                             f"(정정공시 등으로 기준일 이전 원본을 볼 수 없음)")
    used.append(date)
    return date


def filed_reports(corp_code, base_date):
    """기준일 이전에 접수된 보고서를 최근 것부터 차례로 (연도, 보고서 코드)."""
    for year, reprt_code in recent_periods(base_date):
        if year < DART_FIRST_YEAR or (year == DART_FIRST_YEAR and reprt_code != "11011"):
            continue  # DART에 없는 기간은 부르지 않는다
        try:
            date = filed_date(corp_code, year, reprt_code)
        except DartLimitError:
            raise
        except DartError:
            continue
        if date < base_date:
            yield year, reprt_code


def label(year, reprt_code):
    return f"{year}년 {ttm.REPORT_NAMES[reprt_code]}"


def pit_equity(corp_code, base_date, used):
    """기준일 전에 공시된 가장 최근 지배주주지분과, 그 보고서에 유동자산 구분이 있는지."""
    for year, reprt_code in filed_reports(corp_code, base_date):
        item = ttm.owners_equity(corp_code, year, reprt_code, "thstrm_amount")
        used.append(filed_date(corp_code, year, reprt_code))
        rows, _ = ttm.load_report(corp_code, year, reprt_code)
        current = any(r["sj_div"] == "BS" and r["account_id"] == "ifrs-full_CurrentAssets" for r in rows)
        return item["amount"], label(year, reprt_code), current, (year, reprt_code)
    raise DartError("기준일 이전에 공시된 재무제표가 없음")


def debt_ratio(corp_code, year, reprt_code):
    """그 보고서 재무상태표의 부채비율(%) = 부채총계 ÷ 자본총계 × 100. 자본총계 ≤ 0(완전 자본잠식)이면 inf.

    pit_equity가 고른 보고서(기준일 전에 공시된 가장 최근 것)를 그대로 쓰므로 미래 정보가 섞이지 않는다.
    자본총계는 비지배지분을 포함한 전체. 표준 계정코드가 없으면 이름으로 찾는다.
    """
    rows, _ = ttm.load_report(corp_code, year, reprt_code)

    def total(account_id, name):
        row = ttm.find_row(rows, ttm.BALANCE_SHEET, lambda r: r["account_id"] == account_id)
        row = row or ttm.find_row(rows, ttm.BALANCE_SHEET, lambda r: r["account_nm"].replace(" ", "") == name)
        value = ttm.amount_of(row, "thstrm_amount") if row else None
        if value is None:
            raise DartError(f"{label(year, reprt_code)}에서 {name}를 찾지 못함")
        return value

    liabilities = total("ifrs-full_Liabilities", "부채총계")
    equity = total("ifrs-full_Equity", "자본총계")
    return (liabilities / equity * 100 if equity > 0 else float("inf")), label(year, reprt_code)


def pit_ttm(corp_code, base_date, used):
    """기준일 전에 공시된 가장 최근 보고서 기준 TTM 지배주주 순이익.

    분기·반기 보고서면 TTM = 올해 누적 + (작년 연간 − 작년 같은 기간 누적), 사업보고서면 연간 그대로.
    작년 같은 기간 보고서가 없거나 기준일 이후 정정됐으면 그다음 최근 보고서로 내려간다.
    """
    last_error = None
    for year, reprt_code in filed_reports(corp_code, base_date):
        if reprt_code == "11011":
            used.append(filed_date(corp_code, year, reprt_code))
            return ttm.owners_profit(corp_code, year, "11011", "thstrm_amount")["amount"], label(year, "11011")
        field = CUM_FIELD[reprt_code]
        dates = []
        try:
            for y, rc in ((year, reprt_code), (year - 1, "11011"), (year - 1, reprt_code)):
                require_before(corp_code, y, rc, base_date, dates)
            this_cum = ttm.owners_profit(corp_code, year, reprt_code, field)["amount"]
            last_annual = ttm.owners_profit(corp_code, year - 1, "11011", "thstrm_amount")["amount"]
            last_cum = ttm.owners_profit(corp_code, year - 1, reprt_code, field)["amount"]
        except DartLimitError:
            raise
        except DartError as e:
            last_error = e
            continue
        used.extend(dates)
        return this_cum + last_annual - last_cum, f"{label(year, reprt_code)} 기준"
    raise last_error or DartError("기준일 이전에 공시된 손익계산서가 없음")


def pit_roe(corp_code, base_date, years, used):
    """years 사업보고서 ROE(%) 평균. ttm.roe_history와 같은 계산."""
    roes = []
    for year in years:
        require_before(corp_code, year, "11011", base_date, used)
        profit = ttm.owners_profit(corp_code, year, "11011", "thstrm_amount")["amount"]
        end_equity = ttm.owners_equity(corp_code, year, "11011", "thstrm_amount")["amount"]
        try:
            begin_equity = ttm.owners_equity(corp_code, year, "11011", "frmtrm_amount")["amount"]
        except DartError:
            require_before(corp_code, year - 1, "11011", base_date, used)
            begin_equity = ttm.owners_equity(corp_code, year - 1, "11011", "thstrm_amount")["amount"]
        avg_equity = (begin_equity + end_equity) / 2
        if avg_equity <= 0:
            raise DartError(f"{year}년 평균 지배주주지분이 0 이하라 ROE 계산 불가")
        roes.append(profit / avg_equity * 100)
    return sum(roes) / len(roes)


def is_financial(corp_code, has_current_assets):
    """(금융업 여부, 업종 코드). screen.classify_financial과 같은 규칙, 재무상태표만 기준일 이전 것."""
    induty = ttm.company_info(corp_code).get("induty_code", "")
    if not induty.startswith(FINANCIAL_PREFIXES):
        return False, induty
    if induty.startswith("649"):
        return not has_current_assets, induty
    return True, induty


# ---------------------------------------------------------------
# 선별
# ---------------------------------------------------------------

def common_stocks(tickers):
    """우선주를 빼고, 보통주마다 같은 회사 우선주 코드 목록을 붙인다."""
    commons = {}
    for code, name in tickers.items():
        if code[5] != "0" and "우" in name and any(ttm.is_preferred_of(code, name, c) for c in tickers):
            continue
        commons[code] = {"name": name, "preferred": []}
    for code, name in tickers.items():
        for common in commons:
            if ttm.is_preferred_of(code, name, common):
                commons[common]["preferred"].append(code)
    return commons


def eok(won):
    return "" if won is None else round(won / 1e8)


def evaluate(code, info, caps, base_date, years):
    """한 회사의 기준일 지표. 결과 dict (제외면 '결과'에 이유)."""
    row = {"기준일": dash(base_date), "종목코드": code, "회사명": info["name"], "결과": "", "이유": ""}
    used = []
    try:
        corp_code, _ = ttm.find_corp_code(code)
        if code not in caps:
            raise DartError("기준일 시가총액 없음")
        market_cap = caps[code][1] + sum(caps[p][1] for p in info["preferred"] if p in caps)
        row["시가총액(억원)"] = eok(market_cap)
        row["common_cap"] = caps[code][1]  # 시가총액 가중 때 비중: 실제로 사는 보통주의 기준일 시가총액
        row["보통주 시가총액(억원)"] = eok(caps[code][1])

        # 은행·보험·증권(649 지주 제외)은 재무제표 없이 업종 코드만으로 금융업 판단
        # (예전 해에는 DART에 금융회사 전체 재무제표가 없는 경우가 많다)
        induty = ttm.company_info(corp_code).get("induty_code", "")
        row["업종코드"] = induty
        if induty.startswith(FINANCIAL_PREFIXES) and not induty.startswith("649"):
            row.update({"결과": "제외", "이유": "금융업"})
            return row

        equity, equity_source, current_assets, report = pit_equity(corp_code, base_date, used)
        row.update({"지배주주지분(억원)": eok(equity), "자기자본 출처": equity_source})
        try:  # --max-debt용. 못 구해도 이 회사를 빼지는 않는다
            ratio, row["부채 출처"] = debt_ratio(corp_code, *report)
            row["debt_ratio"] = ratio
            row["부채비율(%)"] = "자본잠식" if ratio == float("inf") else round(ratio, 1)
        except DartLimitError:
            raise
        except (DartError, KeyError) as e:
            row["debt_ratio"] = None
            row["부채 출처"] = f"없음: {e}"
        financial, induty = is_financial(corp_code, current_assets)
        if financial:
            row.update({"결과": "제외", "이유": "금융업"})
            return row
        if equity <= 0:
            raise DartError("지배주주지분 0 이하(자본잠식)")
        row["PBR"] = round(market_cap / equity, 3)

        profit, ttm_source = pit_ttm(corp_code, base_date, used)
        row.update({"TTM 순이익(억원)": eok(profit), "TTM 출처": ttm_source})
        if profit <= 0:
            row.update({"결과": "제외", "이유": "TTM 적자"})
            return row

        row["3년 평균 ROE(%)"] = round(pit_roe(corp_code, base_date, years, used), 2)
        row["ROE 연도"] = f"{years[0]}~{years[-1]}" if len(years) > 1 else str(years[0])
        row["결과"] = "대상"
    except DartLimitError:
        raise
    except (DartError, KeyError) as e:
        row.update({"결과": "제외", "이유": f"계산 실패: {e}"})
    finally:
        if used:
            assert max(used) < base_date, f"{code}: 기준일 이후 공시 사용 {max(used)}"  # 미래 정보 차단 확인
            row["사용 공시 최신 접수일"] = dash(max(used))
    return row


# ---------------------------------------------------------------
# 수익률
# ---------------------------------------------------------------

def price_on_or_before(series, date):
    found = [(d, p) for d, p in series if d <= date]
    return found[-1] if found else (None, None)


def stock_return(code, base_date, end_date, still_listed):
    """종목 하나를 기준일에 사서 종료일에 판 결과 dict. 가격을 못 구하면 KrxError."""
    start = ymd(to_date(base_date) - datetime.timedelta(days=31))  # 기준일에 거래정지였을 때를 위해 한 달 전부터
    series = closes(code, start, end_date)
    buy_day, buy = price_on_or_before(series, base_date)
    result = {"매수일": dash(buy_day) if buy_day else "", "매수가": buy or ""}
    if code not in still_listed:
        last_day, last = series[-1] if series else ("", None)
        result.update({"매도일": dash(last_day) if last_day else "", "매도가": "", "gross": -1.0, "net": -1.0,
                       "상태": f"상장폐지 (마지막 거래 {dash(last_day) if last_day else '?'})"})
        # 참고용: 합병·공개매수로 폐지되면 보통 마지막 가격 근처 가치를 받는다 → 마지막 거래가에 팔았다고 보면
        if buy and last:
            result["net_last"] = (1 - BUY_COST) * (last / buy) * (1 - SELL_COST) - 1
    else:
        sell_day, sell = price_on_or_before(series, end_date)
        if not buy or not sell:
            raise KrxError(f"{code} 종가를 찾지 못함")
        result.update({
            "매도일": dash(sell_day), "매도가": sell,
            "상태": "보유" if sell_day == end_date else f"거래정지 추정 (마지막 거래 {dash(sell_day)})",
            "gross": sell / buy - 1,
            "net": (1 - BUY_COST) * (sell / buy) * (1 - SELL_COST) - 1,
        })
        result["net_last"] = result["net"]
    result["수익률(비용 전 %)"] = pct(result["gross"])
    result["수익률(비용 후 %)"] = pct(result["net"])
    return result


def load_rates():
    rates = {}
    with open(MACRO_CSV, encoding="utf-8-sig") as f:
        for r in csv.DictReader(f):
            if r["base_rate"]:
                rates[r["날짜"]] = float(r["base_rate"])
    return rates


def rate_at(rates, day):
    """그날 적용되던 기준금리 ≈ 전달 말 기준금리."""
    prev = (day.replace(day=1) - datetime.timedelta(days=1)).strftime("%Y-%m")
    if prev not in rates:
        raise SystemExit(f"{MACRO_CSV}에 {prev} 기준금리가 없습니다. ecos.py를 다시 실행하세요.")
    return rates[prev]


def deposit_return(base_date, end_date):
    """macro.csv 기준금리로 굴린 예금 수익률 (단리, 실제 일수/365, 세전), 시작·끝 금리.

    하루하루 '그 달 초에 적용되던 금리' = 전달 말 기준금리를 쓴다 (월 중간 변경은 다음 달부터 반영).
    """
    rates = load_rates()
    day, end = to_date(base_date), to_date(end_date)
    total = 0.0
    while day < end:
        total += rate_at(rates, day) / 100 / 365
        day += datetime.timedelta(days=1)
    return total, rate_at(rates, to_date(base_date)), rate_at(rates, to_date(end_date))


def pct(x):
    return "" if x is None else round(x * 100, 2)


def portfolio(rows, value, weight):
    """rows의 포트폴리오 수익률. weight: equal = 단순 평균, cap = 기준일 보통주 시가총액 가중 평균."""
    if weight == "equal":
        return statistics.mean(value(r) for r in rows)
    total = sum(r["common_cap"] for r in rows)
    return sum(r["common_cap"] / total * value(r) for r in rows)


# ---------------------------------------------------------------
# 한 기준일 백테스트
# ---------------------------------------------------------------

def run_backtest(base_month, limit=None, weight="equal", max_debt=None, strategy="value"):
    """base_month 첫 거래일 기준 백테스트. 결과 dict. weight: equal(동일 비중) / cap(시가총액 가중).
    max_debt: 부채비율(%)이 이 값을 넘는 회사는 PBR·ROE 선별 전에 후보에서 뺀다 (None이면 안 뺌).
    strategy: value(저PBR·고ROE) / momentum(12-1 모멘텀 상위) / value_mom(value 중 모멘텀 ≤ 0 제외)."""
    started = time.time()
    base_date = trading_days(base_month + "01", base_month + "31")[0]
    target = add_years(base_date, HOLD_YEARS)
    end_date = trading_days(base_date, min(target, ymd(datetime.date.today())))[-1]
    years = roe_years(base_date)
    print(f"\n=== 기준일(매수) {dash(base_date)} → 종료일(매도) {dash(end_date)}"
          f"{'' if end_date == target else f' (목표 {dash(target)} 이전 마지막 거래일)'}"
          f", ROE {years[0]}~{years[-1]} ({len(years)}년) ===")

    # 1) 기준일 KOSPI 종목·시가총액
    tickers = listed_tickers(base_date, "KOSPI")
    caps = market_caps(base_date)
    commons = common_stocks(tickers)
    codes = sorted(commons)[:limit] if limit else sorted(commons)
    print(f"기준일 KOSPI {len(tickers)}개 종목 → 우선주 제외 {len(commons)}개 회사"
          f"{f' 중 앞 {len(codes)}개만' if limit else ''}")

    # 2) 회사별 지표 (기준일 이전 공시만)
    universe = []
    for i, code in enumerate(codes, 1):
        universe.append(evaluate(code, commons[code], caps, base_date, years))
        if i % 100 == 0 or i == len(codes):
            print(f"  재무 [{i}/{len(codes)}] {time.time() - started:.0f}초")

    # 3) 부채비율 필터 (다른 제외 조건을 다 통과한 회사에만): 기준 초과는 빼고, 값이 없으면 남겨 두고 센다
    debt_missing = []
    if max_debt is not None:
        for r in universe:
            if r["결과"] != "대상":
                continue
            if r["debt_ratio"] is None:
                debt_missing.append(r)
            elif r["debt_ratio"] > max_debt:
                r.update({"결과": "제외", "이유": f"부채비율 초과 ({r['부채비율(%)']}% > {max_debt:g}%)"})

    # 4) 선별 (screen.py와 같은 규칙)
    candidates = [r for r in universe if r["결과"] == "대상"]
    if not candidates:
        raise KrxError("대상 회사가 없습니다.")
    low_pbr, pbr_limit = take_lowest(candidates, "PBR", PBR_RATIO)
    picks, roe_limit = take_highest(low_pbr, "3년 평균 ROE(%)", ROE_RATIO)
    picked = {r["종목코드"] for r in picks}
    low = {r["종목코드"] for r in low_pbr}
    for r in candidates:
        r["결과"] = "선별" if r["종목코드"] in picked else "탈락"
        r["이유"] = "" if r["종목코드"] in picked else ("ROE 기준 미달" if r["종목코드"] in low else "PBR 기준 초과")

    # 4-1) 모멘텀 전략: momentum은 후보 전체, value_mom은 value 선별 종목만 12-1 모멘텀을 구한다
    mom_limit, mom_missing, mom_dropped = None, [], []
    if strategy != "value":
        need = candidates if strategy == "momentum" else picks
        for i, r in enumerate(need, 1):
            mom, r["모멘텀 시작일"], r["모멘텀 끝일"] = momentum_12_1(r["종목코드"], base_date)
            r["mom"] = mom
            r["12-1 모멘텀(%)"] = pct(mom)
            if mom is None:
                mom_missing.append(r)
            if i % 100 == 0 or i == len(need):
                print(f"  모멘텀 [{i}/{len(need)}] {time.time() - started:.0f}초")
        if strategy == "momentum":
            ranked = [r for r in candidates if r["mom"] is not None]
            picks, mom_limit = take_highest(ranked, "mom", MOMENTUM_RATIO)
            picked = {r["종목코드"] for r in picks}
            for r in candidates:
                r["결과"] = "선별" if r["종목코드"] in picked else "탈락"
                r["이유"] = "" if r["종목코드"] in picked else (
                    "모멘텀 없음" if r["mom"] is None else "모멘텀 기준 미달")
        else:
            mom_dropped = [r for r in picks if r["mom"] is not None and r["mom"] <= 0]
            for r in mom_dropped:
                r.update({"결과": "탈락", "이유": "모멘텀 ≤ 0"})
            picks = [r for r in picks if r not in mom_dropped]

    # 5) 수익률: 후보 전체를 계산하고, 선별 종목은 그 안에서 꺼낸다
    still_listed = {}
    for market in ("KOSPI", "KOSDAQ", "KONEX"):
        still_listed.update(listed_tickers(end_date, market))
    no_price = []
    for i, r in enumerate(candidates, 1):
        try:
            r.update(stock_return(r["종목코드"], base_date, end_date, still_listed))
        except KrxError:
            r["상태"] = "가격 없음 (평균에서 뺌)"
            no_price.append(r)
        if i % 100 == 0 or i == len(candidates):
            print(f"  주가 [{i}/{len(candidates)}] {time.time() - started:.0f}초")
    priced = [r for r in candidates if "net" in r]
    picks_priced = [r for r in picks if "net" in r]
    if strategy == "momentum":
        picks.sort(key=lambda r: r["mom"], reverse=True)
    else:
        picks.sort(key=lambda r: r["3년 평균 ROE(%)"], reverse=True)
    for rank, r in enumerate(picks, 1):
        r["순위"] = rank
    picks_cap = sum(r["common_cap"] for r in picks_priced)
    for r in picks:
        r["시총 비중(%)"] = round(r["common_cap"] / picks_cap * 100, 2) if "net" in r else ""

    index = kospi_closes(base_date, end_date)
    kospi = price_on_or_before(index, end_date)[1] / price_on_or_before(index, base_date)[1] - 1
    deposit, rate_start, rate_end = deposit_return(base_date, end_date)

    excluded = [r for r in universe if r["결과"] == "제외"]
    return {
        "base_date": base_date, "end_date": end_date, "years": years,
        "universe": universe, "candidates": candidates, "low_pbr": low_pbr, "picks": picks,
        "pbr_limit": pbr_limit, "roe_limit": roe_limit,
        "weight": weight, "max_debt": max_debt, "debt_missing": debt_missing,
        "strategy": strategy, "mom_limit": mom_limit, "mom_missing": mom_missing, "mom_dropped": mom_dropped,
        "strategy_net": portfolio(picks_priced, lambda r: r["net"], weight),
        "strategy_gross": portfolio(picks_priced, lambda r: r["gross"], weight),
        "all_net": portfolio(priced, lambda r: r["net"], weight),
        "strategy_net_last": portfolio(picks_priced, lambda r: r.get("net_last", r["net"]), weight),
        "all_net_last": portfolio(priced, lambda r: r.get("net_last", r["net"]), weight),
        "kospi": kospi, "deposit": deposit, "rate_start": rate_start, "rate_end": rate_end,
        "excluded": {
            "금융업": sum(r["이유"] == "금융업" for r in excluded),
            "TTM 적자": sum(r["이유"] == "TTM 적자" for r in excluded),
            "기준일 이후 정정": sum("≥ 기준일" in r["이유"] for r in excluded),
            "계산 실패": sum(r["이유"].startswith("계산 실패") and "≥ 기준일" not in r["이유"] for r in excluded),
            **({"부채비율 초과": sum(r["이유"].startswith("부채비율 초과") for r in excluded)}
               if max_debt is not None else {}),
        },
        "no_price": no_price,
        "delisted_picks": sum(r.get("상태", "").startswith("상장폐지") for r in picks),
        "delisted_all": sum(r.get("상태", "").startswith("상장폐지") for r in candidates),
    }


# ---------------------------------------------------------------
# 출력
# ---------------------------------------------------------------

def save_csv(path, header, rows):
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=header, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def print_summary(res):
    ex = res["excluded"]
    print(f"\n제외 {sum(ex.values())}개 (" + ", ".join(f"{k} {v}" for k, v in ex.items()) + ")"
          f" → 대상 {len(res['candidates'])}개 → PBR 하위 {PBR_RATIO:.0%} {len(res['low_pbr'])}개"
          f" (PBR ≤ {res['pbr_limit']:.2f}) → ROE 상위 {ROE_RATIO:.0%} {len(res['picks'])}개"
          f" (ROE ≥ {res['roe_limit']:.1f}%)")

    if res["strategy"] == "momentum":
        print(f"전략 momentum: 대상 {len(res['candidates'])}개 중 모멘텀 없음 {len(res['mom_missing'])}개 → "
              f"12-1 모멘텀 상위 {MOMENTUM_RATIO:.0%} {len(res['picks'])}개 (모멘텀 ≥ {res['mom_limit'] * 100:.1f}%)")
    elif res["strategy"] == "value_mom":
        print(f"전략 value_mom: value 선별 중 모멘텀 ≤ 0 제외 {len(res['mom_dropped'])}개, "
              f"모멘텀 없음(제외 안 함) {len(res['mom_missing'])}개 → {len(res['picks'])}개")
    if res["max_debt"] is not None:
        print(f"부채비율 > {res['max_debt']:g}% 제외 {res['excluded']['부채비율 초과']}개, "
              f"부채 데이터 없음(제외 안 함) {len(res['debt_missing'])}개"
              + (": " + ", ".join(r["회사명"] for r in res["debt_missing"]) if res["debt_missing"] else ""))

    print(f"\n요약 ({dash(res['base_date'])} → {dash(res['end_date'])}, {WEIGHTS[res['weight']]} 매수 후 보유)")
    table = [
        (f"{STRATEGIES[res['strategy']]} {len(res['picks'])}개 (비용 후)", res["strategy_net"]),
        (f"{STRATEGIES[res['strategy']]} {len(res['picks'])}개 (비용 전)", res["strategy_gross"]),
        (f"후보 {len(res['candidates'])}개 전체 {WEIGHTS[res['weight']]} (비용 후)", res["all_net"]),
        ("KOSPI 지수", res["kospi"]),
        ("예금 (기준금리, 단리·세전)", res["deposit"]),
    ]
    for name, value in table:
        print(f"  {name:<30} {value * 100:>8.2f}%")
    for name, other in (("KOSPI", res["kospi"]), ("후보 전체", res["all_net"]), ("예금", res["deposit"])):
        print(f"  {'초과수익 vs ' + name:<30} {(res['strategy_net'] - other) * 100:>8.2f}%p")

    nets = [r["net"] for r in res["picks"] if "net" in r]
    best = max((r for r in res["picks"] if "net" in r), key=lambda r: r["net"])
    worst = min((r for r in res["picks"] if "net" in r), key=lambda r: r["net"])
    print(f"\n  선별 {len(res['picks'])}개: 상승 {sum(n > 0 for n in nets)}개, 하락 {sum(n <= 0 for n in nets)}개, "
          f"상장폐지 {res['delisted_picks']}개, KOSPI 이긴 종목 {sum(n > res['kospi'] for n in nets)}개")
    print(f"  중앙값 {statistics.median(nets) * 100:.2f}%, "
          f"최고 {best['회사명']} {best['net'] * 100:.2f}%, 최저 {worst['회사명']} {worst['net'] * 100:.2f}%")
    print(f"  후보 전체: 상장폐지 {res['delisted_all']}개, 가격 없음 {len(res['no_price'])}개")
    print(f"  (참고) 상장폐지를 −100% 대신 마지막 거래가로 치면: 전략 {res['strategy_net_last'] * 100:.2f}%, "
          f"후보 전체 {res['all_net_last'] * 100:.2f}%")
    print(f"  비용: 매수 {BUY_COST:.1%} + 매도 {SELL_COST:.1%}, "
          f"기준금리 {res['rate_start']:.2f}% → {res['rate_end']:.2f}%")


def yearly_row(res):
    return {
        "기준일": dash(res["base_date"]), "종료일": dash(res["end_date"]),
        "기준금리 시작(%)": res["rate_start"], "기준금리 끝(%)": res["rate_end"],
        "기준금리 변화(%p)": round(res["rate_end"] - res["rate_start"], 2),
        "ROE 연도": f"{res['years'][0]}~{res['years'][-1]}",
        "대상 수": len(res["candidates"]), "선별 수": len(res["picks"]),
        "PBR 기준": round(res["pbr_limit"], 3), "ROE 기준(%)": round(res["roe_limit"], 2),
        "전략(비용 후 %)": pct(res["strategy_net"]), "전략(비용 전 %)": pct(res["strategy_gross"]),
        "후보 전체(비용 후 %)": pct(res["all_net"]), "KOSPI(%)": pct(res["kospi"]),
        "예금(%)": pct(res["deposit"]),
        "전략−KOSPI(%p)": pct(res["strategy_net"] - res["kospi"]),
        "전략−후보(%p)": pct(res["strategy_net"] - res["all_net"]),
        "전략(상폐=마지막가 %)": pct(res["strategy_net_last"]),
        "후보 전체(상폐=마지막가 %)": pct(res["all_net_last"]),
        "상장폐지(선별)": res["delisted_picks"], "상장폐지(후보)": res["delisted_all"],
        "가격 없음(후보)": len(res["no_price"]), "기준일 이후 정정 제외": res["excluded"]["기준일 이후 정정"],
        **({"부채비율 기준(%)": res["max_debt"], "부채비율 초과 제외": res["excluded"]["부채비율 초과"],
            "부채 데이터 없음(후보)": len(res["debt_missing"])} if res["max_debt"] is not None else {}),
        **({"모멘텀 기준(%)": pct(res["mom_limit"]), "모멘텀 ≤ 0 제외(value 선별 중)": len(res["mom_dropped"]),
            "모멘텀 없음": len(res["mom_missing"])} if res["strategy"] != "value" else {}),
    }


def compound(values):
    total = 1.0
    for v in values:
        total *= 1 + v
    return total - 1


def print_yearly(results):
    print(f"\n연도별 결과 (매년 12월 첫 거래일에 사서 1년 보유, {WEIGHTS[results[0]['weight']]}, "
          f"전략·후보는 비용 0.3%+0.3% 반영)")
    print(f"{'기준일':<11}{'금리 시작→끝':>14}{'ROE연도':>11}{'선별':>5}{'전략':>9}{'후보전체':>9}"
          f"{'KOSPI':>9}{'예금':>7}{'전략−KOSPI':>11}")
    for res in results:
        rate = f"{res['rate_start']:.2f}→{res['rate_end']:.2f}"
        print(f"{dash(res['base_date']):<11}{rate:>14}{res['years'][0]}~{res['years'][-1] % 100:02d}"
              f"{len(res['picks']):>6}{res['strategy_net'] * 100:>8.1f}%{res['all_net'] * 100:>8.1f}%"
              f"{res['kospi'] * 100:>8.1f}%{res['deposit'] * 100:>6.2f}%"
              f"{(res['strategy_net'] - res['kospi']) * 100:>9.1f}%p")
    if len(results) > 1:
        n = len(results)
        series = {k: [r[k] for r in results] for k in ("strategy_net", "all_net", "kospi", "deposit")}
        cum = {k: compound(v) for k, v in series.items()}
        ann = {k: (1 + c) ** (1 / n) - 1 for k, c in cum.items()}
        print(f"{'누적':<36}{cum['strategy_net'] * 100:>8.1f}%{cum['all_net'] * 100:>8.1f}%"
              f"{cum['kospi'] * 100:>8.1f}%{cum['deposit'] * 100:>6.1f}%")
        print(f"{'연평균(기하)':<34}{ann['strategy_net'] * 100:>8.1f}%{ann['all_net'] * 100:>8.1f}%"
              f"{ann['kospi'] * 100:>8.1f}%{ann['deposit'] * 100:>6.2f}%")
        wins = sum(s > k for s, k in zip(series["strategy_net"], series["kospi"]))
        wins_all = sum(s > a for s, a in zip(series["strategy_net"], series["all_net"]))
        print(f"\n전략이 KOSPI를 이긴 해 {wins}/{n}, 후보 전체를 이긴 해 {wins_all}/{n}")


REQUEST_TIMEOUT = 30  # 초. 응답 없이 멈춘 연결(Wi-Fi 재연결 등)을 끊고 재시도로 넘어가게 한다


def set_request_timeout(seconds):
    """pykrx는 requests를 timeout 없이 불러서, 서버가 답을 안 하면 영원히 기다린다.
    socket.setdefaulttimeout()은 requests가 timeout=None을 직접 넘기므로 듣지 않는다 →
    requests.Session.request에서 timeout이 비어 있으면 채워 넣는다."""
    original = requests.Session.request

    def request(self, method, url, **kwargs):
        if kwargs.get("timeout") is None:
            kwargs["timeout"] = seconds
        return original(self, method, url, **kwargs)

    requests.Session.request = request


def output_name(path, weight, max_debt=None, strategy="value"):
    """기본(동일 비중, 부채 필터 없음) 파일을 덮어쓰지 않게 옵션별로 이름 끝에 _cap, _debt200 등을 붙인다."""
    root, ext = os.path.splitext(path)
    suffix = (("" if strategy == "value" else f"_{strategy}") + ("" if weight == "equal" else f"_{weight}")
              + ("" if max_debt is None else f"_debt{max_debt:g}"))
    return f"{root}{suffix}{ext}"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default=BASE_MONTH, help="기준 달 YYYYMM (그 달 첫 거래일이 기준일)")
    parser.add_argument("--years", help="여러 해 반복: 예) 2016-2025 → 해마다 12월 첫 거래일")
    parser.add_argument("--limit", type=int, help="앞 N개 회사만 (시험용)")
    parser.add_argument("--weight", choices=WEIGHTS, default="equal",
                        help="equal = 동일 비중(기본), cap = 기준일 시가총액 가중 (결과는 *_cap.csv)")
    parser.add_argument("--max-debt", type=float, metavar="N",
                        help="부채비율이 N%%를 넘는 회사는 선별 전에 제외 (예: 200 → 결과는 *_debt200.csv)")
    parser.add_argument("--strategy", choices=STRATEGIES, default="value",
                        help="value = 저PBR·고ROE(기본), momentum = 12-1 모멘텀 상위 10%%, "
                             "value_mom = value 중 모멘텀 ≤ 0 제외 (결과는 *_momentum.csv, *_value_mom.csv)")
    args = parser.parse_args()
    name = lambda path: output_name(path, args.weight, args.max_debt, args.strategy)  # noqa: E731
    picks_csv, universe_csv, yearly_csv = name(PICKS_CSV), name(UNIVERSE_CSV), name(YEARLY_CSV)
    picks_all_csv, universe_all_csv = name(PICKS_ALL_CSV), name(UNIVERSE_ALL_CSV)
    picks_header = PICKS_HEADER if args.weight == "equal" else PICKS_CAP_HEADER
    universe_header, yearly_header = UNIVERSE_HEADER, YEARLY_HEADER
    if args.max_debt is not None:
        picks_header = picks_header + DEBT_COLUMNS
        universe_header = UNIVERSE_HEADER + DEBT_COLUMNS
        yearly_header = YEARLY_HEADER + YEARLY_DEBT_COLUMNS
    if args.strategy != "value":
        picks_header = picks_header + MOMENTUM_COLUMNS
        universe_header = universe_header + MOMENTUM_COLUMNS
        yearly_header = yearly_header + YEARLY_MOMENTUM_COLUMNS
    sys.stdout.reconfigure(line_buffering=True)
    set_request_timeout(REQUEST_TIMEOUT)

    # collect.py와 같은 KRX 로그인 정보: 환경 변수 KRX_ID, KRX_PW (.env에 있으면 그것도 읽음)
    if not (os.getenv("KRX_ID") and os.getenv("KRX_PW")):
        sys.exit("KRX_ID / KRX_PW가 없습니다. collect.py 때처럼 터미널에서\n"
                 '  export KRX_ID="내아이디"\n  export KRX_PW="내비밀번호"\n'
                 "를 입력한 뒤 같은 터미널에서 실행하거나, .env에 두 줄을 넣어 주세요.")

    if not args.years:
        res = run_backtest(args.base, args.limit, args.weight, args.max_debt, args.strategy)
        print_summary(res)
        save_csv(picks_csv, picks_header, res["picks"])
        save_csv(universe_csv, universe_header, res["universe"])
        print(f"\n저장: {picks_csv} ({len(res['picks'])}개 종목), "
              f"{universe_csv} ({len(res['universe'])}개 회사, 제외 이유·후보 수익률 포함)")
        return

    first, last = (int(y) for y in args.years.split("-"))
    results = []
    try:
        for year in range(first, last + 1):
            res = run_backtest(f"{year}12", args.limit, args.weight, args.max_debt, args.strategy)
            print_summary(res)
            results.append(res)
    finally:  # DART 한도 등으로 중간에 멈춰도 끝난 해까지는 저장 (다시 실행하면 캐시로 이어감)
        if results:
            save_csv(yearly_csv, yearly_header, [yearly_row(r) for r in results])
            save_csv(picks_all_csv, picks_header, [p for r in results for p in r["picks"]])
            save_csv(universe_all_csv, universe_header, [u for r in results for u in r["universe"]])
            print_yearly(results)
            print(f"\n저장: {yearly_csv}, {picks_all_csv}, {universe_all_csv} ({len(results)}개 연도)")


if __name__ == "__main__":
    try:
        main()
    except (KrxError, DartLimitError) as e:
        sys.exit(f"중단: {e}")
