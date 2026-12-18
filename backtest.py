"""저PBR·고ROE 선별(screen.py 규칙)을 과거 기준일로 되돌려 1년 수익률을 확인한다.

  .venv/bin/python backtest.py              # 전체
  .venv/bin/python backtest.py --limit 20   # 앞 20개 회사로만 시험 (선별·수익률은 참고용)

기준일 = BASE_MONTH의 첫 거래일. 그날 장 마감 때 알 수 있던 정보만 쓴다.
  - 종목 목록·시가총액: 기준일의 KOSPI 상장 종목과 종가 기준 시가총액 (KRX)
  - 재무제표: DART 접수번호(rcept_no) 앞 8자리 = 접수일. 기준일 이전 접수 보고서만 쓴다.
              나중에 정정공시가 나와 DART에 정정본만 남은 보고서는 원본을 볼 수 없어서
              더 오래된 보고서로 내려가거나(자기자본·TTM), 그 회사를 제외한다(ROE).
  - ROE: ROE_LAST_YEAR까지 ROE_YEARS개 사업보고서, 기초·기말 평균 지배주주지분 (ttm.py와 같은 방식)
  - PBR: 기준일 시가총액(보통주+우선주) ÷ 기준일 전에 공시된 가장 최근 지배주주지분
  - 적자 제외: 기준일 전에 공시된 가장 최근 분기 기준 TTM 지배주주 순이익 ≤ 0
  - 금융업: DART 업종 코드 64~66 (649 지주회사는 위 재무상태표의 유동자산 구분으로 판단)

선별된 종목을 기준일 종가에 같은 금액씩 사서 HOLD_YEARS년 뒤(또는 최신 거래일) 종가에 판다.
  - 매수·매도 때 각각 BUY_COST, SELL_COST를 뗀다
  - 그 사이 상장폐지된 종목은 −100%
  - 비교: KOSPI 지수, macro.csv 기준금리로 굴린 예금(단리, 세전)

주가 출처 (pykrx):
  - 종목 목록·시가총액·KOSPI 지수·상장 여부: KRX 정보데이터시스템 → 로그인 필요.
    collect.py와 같은 환경 변수 KRX_ID, KRX_PW를 쓴다 (터미널에서 export, 또는 .env에 저장)
  - 종목별 일별 종가: 네이버 금융 수정주가 (액면분할 등 반영, 배당은 미포함)
"""

import argparse
import csv
import datetime
import gzip
import json
import os
import statistics
import sys
import warnings

from dotenv import load_dotenv

load_dotenv()  # pykrx가 KRX_ID, KRX_PW 환경 변수를 읽으므로 import 전에 불러온다
warnings.filterwarnings("ignore")

from pykrx import stock  # noqa: E402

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
ROE_LAST_YEAR = 2024     # ROE에 쓰는 마지막 사업연도 (2022~2024)
ROE_YEARS = 3
CALENDAR_TICKER = "005930"  # 거래일 달력을 만들 때 쓰는 종목 (삼성전자)
KOSPI_INDEX = "1001"        # KRX 지수 코드: 코스피

KRX_CACHE = "krx_cache"
MACRO_CSV = "macro.csv"
PICKS_CSV = "backtest_picks.csv"
UNIVERSE_CSV = "backtest_universe.csv"

PICKS_HEADER = ["순위", "종목코드", "회사명", "업종코드", "PBR", "3년 평균 ROE(%)", "TTM 순이익(억원)",
                "시가총액(억원)", "매수일", "매수가", "매도일", "매도가", "상태",
                "수익률(비용 전 %)", "수익률(비용 후 %)", "사용 공시 최신 접수일"]
UNIVERSE_HEADER = ["종목코드", "회사명", "업종코드", "시가총액(억원)", "지배주주지분(억원)", "자기자본 출처",
                   "PBR", "TTM 순이익(억원)", "TTM 출처", "3년 평균 ROE(%)", "사용 공시 최신 접수일",
                   "결과", "이유"]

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


def recent_periods(base_date):
    """기준일 기준으로 가장 최근 보고서부터 차례대로: (연도, 보고서 코드)."""
    year = int(base_date[:4])
    periods = []
    for y in (year, year - 1, year - 2):
        # 결산기 말 기준 최신순: 3분기(9월) → 반기(6월) → 1분기(3월) → 전년 사업보고서(12월)
        periods += [(y, "11014"), (y, "11012"), (y, "11013"), (y - 1, "11011")]
    return periods


# ---------------------------------------------------------------
# KRX / 네이버 주가 (pykrx) + 캐시
# ---------------------------------------------------------------

def cached(name, fetch):
    """krx_cache/{name}.json.gz에 저장된 값이 있으면 쓰고, 없으면 fetch()로 받아 저장한다.

    과거 날짜의 시세는 바뀌지 않으므로 기한 없이 재사용한다 (빈 결과는 저장하지 않음).
    """
    path = os.path.join(KRX_CACHE, name + ".json.gz")
    if os.path.exists(path):
        with gzip.open(path, "rt", encoding="utf-8") as f:
            return json.load(f)
    data = fetch()
    if data:
        os.makedirs(KRX_CACHE, exist_ok=True)
        tmp = path + ".tmp"
        with gzip.open(tmp, "wt", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)
        os.replace(tmp, path)
    return data


def closes(ticker, start, end):
    """네이버 수정주가 종가 [(YYYYMMDD, 종가), ...]. 로그인 없이 받을 수 있다."""
    def fetch():
        df = stock.get_market_ohlcv(start, end, ticker)
        return [[ymd(d), float(c)] for d, c in zip(df.index, df["종가"])] if len(df) else []
    # 과거 구간만 영구 캐시. 오늘이 들어간 구간은 날짜까지 이름에 넣어 매일 새로 받는다
    suffix = "" if end < ymd(datetime.date.today()) else "_" + ymd(datetime.date.today())
    return cached(f"ohlcv_{ticker}_{start}_{end}{suffix}", fetch)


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


def market_caps(date):
    """그날 KOSPI 종목별 {코드: [종가, 시가총액, 상장주식수]}."""
    def fetch():
        df = stock.get_market_cap(date, market="KOSPI")
        return {t: [float(r["종가"]), float(r["시가총액"]), float(r["상장주식수"])] for t, r in df.iterrows()}
    try:
        data = cached(f"marketcap_KOSPI_{date}", fetch)
    except Exception:
        data = None
    if not data:
        raise need_login(f"{date} 시가총액")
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
        return item["amount"], label(year, reprt_code), current
    raise DartError("기준일 이전에 공시된 재무제표가 없음")


def pit_ttm(corp_code, base_date, used):
    """기준일 전에 공시된 가장 최근 보고서 기준 TTM 지배주주 순이익.

    분기·반기 보고서면 TTM = 올해 누적 + (작년 연간 − 작년 같은 기간 누적), 사업보고서면 연간 그대로.
    """
    for year, reprt_code in filed_reports(corp_code, base_date):
        if reprt_code == "11011":
            used.append(filed_date(corp_code, year, reprt_code))
            return ttm.owners_profit(corp_code, year, "11011", "thstrm_amount")["amount"], label(year, "11011")
        field = CUM_FIELD[reprt_code]
        require_before(corp_code, year, reprt_code, base_date, used)
        require_before(corp_code, year - 1, "11011", base_date, used)
        require_before(corp_code, year - 1, reprt_code, base_date, used)
        this_cum = ttm.owners_profit(corp_code, year, reprt_code, field)["amount"]
        last_annual = ttm.owners_profit(corp_code, year - 1, "11011", "thstrm_amount")["amount"]
        last_cum = ttm.owners_profit(corp_code, year - 1, reprt_code, field)["amount"]
        return this_cum + last_annual - last_cum, f"{label(year, reprt_code)} 기준"
    raise DartError("기준일 이전에 공시된 손익계산서가 없음")


def pit_roe(corp_code, base_date, used):
    """ROE_LAST_YEAR까지 ROE_YEARS개 사업보고서 ROE(%) 평균. ttm.roe_history와 같은 계산."""
    roes = []
    for year in range(ROE_LAST_YEAR - ROE_YEARS + 1, ROE_LAST_YEAR + 1):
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


def evaluate(code, info, caps, base_date):
    """한 회사의 기준일 지표. 결과 dict (제외면 '결과'에 이유)."""
    row = {"종목코드": code, "회사명": info["name"], "결과": "", "이유": ""}
    used = []
    try:
        corp_code, _ = ttm.find_corp_code(code)
        if code not in caps:
            raise DartError("기준일 시가총액 없음")
        market_cap = caps[code][1] + sum(caps[p][1] for p in info["preferred"] if p in caps)
        row["시가총액(억원)"] = eok(market_cap)

        equity, equity_source, current_assets = pit_equity(corp_code, base_date, used)
        row.update({"지배주주지분(억원)": eok(equity), "자기자본 출처": equity_source})
        financial, induty = is_financial(corp_code, current_assets)
        row["업종코드"] = induty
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

        row["3년 평균 ROE(%)"] = round(pit_roe(corp_code, base_date, used), 2)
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
    """(매수일, 매수가, 매도일, 매도가, 상태, 비용 전 수익률, 비용 후 수익률)."""
    series = closes(code, add_years(base_date, -1)[:6] + "01", end_date)
    buy_day, buy = price_on_or_before(series, base_date)
    if code not in still_listed:
        last_day = series[-1][0] if series else ""
        return buy_day, buy, last_day, None, f"상장폐지 (마지막 거래 {dash(last_day) if last_day else '?'})", -1.0, -1.0
    sell_day, sell = price_on_or_before(series, end_date)
    if not buy or not sell:
        raise KrxError(f"{code} 종가를 찾지 못함")
    status = "보유" if sell_day == end_date else f"거래정지 추정 (마지막 거래 {dash(sell_day)})"
    gross = sell / buy - 1
    net = (1 - BUY_COST) * (sell / buy) * (1 - SELL_COST) - 1
    return buy_day, buy, sell_day, sell, status, gross, net


def deposit_return(base_date, end_date):
    """macro.csv 기준금리로 굴린 예금 수익률 (단리, 실제 일수/365, 세전).

    하루하루 '그 달 초에 적용되던 금리' = 전달 말 기준금리를 쓴다 (월 중간 변경은 다음 달부터 반영).
    """
    rates = {}
    with open(MACRO_CSV, encoding="utf-8-sig") as f:
        for r in csv.DictReader(f):
            if r["base_rate"]:
                rates[r["날짜"]] = float(r["base_rate"])
    day = datetime.date(int(base_date[:4]), int(base_date[4:6]), int(base_date[6:]))
    end = datetime.date(int(end_date[:4]), int(end_date[4:6]), int(end_date[6:]))
    total, used = 0.0, set()
    while day < end:
        prev = (day.replace(day=1) - datetime.timedelta(days=1)).strftime("%Y-%m")
        if prev not in rates:
            raise SystemExit(f"{MACRO_CSV}에 {prev} 기준금리가 없습니다. ecos.py를 다시 실행하세요.")
        total += rates[prev] / 100 / 365
        used.add((prev, rates[prev]))
        day += datetime.timedelta(days=1)
    return total, sorted(used)


# ---------------------------------------------------------------
# 출력
# ---------------------------------------------------------------

def save_csv(path, header, rows):
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=header, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def pct(x):
    return "" if x is None else round(x * 100, 2)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--limit", type=int, help="앞 N개 회사만 (시험용)")
    args = parser.parse_args()
    sys.stdout.reconfigure(line_buffering=True)

    # collect.py와 같은 KRX 로그인 정보: 환경 변수 KRX_ID, KRX_PW (.env에 있으면 그것도 읽음)
    if not (os.getenv("KRX_ID") and os.getenv("KRX_PW")):
        sys.exit("KRX_ID / KRX_PW가 없습니다. collect.py 때처럼 터미널에서\n"
                 '  export KRX_ID="내아이디"\n  export KRX_PW="내비밀번호"\n'
                 "를 입력한 뒤 같은 터미널에서 실행하거나, .env에 두 줄을 넣어 주세요.")

    # 1) 기준일·종료일
    month_start = BASE_MONTH + "01"
    base_date = trading_days(month_start, BASE_MONTH + "31")[0]
    target = add_years(base_date, HOLD_YEARS)
    today = ymd(datetime.date.today())
    days = trading_days(base_date, min(target, today))
    end_date = days[-1]
    print(f"기준일(매수) {dash(base_date)} → 종료일(매도) {dash(end_date)}"
          f"{'' if end_date == target else f' (목표 {dash(target)} 이전 마지막 거래일)'}")

    # 2) 기준일 KOSPI 종목·시가총액
    tickers = listed_tickers(base_date, "KOSPI")
    caps = market_caps(base_date)
    commons = common_stocks(tickers)
    codes = sorted(commons)[: args.limit] if args.limit else sorted(commons)
    print(f"기준일 KOSPI {len(tickers)}개 종목 → 우선주 제외 {len(commons)}개 회사"
          f"{f' 중 앞 {len(codes)}개만' if args.limit else ''}")

    # 3) 회사별 지표 (기준일 이전 공시만)
    universe = []
    for i, code in enumerate(codes, 1):
        row = evaluate(code, commons[code], caps, base_date)
        universe.append(row)
        if i % 50 == 0 or i == len(codes):
            print(f"  [{i}/{len(codes)}] {code} {row['회사명']}: {row['결과']} {row['이유']}")

    # 4) 선별 (screen.py와 같은 규칙)
    candidates = [r for r in universe if r["결과"] == "대상"]
    low_pbr, pbr_limit = take_lowest(candidates, "PBR", PBR_RATIO)
    picks, roe_limit = take_highest(low_pbr, "3년 평균 ROE(%)", ROE_RATIO)
    picked = {r["종목코드"] for r in picks}
    low = {r["종목코드"] for r in low_pbr}
    for r in candidates:
        r["결과"] = "선별" if r["종목코드"] in picked else "탈락"
        r["이유"] = "" if r["종목코드"] in picked else ("ROE 기준 미달" if r["종목코드"] in low else "PBR 기준 초과")
    save_csv(UNIVERSE_CSV, UNIVERSE_HEADER, universe)

    excluded = [r for r in universe if r["결과"] == "제외"]
    print(f"\n제외 {len(excluded)}개 (금융업 {sum(r['이유'] == '금융업' for r in excluded)}, "
          f"TTM 적자 {sum(r['이유'] == 'TTM 적자' for r in excluded)}, "
          f"기준일 이후 정정 {sum('기준일' in r['이유'] for r in excluded)}, "
          f"그 밖의 계산 실패 {sum(r['이유'].startswith('계산 실패') and '기준일' not in r['이유'] for r in excluded)})"
          f" → 대상 {len(candidates)}개 → PBR 하위 {PBR_RATIO:.0%} {len(low_pbr)}개 (PBR ≤ {pbr_limit:.2f})"
          f" → ROE 상위 {ROE_RATIO:.0%} {len(picks)}개 (ROE ≥ {roe_limit:.1f}%)")

    # 5) 수익률
    still_listed = {}
    for market in ("KOSPI", "KOSDAQ", "KONEX"):
        still_listed.update(listed_tickers(end_date, market))
    for rank, r in enumerate(picks, 1):
        buy_day, buy, sell_day, sell, status, gross, net = stock_return(r["종목코드"], base_date, end_date,
                                                                        still_listed)
        r.update({"순위": rank, "매수일": dash(buy_day) if buy_day else "", "매수가": buy,
                  "매도일": dash(sell_day) if sell_day else "", "매도가": sell if sell is not None else "",
                  "상태": status, "gross": gross, "net": net,
                  "수익률(비용 전 %)": pct(gross), "수익률(비용 후 %)": pct(net)})
    save_csv(PICKS_CSV, PICKS_HEADER, picks)

    index = kospi_closes(base_date, end_date)
    kospi = price_on_or_before(index, end_date)[1] / price_on_or_before(index, base_date)[1] - 1
    deposit, rates_used = deposit_return(base_date, end_date)

    nets = [r["net"] for r in picks]
    gross_mean = statistics.mean(r["gross"] for r in picks)
    net_mean = statistics.mean(nets)
    best = max(picks, key=lambda r: r["net"])
    worst = min(picks, key=lambda r: r["net"])
    delisted = [r for r in picks if r["상태"].startswith("상장폐지")]

    print(f"\n요약 ({dash(base_date)} → {dash(end_date)}, 동일 비중 매수 후 보유)")
    table = [
        ("저PBR·고ROE 포트폴리오 (비용 후)", net_mean),
        ("저PBR·고ROE 포트폴리오 (비용 전)", gross_mean),
        ("KOSPI 지수", kospi),
        ("예금 (기준금리, 단리·세전)", deposit),
    ]
    for name, value in table:
        print(f"  {name:<28} {value * 100:>8.2f}%")
    print(f"  {'초과수익 vs KOSPI':<28} {(net_mean - kospi) * 100:>8.2f}%p")
    print(f"  {'초과수익 vs 예금':<28} {(net_mean - deposit) * 100:>8.2f}%p")
    print(f"\n  종목 {len(picks)}개: 상승 {sum(n > 0 for n in nets)}개, 하락 {sum(n <= 0 for n in nets)}개, "
          f"상장폐지 {len(delisted)}개, KOSPI 이긴 종목 {sum(n > kospi for n in nets)}개")
    print(f"  중앙값 {statistics.median(nets) * 100:.2f}%, "
          f"최고 {best['회사명']} {best['net'] * 100:.2f}%, 최저 {worst['회사명']} {worst['net'] * 100:.2f}%")
    print(f"  비용: 매수 {BUY_COST:.1%} + 매도 {SELL_COST:.1%}, 예금 금리: "
          + ", ".join(f"{m} {v}%" for m, v in rates_used if m in (rates_used[0][0], rates_used[-1][0])))
    print(f"\n저장: {PICKS_CSV} ({len(picks)}개 종목), {UNIVERSE_CSV} ({len(universe)}개 회사, 제외 이유 포함)")


if __name__ == "__main__":
    try:
        main()
    except (KrxError, DartLimitError) as e:
        sys.exit(f"중단: {e}")
