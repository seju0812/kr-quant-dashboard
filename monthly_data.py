"""딥 모멘텀 모델용 월별 데이터 준비 (모델은 아직 없음).

  .venv/bin/python monthly_data.py --plan   # 월말 종목 목록만 받고, 종가를 몇 개 더 받아야 하는지 센다
  .venv/bin/python monthly_data.py          # 전부 받아서 monthly_prices.csv, monthly_features.csv 저장
  KRX_ID= KRX_PW= .venv/bin/python monthly_data.py --volumes  # 이미 만든 CSV의 종목 일별 거래량만 캐시에 받기 (로그인 없이)
  .venv/bin/python monthly_data.py --market kosdaq  # 코스닥: monthly_*_kosdaq.csv, 캐시 naverv_kosdaq_*·marketcap_KOSDAQ_*

기간: START_MONTH ~ END_MONTH 매월 마지막 거래일(월말).
종목: 그 월말에 KOSPI에 상장돼 있던 종목 전부 (우선주 포함, 나중에 상장폐지된 종목도 그때는 포함 → 생존편향 방지).
  - 종목 목록·시가총액: KRX 그날 전종목 시가총액 (backtest.market_caps, 로그인 필요)
  - 수정종가: 네이버 기간 지정 시세(siseJson) 일별 종가에서 월말 종가를 뽑는다. 종목당 요청 1번.
    pykrx의 네이버 조회는 최근 3,000 거래일(2014-10 이후)까지만 주고,
    KRX 개별종목 시세는 수정주가를 요청해도 원래 종가를 준다(2026-12 확인: 삼성전자 2018 액면분할 미반영).
    siseJson은 2008-12부터 수정주가를 주고 상장폐지 종목도 마지막 거래일까지 준다 (삼성전자·사조해표로 확인).
    그 달에 거래가 없으면(거래정지) 그 전 마지막 종가를 쓴다
  - 월말 달력: CALENDAR_TICKER(삼성전자)의 거래일
  - 12개월 과거 수익률을 위해 종가는 HISTORY_START부터 받는다

monthly_prices.csv : 월말, 종목코드, 수정종가, 시가총액(원, 그날 KRX 값)
monthly_missing.csv : 상장돼 있었는데 종가를 못 받은 종목 (조용히 빼지 않음)
monthly_extremes.csv : 월 수익률이 EXTREME_LOW 이하이거나 EXTREME_HIGH 이상인 경우 (점검용, 지우지 않음)
monthly_features.csv : 종목·월말마다
  - ret_1 ~ ret_12 : 과거 월별 수익률. ret_1 = 이번 달(전월말 → 이번 월말), ret_12 = 11개월 전 달
  - mom_12_1       : 12개월 전 월말 → 1개월 전 월말 수익률 (backtest.py --strategy momentum과 같은 정의, 월말 기준)
  - next_ret       : 다음 달 수익률 (이번 월말 → 다음 월말)                ← 라벨(정답) 전용
  - next_decile    : 같은 달 종목들 사이에서 next_ret 10분위 (1 = 최하위, 10 = 최상위) ← 라벨 전용
  - next_delisted  : 다음 월말에 KOSPI 목록에 없음(상장폐지·이전). next_ret은 다음 달 마지막 거래가 기준 ← 라벨 전용
  특징(ret_*, mom_12_1)은 그 월말 이하 날짜의 가격만으로 계산한다 (assert로 확인).
  next_* 열은 모델 입력에 넣으면 안 된다 (LABEL_COLUMNS).
  마지막 달(END_MONTH)은 다음 달이 아직 끝나지 않아 라벨이 비어 있다.

중간에 끊겨도: KRX 목록과 네이버 종가는 krx_cache/에 종목·날짜별로 저장돼서, 다시 실행하면 받은 것은 건너뛴다.
응답 없는 연결은 30초 뒤 끊는다 (socket 기본값 + requests 둘 다).

연구용 결과 파일(이 폴더의 monthly_*.csv)은 덮어쓰지 않는다: 이미 있으면 멈춘다.

실시간 (LIVE_PLAN.md): 끝 달과 출력 폴더를 주면 live_data/YYYY-MM/에만 쓴다.
  .venv/bin/python monthly_data.py --end-month 2026-12 --last-day 20261230 --out live_data/2026-12
  .venv/bin/python monthly_data.py --end-month 2026-12 --last-day 20261230 --out live_data/2026-12 --market kosdaq
  - 결과 CSV(이름은 연구용과 같음)와 info.json은 live_data/YYYY-MM/, 새 캐시는 live_data/YYYY-MM/cache/.
    krx_cache/와 이전 달 live_data/*/cache/는 읽기만 한다.
  - --last-day: 그달 마지막 거래일. 네이버 달력(삼성전자)의 그달 마지막 거래일과 같아야 하고,
    그다음 날 08:00(KST) 전에는 실행하지 않는다 (KRX Open API가 전 거래일 자료를 08:00부터 줌. 넥스트레이드 20:00도 지남).
  - 종목 목록·시가총액·상장주식수·종목 이름은 KRX Open API(krx_openapi.py, .env의 KRX_OPENAPI_KEY)로 받는다 (2026-12-28 변경).
    캐시 이름·형식은 예전과 같다 (marketcap_{시장}_{날짜}: {코드: [종가, 시가총액, 상장주식수]}, tickers_{시장}_{날짜}: {코드: 이름}).
    Open API 원래 응답도 cache/openapi_*에 남긴다. pykrx는 import하지 않고, 쓰려 하면 멈춘다 (backtest.BLOCK_PYKRX).
    Open API가 실패하면 다시 시도하지 않고 멈춘다 (pykrx로 돌아가지 않음).
  - 네이버 일별은 이전 캐시에 새 달만 이어 붙인다. 이전 캐시 끝 달의 전달 1일부터 같이 받아 겹치는 날짜를 비교하고
    (날짜·수정종가·거래량), 하나라도 다르면(분할·병합 등으로 수정주가가 바뀜) 그 종목은 처음부터 다시 받는다.
    겹치는 기간에 행이 없고(거래 끝남) 이번 달 목록에도 없는 종목은 받지 않고 그대로 쓴다. 결과는 naver_update.csv.
  - --offline: 받지 않고 캐시만 쓴다 (캐시에 없으면 오류). 리허설용.
  - 새로 받은 캐시 파일(받은 원본)마다 받은 시각을 live_data/YYYY-MM/cache/received.csv에 한 줄씩 남긴다
    (LIVE_PLAN.md 8절). 채점(live_score.py)은 이 캐시만 읽고 다시 받지 않는다. live_data/는 git에 올리지 않는다.
"""
import argparse
import calendar
import csv
import datetime
import glob
import json
import os
import re
import socket
import sys
import time

import pandas as pd

KST = datetime.timezone(datetime.timedelta(hours=9))
LIVE_READY = datetime.time(8, 0)   # 실시간: 마지막 거래일 다음 날 이 시각(KST) 뒤에만 실행 (KRX Open API 공개 시각)


def early_checks(argv):
    """backtest를 import하면 pykrx가 그 자리에서 KRX에 로그인한다(.env에 아이디가 있으면). 그 전에 할 확인."""
    if "--offline" in argv or "--last-day" in argv:
        # 오프라인·실시간: pykrx가 로그인하지 않게 아이디를 비운다 (load_dotenv는 이미 있는 값을 덮지 않음).
        # 실시간은 KRX Open API만 쓰고 pykrx는 import하지 않는다 (configure_live에서 BLOCK_PYKRX).
        os.environ["KRX_ID"] = os.environ["KRX_PW"] = ""
    if "--last-day" in argv and "--offline" not in argv:
        day = argv[argv.index("--last-day") + 1]
        ready = datetime.datetime.combine(datetime.date(int(day[:4]), int(day[4:6]), int(day[6:])) + datetime.timedelta(days=1),
                                          LIVE_READY, tzinfo=KST)
        if datetime.datetime.now(KST) < ready:
            sys.exit(f"{ready:%Y-%m-%d %H:%M} KST 뒤에 실행하세요 (KRX Open API가 전 거래일 자료를 08:00부터 줌). 아무것도 받지 않았습니다.")


if __name__ == "__main__":
    early_checks(sys.argv)

import backtest as bt  # noqa: E402  krx_cache 도우미를 같이 쓴다 (pykrx는 처음 쓸 때 import, 실시간은 막음)
import krx_openapi as ko  # noqa: E402
import ast
import gzip

import requests

START_MONTH = "201001"
END_MONTH = "202611"
LOOKBACK = 12
HISTORY_START = "20081201"   # 2010-01의 ret_12·mom_12_1에 2009-01 월말 종가가 필요해서 여유 있게
PRICES_CSV = "monthly_prices.csv"
FEATURES_CSV = "monthly_features.csv"
FEATURE_COLUMNS = [f"ret_{k}" for k in range(1, LOOKBACK + 1)] + ["mom_12_1"]
LABEL_COLUMNS = ["next_ret", "next_decile", "next_delisted"]
END_DAY = "20261130"         # END_MONTH 마지막 날 (거래일이 아니어도 됨)
CALENDAR_TICKER = "005930"
NAVER_URL = "https://api.finance.naver.com/siseJson.naver"
NAVER_PAUSE = 0.3            # 종목 사이 쉬는 시간(초): 네이버를 몰아치지 않게
MAX_TRIES = 3
SECONDS_PER_TICKER = (1.0, 3.0)  # 예상 시간: 종목당 요청 1번, 빠를 때 ~ 느릴 때
EXTREME_LOW, EXTREME_HIGH = -0.70, 2.00
MISSING_CSV = "monthly_missing.csv"
MARKET = "KOSPI"
CACHE_PREFIX = "naverv_"        # 네이버 일별 캐시 이름 앞부분 (코스닥: naverv_kosdaq_)
CALENDAR_PREFIX = "naverv_"     # 월말 달력(삼성전자)은 늘 KOSPI 캐시
EXTREMES_CSV = "monthly_extremes.csv"
RESEARCH_CACHE = "krx_cache"
LIVE_ROOT = "live_data"
LIVE = False                    # --end-month/--out으로 실행 중
OUT_DIR = "."
ACTIVE = None                   # 실시간: 이번 달 목록에 있는 종목 (없으면 모두 받음)
UPDATE_LOG = []                 # 실시간: 종목별 네이버 캐시 갱신 방식
UPDATE_CSV = "naver_update.csv"
CACHE_NAME = re.compile(r"^(naverv_(?:kosdaq_)?)([0-9A-Z]+)_(\d{8})_(\d{8})\.json\.gz$")


def configure(market):
    """--market kosdaq이면 결과 파일·네이버 캐시 이름에 kosdaq을 붙인다 (KOSPI 파일·캐시는 그대로)."""
    global MARKET, CACHE_PREFIX, PRICES_CSV, FEATURES_CSV, MISSING_CSV, EXTREMES_CSV
    MARKET = market.upper()
    if MARKET == "KOSDAQ":
        CACHE_PREFIX = "naverv_kosdaq_"
        PRICES_CSV, FEATURES_CSV = "monthly_prices_kosdaq.csv", "monthly_features_kosdaq.csv"
        MISSING_CSV, EXTREMES_CSV = "monthly_missing_kosdaq.csv", "monthly_extremes_kosdaq.csv"


def configure_live(end_month, out, offline):
    """끝 달·출력 폴더 지정 (실시간). 결과·새 캐시는 out에만, krx_cache와 이전 달 캐시는 읽기만."""
    global END_MONTH, END_DAY, PRICES_CSV, FEATURES_CSV, MISSING_CSV, EXTREMES_CSV, LIVE, OUT_DIR
    y, m = int(end_month[:4]), int(end_month[5:7])
    want = os.path.join(LIVE_ROOT, f"{y}-{m:02d}")
    if os.path.normpath(out) != want:
        raise SystemExit(f"--out은 {want} 이어야 합니다 (실시간 데이터는 live_data/YYYY-MM/에만).")
    END_MONTH, END_DAY = f"{y}{m:02d}", f"{y}{m:02d}{calendar.monthrange(y, m)[1]:02d}"
    PRICES_CSV, FEATURES_CSV, MISSING_CSV, EXTREMES_CSV = (os.path.join(out, n) for n in
                                                           (PRICES_CSV, FEATURES_CSV, MISSING_CSV, EXTREMES_CSV))
    LIVE, OUT_DIR = True, out
    os.makedirs(out, exist_ok=True)
    bt.KRX_CACHE = os.path.join(out, "cache")
    others = sorted(d for d in glob.glob(os.path.join(LIVE_ROOT, "*", "cache")) if os.path.normpath(d) != os.path.normpath(bt.KRX_CACHE))
    bt.CACHE_READ_DIRS = [RESEARCH_CACHE] + others[::-1]
    bt.OFFLINE = offline
    bt.BLOCK_PYKRX = True    # 실시간: pykrx 금지 (Open API 실패 때 조용히 돌아가지 않게)
    bt.cached = received_logger(bt.cached, bt.KRX_CACHE)


def krx_caps(day):
    """그날 {코드: [종가, 시가총액, 상장주식수]}. 실시간은 KRX Open API (캐시 이름·형식은 예전과 같음), 연구용은 예전 그대로."""
    if not LIVE:
        return bt.market_caps(day, MARKET)

    def fetch():
        ko.require_ready(day)
        return ko.market_caps(day, MARKET, bt.KRX_CACHE, bt.CACHE_READ_DIRS)
    data = bt.cached(f"marketcap_{MARKET}_{day}", fetch)
    if not data:
        raise ko.KrxOpenApiError(f"{day} {MARKET} 시가총액 없음")
    return data


def krx_names(day):
    """그날 {코드: 이름} (실시간, KRX Open API 종목기본정보의 약명). 캐시 이름은 예전 tickers_{시장}_{날짜}."""
    def fetch():
        ko.require_ready(day)
        return ko.listed_tickers(day, MARKET, bt.KRX_CACHE, bt.CACHE_READ_DIRS)
    data = bt.cached(f"tickers_{MARKET}_{day}", fetch)
    if not data:
        raise ko.KrxOpenApiError(f"{day} {MARKET} 종목 목록 없음")
    return data


RECEIVED_CSV = "received.csv"


def received_logger(cached, cache_dir):
    """bt.cached를 감싸서, 새로 받아 cache_dir에 저장한 파일의 이름과 받은 시각(KST)을 received.csv에 추가한다."""
    def wrapped(name, fetch):
        path = os.path.join(cache_dir, name + ".json.gz")
        existed = os.path.exists(path)
        data = cached(name, fetch)
        if not existed and os.path.exists(path):
            log = os.path.join(cache_dir, RECEIVED_CSV)
            new = not os.path.exists(log)
            with open(log, "a", newline="", encoding="utf-8-sig") as f:
                w = csv.writer(f)
                if new:
                    w.writerow(["파일", "받은 시각(KST)"])
                w.writerow([name + ".json.gz", datetime.datetime.now(KST).isoformat(timespec="seconds")])
        return data
    return wrapped


_INDEX = None


def previous_cache(prefix, ticker, start, end):
    """이 종목의 끝 날짜가 end보다 이른 캐시 중 가장 늦은 것 (끝 날짜, 경로). 없으면 None."""
    global _INDEX
    if _INDEX is None:
        _INDEX = {}
        for d in [bt.KRX_CACHE] + bt.CACHE_READ_DIRS:
            for n in (os.listdir(d) if os.path.isdir(d) else []):
                k = CACHE_NAME.match(n)
                if k:
                    _INDEX.setdefault(k.group(1, 2, 3), []).append((k.group(4), os.path.join(d, n)))
    old = [x for x in _INDEX.get((prefix, ticker, start), []) if x[0] < end]
    return max(old) if old else None


def overlap_start(old_end):
    p = datetime.date(int(old_end[:4]), int(old_end[4:6]), 1) - datetime.timedelta(days=1)
    return f"{p.year}{p.month:02d}01"   # 이전 캐시 끝 달의 전달 1일


def same_rows(a, b):
    return len(a) == len(b) and all(x[0] == y[0] and abs(x[1] - y[1]) <= 1e-9 * max(1.0, abs(y[1])) and x[2] == y[2]
                                    for x, y in zip(a, b))


def extend_rows(old, old_end, new_end, fetch, active):
    """이전 캐시 old(끝 old_end)에 new_end까지 이어 붙인다. (행, 방식, 메모). fetch(start, end) → 네이버 행."""
    ov = overlap_start(old_end)
    tail = [r for r in old if r[0] >= ov]
    if not tail and not active:
        return old, "그대로 (겹치는 기간 거래 없음, 이번 달 목록에 없음)", ""
    got = fetch(ov, new_end)
    seen = [r for r in got if r[0] <= old_end]
    if same_rows(seen, tail):
        return old + [r for r in got if r[0] > old_end], "이어 받기", ""
    diff = next((f"{x[0]} 이전 {x[1:]} → 새 {y[1:]}" for x, y in zip(tail, seen) if not same_rows([x], [y])),
                f"겹치는 행 수 이전 {len(tail)} → 새 {len(seen)}")
    return fetch(HISTORY_START, new_end), "전체 다시 (겹치는 기간 값이 바뀜)", diff


def naver_fetch(ticker, start, end):
    params = dict(symbol=ticker, requestType=1, startTime=start, endTime=end, timeframe="day")
    for attempt in range(MAX_TRIES):
        try:
            r = requests.get(NAVER_URL, params=params, headers={"User-Agent": "Mozilla/5.0"}, timeout=bt.REQUEST_TIMEOUT)
            r.raise_for_status()
            rows = ast.literal_eval(r.text.strip())
            assert rows and rows[0][4] == "종가" and rows[0][5] == "거래량", f"응답 모양이 다름: {r.text[:80]!r}"
            time.sleep(NAVER_PAUSE)
            return sorted([str(x[0]), float(x[4]), int(x[5] or 0)] for x in rows[1:] if x[4] and float(x[4]) > 0)
        except Exception:  # 응답 없음(30초)·끊김·이상한 응답 → 쉬었다가 다시
            if attempt == MAX_TRIES - 1:
                raise
            time.sleep(2 + attempt * 3)


def daily_rows(ticker, start=None, end=None, prefix=None):
    """네이버 일별 [[YYYYMMDD, 수정종가, 거래량], ...]. krx_cache/naverv_*.json.gz에 저장 (빈 결과는 저장 안 함 → 다음에 재시도).

    응답은 [['날짜', '시가', '고가', '저가', '종가', '거래량', ...], ["20081201", ...], ...] 모양의 파이썬 리터럴 글자.
    거래정지일도 '시가·고가·저가 0, 거래량 0, 종가 = 직전 종가'인 행으로 들어 있다 → 거래량 0이면 그날 정지(거래 없음).
    (처음 버전은 naver_*.json.gz에 날짜·종가만 저장했다. clean_data.py가 두 캐시의 종가가 같은지 확인한다)
    """
    start, end, prefix = start or HISTORY_START, end or END_DAY, prefix or CACHE_PREFIX

    def fetch():
        prev = previous_cache(prefix, ticker, start, end) if LIVE else None
        if prev is None:
            if LIVE:
                UPDATE_LOG.append({"캐시": prefix, "종목코드": ticker, "방식": "전체 (이전 캐시 없음)", "이전 끝": "", "메모": ""})
            return naver_fetch(ticker, start, end)
        with gzip.open(prev[1], "rt", encoding="utf-8") as f:
            old = json.load(f)
        active = ACTIVE is None or ticker in ACTIVE
        rows, how, note = extend_rows(old, prev[0], end, lambda a, b: naver_fetch(ticker, a, b), active)
        UPDATE_LOG.append({"캐시": prefix, "종목코드": ticker, "방식": how, "이전 끝": prev[0], "메모": note})
        return rows
    return bt.cached(f"{prefix}{ticker}_{start}_{end}", fetch)


def adjusted_closes(ticker, start=None, end=None):
    """네이버 수정종가 [[YYYYMMDD, 종가], ...] (daily_rows에서 거래량을 뺀 것)."""
    return [[d, c] for d, c, _ in daily_rows(ticker, start, end)]


def month_of(day):
    return day[:6]


def month_ends():
    """HISTORY_START ~ END_DAY 각 달의 마지막 거래일 {YYYYMM: YYYYMMDD} (삼성전자 거래일 기준)."""
    ends = {}
    for day, _, _ in daily_rows(CALENDAR_TICKER, prefix=CALENDAR_PREFIX):  # 달력은 시장과 상관없이 KOSPI 캐시
        ends[month_of(day)] = day  # 날짜순이라 마지막 값이 그 달 마지막 거래일
    return ends


def have_series(ticker):
    name = f"{CACHE_PREFIX}{ticker}_{HISTORY_START}_{END_DAY}.json.gz"
    return any(os.path.exists(os.path.join(d, name)) for d in [bt.KRX_CACHE] + bt.CACHE_READ_DIRS)


def monthly_last(series):
    """일별 [(날짜, 종가)] → {YYYYMM: (그 달 마지막 거래일, 종가)}."""
    out = {}
    for day, price in series:
        out[month_of(day)] = (day, price)
    return out


def price_at(last, months, i):
    """i번째 월말의 종가와 그 날짜. 그 달 거래가 없으면 그 전 마지막 거래 (상장 전이면 None)."""
    for j in range(i, -1, -1):
        if months[j] in last:
            return last[months[j]]
    return None


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--plan", action="store_true", help="월말 종목 목록만 받고 남은 다운로드 수와 예상 시간만 출력")
    parser.add_argument("--volumes", action="store_true",
                        help=f"{PRICES_CSV}의 종목 전부 네이버 일별 종가·거래량을 받아 캐시만 채우고 끝 (KRX 필요 없음, CSV 안 건드림)")
    parser.add_argument("--test", metavar="종목코드", help="그 종목 하나만 받아 월말 종가 몇 개를 보여 주고 끝")
    parser.add_argument("--market", choices=["kospi", "kosdaq"], default="kospi",
                        help="kosdaq: 파일 monthly_*_kosdaq.csv, 캐시 naverv_kosdaq_*, 종목·시총 marketcap_KOSDAQ_* (KOSPI 것은 안 건드림)")
    parser.add_argument("--end-month", metavar="YYYY-MM", help="실시간: 끝 달 (--out, --last-day와 같이)")
    parser.add_argument("--last-day", metavar="YYYYMMDD", help="실시간: 그달 마지막 거래일")
    parser.add_argument("--out", metavar="DIR", help="실시간: 출력 폴더 live_data/YYYY-MM")
    parser.add_argument("--offline", action="store_true", help="받지 않고 캐시만 사용 (없으면 오류)")
    args = parser.parse_args()
    configure(args.market)
    if bool(args.end_month) != bool(args.out) or (args.end_month and not args.last_day):
        raise SystemExit("--end-month, --last-day, --out은 같이 주세요.")
    if args.end_month:
        configure_live(args.end_month, args.out, args.offline)
    if args.offline:
        bt.OFFLINE = True
    if not (LIVE or args.volumes or args.test or args.plan):
        exists = [p for p in (PRICES_CSV, FEATURES_CSV, MISSING_CSV, EXTREMES_CSV) if os.path.exists(p)]
        if exists:
            raise SystemExit(f"연구용 파일 {exists}가 이미 있습니다. 덮어쓰지 않습니다 (실시간은 --end-month/--out).")
    sys.stdout.reconfigure(line_buffering=True)
    socket.setdefaulttimeout(bt.REQUEST_TIMEOUT)
    bt.set_request_timeout(bt.REQUEST_TIMEOUT)  # requests는 timeout=None을 직접 넘겨서 socket 기본값을 무시한다
    started = time.time()

    if args.volumes:
        tickers = sorted(set(pd.read_csv(PRICES_CSV, dtype={"종목코드": str}, encoding="utf-8-sig")["종목코드"]))
        failed = []
        for i, t in enumerate(tickers, 1):
            try:
                if not daily_rows(t):
                    failed.append(t)
            except Exception as e:
                print(f"  {t} 실패: {type(e).__name__} {str(e)[:80]}")
                failed.append(t)
            if i % 100 == 0 or i == len(tickers):
                print(f"  거래량 [{i}/{len(tickers)}] {time.time() - started:.0f}초, 못 받음 {len(failed)}개")
        print("못 받은 종목:", ", ".join(failed) or "없음")
        return

    if args.test:
        t0 = time.time()
        series = adjusted_closes(args.test)
        last = monthly_last(series)
        print(f"{args.test}: 일별 {len(series)}개, {series[0] if series else '-'} ~ {series[-1] if series else '-'}, "
              f"월 {len(last)}개, {time.time() - t0:.1f}초")
        for m in sorted(last)[:3] + ["..."] + sorted(last)[-3:]:
            print("  ", m, last.get(m, ""))
        return

    ends = month_ends()
    months = sorted(ends)                       # HISTORY_START 달부터 (과거 수익률 계산용)
    out_months = [m for m in months if START_MONTH <= m <= END_MONTH]
    print(f"월말 {len(out_months)}개 ({out_months[0]} ~ {out_months[-1]}), 종가는 {HISTORY_START} ~ {END_DAY}")
    assert out_months[0] == START_MONTH and out_months[-1] == END_MONTH, "거래일 달력이 기간을 다 덮지 못함"
    if LIVE and ends[END_MONTH] != args.last_day:
        raise SystemExit(f"네이버 달력의 {END_MONTH} 마지막 거래일은 {ends[END_MONTH]}, --last-day는 {args.last_day}")

    # 1) 월말마다 KOSPI 상장 종목과 시가총액 (KRX, 달마다 1번 호출, 캐시)
    listed = {}
    for i, m in enumerate(out_months, 1):
        listed[m] = krx_caps(ends[m])     # {종목코드: [종가, 시가총액, 상장주식수]}
        if i % 24 == 0 or i == len(out_months):
            print(f"  종목 목록 [{i}/{len(out_months)}] {time.time() - started:.0f}초")
    if LIVE:   # 새 상장 종목 이름 (clean_data.py 종류 판단용). KRX 단계를 네이버보다 먼저 끝낸다
        global ACTIVE
        ACTIVE = set(listed[END_MONTH])
        if not bt.OFFLINE:
            names = krx_names(ends[END_MONTH])
            if set(names) != ACTIVE:
                raise SystemExit(f"KRX Open API 종목기본정보({len(names)})와 일별매매정보({len(ACTIVE)})의 종목이 다릅니다. 멈춤")
    tickers = sorted({t for caps in listed.values() for t in caps})
    todo = [t for t in tickers if not have_series(t)]
    fast, slow = (len(todo) * s / 3600 for s in SECONDS_PER_TICKER)
    print(f"종목 {len(tickers)}개 중 종가를 새로 받을 종목 {len(todo)}개 → 예상 {fast:.1f}~{slow:.1f}시간")
    if args.plan:
        return

    # 2) 종목별 수정종가 → 월말 종가만 남긴다 (일별 전체를 메모리에 다 들고 있지 않게)
    last_by_ticker, missing = {}, []
    for i, t in enumerate(tickers, 1):
        try:
            series = adjusted_closes(t)
        except Exception as e:  # 세 번 다 실패한 종목은 건너뛰고 다음 실행 때 다시 (캐시 안 됨)
            print(f"  {t} 실패: {type(e).__name__} {str(e)[:80]}")
            series = []
        if series:
            last_by_ticker[t] = monthly_last(series)
        else:
            missing.append(t)
        if i % 100 == 0 or i == len(tickers):
            print(f"  종가 [{i}/{len(tickers)}] {time.time() - started:.0f}초, 못 받음 {len(missing)}개")

    # 3) monthly_prices.csv
    price_rows, feature_rows = [], []
    for i, m in enumerate(months):
        if m not in listed:
            continue
        for t, (_, cap, _) in sorted(listed[m].items()):
            last = last_by_ticker.get(t)
            now = price_at(last, months, i) if last else None
            if not now:
                continue
            price_rows.append({"월말": bt.dash(ends[m]), "종목코드": t, "수정종가": now[1], "시가총액": int(cap)})

            # 4) 특징: 이번 월말 이하 가격만
            past = [price_at(last, months, i - k) if i - k >= 0 else None for k in range(LOOKBACK + 1)]
            assert all(p is None or p[0] <= ends[m] for p in past), f"{t} {m}: 특징에 미래 가격"
            row = {"월말": bt.dash(ends[m]), "종목코드": t}
            for k in range(1, LOOKBACK + 1):
                a, b = past[k - 1], past[k]
                row[f"ret_{k}"] = round(a[1] / b[1] - 1, 6) if a and b else ""
            row["mom_12_1"] = round(past[1][1] / past[12][1] - 1, 6) if past[1] and past[12] else ""

            # 5) 라벨: 다음 달 (모델 입력 금지)
            row["next_ret"], row["next_delisted"] = "", ""
            nxt_month = months[i + 1] if i + 1 < len(months) else None
            if nxt_month and nxt_month in listed:
                still = t in listed[nxt_month]
                nxt = last.get(nxt_month) or (now if still else None)  # 다음 달 거래 없음: 상장 중이면 정지(0%)
                if nxt:
                    row["next_ret"] = round(nxt[1] / now[1] - 1, 6)
                    row["next_delisted"] = 0 if still else 1
            feature_rows.append(row)

    # 다음 달 수익률 10분위 (같은 달 안에서, 1 = 최하위)
    df = pd.DataFrame(feature_rows)
    labeled = df["next_ret"] != ""
    ranks = df[labeled].groupby("월말")["next_ret"].rank(method="first")
    sizes = df[labeled].groupby("월말")["next_ret"].transform("size")
    df["next_decile"] = ""
    df.loc[labeled, "next_decile"] = ((ranks - 1) * 10 // sizes + 1).astype(int)
    df = df[["월말", "종목코드"] + FEATURE_COLUMNS + LABEL_COLUMNS]

    with open(PRICES_CSV, "w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=["월말", "종목코드", "수정종가", "시가총액"])
        writer.writeheader()
        writer.writerows(price_rows)
    df.to_csv(FEATURES_CSV, index=False, encoding="utf-8-sig")

    # 못 받은 종목: 언제 상장돼 있었고, 마지막 달에도 목록에 있었는지(없으면 그 사이 상장폐지·이전)
    miss_rows = []
    for t in missing:
        on = [m for m in out_months if t in listed[m]]
        miss_rows.append({"종목코드": t, "목록 첫 달": on[0], "목록 마지막 달": on[-1], "목록 달 수": len(on),
                          "상장폐지": "예" if t not in listed[out_months[-1]] else "아니오"})
    pd.DataFrame(miss_rows, columns=["종목코드", "목록 첫 달", "목록 마지막 달", "목록 달 수", "상장폐지"]
                 ).to_csv(MISSING_CSV, index=False, encoding="utf-8-sig")

    # 극단 월 수익률 (ret_1 = 이번 달 수익률). 지우지 않고 목록만
    r1 = pd.to_numeric(df["ret_1"], errors="coerce")
    ext = df.loc[(r1 <= EXTREME_LOW) | (r1 >= EXTREME_HIGH), ["월말", "종목코드", "ret_1"]].copy()
    price = {(r["월말"], r["종목코드"]): r["수정종가"] for r in price_rows}
    by_dash = {bt.dash(ends[m]): m for m in months}
    ext["전월말"] = [bt.dash(ends[months[months.index(by_dash[d]) - 1]]) for d in ext["월말"]]
    ext["전월 종가"] = [price.get((p, t), "") for p, t in zip(ext["전월말"], ext["종목코드"])]
    ext["이번 달 종가"] = [price.get((d, t), "") for d, t in zip(ext["월말"], ext["종목코드"])]
    ext["수익률(%)"] = (r1[ext.index] * 100).round(1)
    ext = ext.drop(columns="ret_1")
    ext.to_csv(EXTREMES_CSV, index=False, encoding="utf-8-sig")

    print(f"\n종목 {len(tickers)}개, 종가 못 받음 {len(missing)}개"
          + (f" (예: {', '.join(missing[:10])})" if missing else ""))
    print(f"극단 월 수익률 ({EXTREME_LOW:+.0%} 이하 또는 {EXTREME_HIGH:+.0%} 이상) {len(ext)}건 → {EXTREMES_CSV}, "
          f"못 받은 종목 목록 → {MISSING_CSV}")
    print(f"저장: {PRICES_CSV} ({len(price_rows)}행), {FEATURES_CSV} ({len(df)}행, 라벨 있음 {int(labeled.sum())}행), "
          f"{time.time() - started:.0f}초")
    if LIVE:
        if UPDATE_LOG:
            up = pd.DataFrame(UPDATE_LOG)
            path = os.path.join(OUT_DIR, UPDATE_CSV)
            up.to_csv(path, mode="a", header=not os.path.exists(path), index=False, encoding="utf-8-sig")
            print(f"네이버 캐시 갱신 ({MARKET}): {up['방식'].value_counts().to_dict()} → {path}")
        info_path = os.path.join(OUT_DIR, "info.json")
        info = json.load(open(info_path, encoding="utf-8")) if os.path.exists(info_path) else {}
        info.update({"end_month": END_MONTH, "end_day": END_DAY, "last_trading_day": ends[END_MONTH],
                     f"monthly_data_{MARKET}": datetime.datetime.now(KST).isoformat(timespec="seconds"),
                     f"offline_{MARKET}": bool(bt.OFFLINE)})
        json.dump(info, open(info_path, "w", encoding="utf-8"), ensure_ascii=False, indent=1)


if __name__ == "__main__":
    try:
        main()
    except (bt.KrxError, bt.DartLimitError) as e:
        sys.exit(f"중단: {e}")
