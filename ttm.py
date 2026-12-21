"""OpenDART 전체 재무제표(fnlttSinglAcntAll)로 지배주주 기준 지표를 계산한다.
연결재무제표(CFS)를 쓰고, 자회사가 없어 연결이 없는 회사는 별도재무제표(OFS)를 쓴다.

- ttm_net_income : TTM 지배주주 순이익 = 올해 3분기 누적 + (작년 연간 − 작년 3분기 누적)
- roe_history    : 최근 3개 사업보고서의 연도별 ROE와 3년 평균
                   ROE = 지배기업 소유주 귀속 당기순이익 ÷ 평균 지배기업 소유주지분
                   평균 = (기초 + 기말) ÷ 2, 둘 다 그 해 사업보고서에서 가져옴
- ttm_per        : collect.py가 만든 kospi_날짜.csv의 시가총액 ÷ TTM 지배주주 순이익
"""

import csv
import datetime
import functools
import glob
import gzip
import json
import os
import sys
import time

import requests
from dotenv import load_dotenv

from corp_codes import load_corp_codes

URL = "https://opendart.fss.or.kr/api/fnlttSinglAcntAll.json"
REPORT_NAMES = {"11011": "사업보고서", "11012": "반기보고서", "11013": "1분기보고서", "11014": "3분기보고서"}

CACHE_DIR = "dart_cache"
NO_DATA_TTL = 24 * 60 * 60   # '데이터 없음(013)' 응답은 하루만 믿는다 (곧 공시될 수 있으므로)
NO_DATA_FINAL_AGE = 2        # 단, 올해보다 2년 이상 지난 회계연도의 '데이터 없음'은 계속 믿는다 (이제 새로 공시될 일이 없음)
REQUEST_DELAY = 0.1          # 실제 DART 호출 전에 쉬는 시간(초). 캐시에서 읽을 때는 쉬지 않는다
MAX_TRIES = 3                # 응답이 늦거나 끊기면 다시 시도하는 최대 횟수
FS_NAMES = {"CFS": "연결", "OFS": "별도"}


class DartError(Exception):
    """회사 하나를 계산하지 못한 이유. batch.py는 이걸 잡아서 failed.csv에 적고 다음 회사로 넘어간다."""


class DartLimitError(DartError):
    """DART 하루 호출 한도(20,000건)를 넘겼거나 키가 막힘. 계속해 봐야 모두 실패하므로 batch를 멈춘다."""

# 계정 이름("지배기업 소유주지분")은 재무상태표·손익계산서·포괄손익계산서에 똑같이 나오므로
# 이름 대신 IFRS 표준 계정코드(account_id)와 재무제표 구분(sj_div)으로 찾는다.
PROFIT_OWNERS = "ifrs-full_ProfitLossAttributableToOwnersOfParent"   # 지배기업 소유주 귀속 당기순이익
EQUITY_OWNERS = "ifrs-full_EquityAttributableToOwnersOfParent"       # 지배기업 소유주지분(자본)
INCOME_STATEMENTS = ("IS", "CIS")  # 손익계산서를 포괄손익계산서 하나로 합쳐 내는 회사도 있어서 둘 다 본다
BALANCE_SHEET = ("BS",)


@functools.lru_cache(maxsize=None)
def get_api_key():
    load_dotenv()
    api_key = os.getenv("DART_API_KEY")
    if not api_key:
        raise DartLimitError("DART_API_KEY가 없습니다. .env 파일을 확인해주세요.")
    return api_key


@functools.lru_cache(maxsize=None)
def corp_code_map():
    """{종목코드: (corp_code, 회사명)}. corp_codes.csv를 한 번만 읽는다."""
    return {c["stock_code"]: (c["corp_code"], c["corp_name"]) for c in load_corp_codes()}


def find_corp_code(stock_code):
    """종목코드(예: 005930)로 DART corp_code(예: 00126380)와 회사명을 찾는다."""
    try:
        return corp_code_map()[stock_code]
    except KeyError:
        raise DartError(f"종목코드 {stock_code}가 corp_codes.csv에 없음") from None


def cache_path(corp_code, year, reprt_code, fs_div="CFS"):
    # .json.gz: JSON을 gzip으로 압축해서 저장한다 (재무제표 JSON은 반복되는 글자가 많아 1/10 이하로 줄어든다)
    return os.path.join(CACHE_DIR, f"{corp_code}_{year}_{reprt_code}_{fs_div}.json.gz")


def read_cache(path, year):
    """쓸 수 있는 캐시면 DART 응답(dict), 없거나 오래됐거나 깨졌으면 None."""
    if not os.path.exists(path):
        return None
    try:
        with gzip.open(path, "rt", encoding="utf-8") as f:  # rt: 압축을 풀면서 글자(text)로 읽기
            data = json.load(f)
    except (OSError, EOFError, ValueError):
        return None  # 저장 도중 멈춰서 깨진 파일 등 → 다시 받는다
    if data.get("status") == "000":
        return data
    if int(year) <= datetime.date.today().year - NO_DATA_FINAL_AGE:
        return data  # 오래된 회계연도의 '데이터 없음'은 만료 없이 재사용
    if time.time() - os.path.getmtime(path) < NO_DATA_TTL:
        return data  # 최근 회계연도의 '데이터 없음'은 하루 동안만 재사용
    return None


def write_cache(path, data):
    os.makedirs(CACHE_DIR, exist_ok=True)
    temp = path + ".tmp"
    with gzip.open(temp, "wt", encoding="utf-8") as f:  # wt: 글자로 쓰면서 압축하기
        json.dump(data, f, ensure_ascii=False)
    os.replace(temp, path)  # 다 쓴 뒤에 이름을 바꿔서, 중간에 멈춰도 깨진 캐시가 남지 않게 한다


def request_dart(params, label, url=URL):
    """DART 호출. 응답이 늦거나 끊기면 1초, 2초 쉬고 최대 3번까지 시도한다."""
    for attempt in range(1, MAX_TRIES + 1):
        time.sleep(REQUEST_DELAY)
        try:
            response = requests.get(url, params=params, timeout=20)
            response.raise_for_status()
            return response.json()
        except (requests.RequestException, ValueError) as e:
            if attempt == MAX_TRIES:
                raise DartError(f"DART 통신 실패 ({label}, {MAX_TRIES}번 시도): {e}") from None
            time.sleep(attempt)


@functools.lru_cache(maxsize=32)
def fetch_statements(corp_code, year, reprt_code, fs_div="CFS"):
    """보고서 하나의 전체 재무제표 행 목록. 그 재무제표가 없으면 None.

    fs_div: CFS = 연결재무제표, OFS = 별도재무제표(회사 혼자만의 재무제표)
    1) dart_cache/에 저장된 응답이 있으면 그걸 쓴다.
    2) 없으면 0.1초 쉬고 DART를 호출해서, 정상(000)·데이터 없음(013) 응답을 저장한다.
    lru_cache: 회사 하나를 계산하는 동안 같은 보고서 파일을 여러 번 읽지 않게 한다.
    """
    label = f"{year}년 {REPORT_NAMES[reprt_code]} {FS_NAMES[fs_div]}"
    path = cache_path(corp_code, year, reprt_code, fs_div)
    data = read_cache(path, year)

    if data is None:
        params = {
            "crtfc_key": get_api_key(),
            "corp_code": corp_code,
            "bsns_year": str(year),
            "reprt_code": reprt_code,
            "fs_div": fs_div,
        }
        data = request_dart(params, label)
        if data.get("status") in ("000", "013"):
            write_cache(path, data)

    status = data.get("status")
    if status == "013":  # 조회된 데이터가 없음 (아직 공시 전, 또는 그 재무제표를 안 만드는 회사)
        return None
    if status in ("010", "011", "012", "020", "901"):  # 키 문제·IP 차단·호출 한도 초과
        raise DartLimitError(f"DART 사용 불가 ({status}: {data.get('message')})")
    if status != "000":
        raise DartError(f"{label} 조회 실패 ({status}: {data.get('message')})")
    return tuple(normalize_ids(row) for row in data["list"])


def normalize_ids(row):
    """예전 보고서(2015~2016년경)는 'ifrs_ProfitLoss'처럼 옛 접두어를 쓴다 → 'ifrs-full_'로 통일."""
    account_id = row.get("account_id", "")
    if account_id.startswith("ifrs_"):
        row = {**row, "account_id": "ifrs-full_" + account_id[len("ifrs_"):]}
    return row


NOT_STANDARD = "-표준계정코드 미사용-"
ORDINARY_OWNERS = "ifrs-full_ProfitLossAttributableToOrdinaryEquityHoldersOfParentEntity"  # 보통주 지배주주 몫 (회사마다 쓰임이 달라 이름도 확인)
CONTINUING_OWNERS = "ifrs-full_IncomeFromContinuingOperationsAttributableToOwnersOfParent"     # 지배주주 몫 계속영업이익
DISCONTINUED_OWNERS = "ifrs-full_IncomeFromDiscontinuedOperationsAttributableToOwnersOfParent"  # 지배주주 몫 중단영업이익
APPROX = "근사"  # 이 글자가 계정 설명에 들어가면 batch.py가 failed.csv에 '주의'로 남긴다


def load_report(corp_code, year, reprt_code):
    """(행 목록, CFS 또는 OFS). 연결재무제표가 없으면 별도재무제표를 쓴다.

    자회사가 없는 회사는 연결재무제표를 만들지 않는다. 그런 회사는 별도재무제표가 곧 회사 전체이고,
    비지배지분이 없으니 당기순이익·자본총계 전체가 지배주주(=회사 주주) 몫이다.
    """
    for fs_div in ("CFS", "OFS"):
        rows = fetch_statements(corp_code, year, reprt_code, fs_div)
        if rows is not None:
            return rows, fs_div
    raise DartError(f"{year}년 {REPORT_NAMES[reprt_code]}가 DART에 없음 (연결·별도 모두)")


def make_item(row, field, year, reprt_code, fs_div, note=""):
    """DART 한 줄에서 금액과 출처 정보를 꺼낸다.

    field:
      - 사업보고서: thstrm_amount = 1년치(손익) 또는 기말 잔액(재무상태표), frmtrm_amount = 전기
      - 3분기보고서 손익: thstrm_amount = 7~9월 3개월치, thstrm_add_amount = 1~9월 누적
    """
    amount = amount_of(row, field)
    if amount is None:
        raise DartError(f"{year}년 {REPORT_NAMES[reprt_code]} '{row['account_nm']}'의 "
                        f"{field} 값이 비어 있거나 숫자가 아님: {row.get(field)!r}")
    return {
        "amount": amount,
        "source": f"{year}년 {REPORT_NAMES[reprt_code]} {FS_NAMES[fs_div]} ({row['sj_nm']})",
        "account": f"{row['account_nm']} [{row['account_id']}]" + (f" ※ {note}" if note else ""),
        "field": field,
        "period": row["thstrm_nm"],
        "url": f"https://dart.fss.or.kr/dsaf001/main.do?rcpNo={row['rcept_no']}",
    }


def amount_of(row, field):
    """금액 글자 → 정수. 비어 있거나 숫자가 아니면 None."""
    try:
        return int((row.get(field) or "").replace(",", "").strip())
    except ValueError:
        return None


def find_row(rows, sj_divs, match):
    """sj_divs 순서대로(예: IS 먼저, 없으면 CIS) 조건에 맞는 첫 줄."""
    for sj_div in sj_divs:
        for row in rows:
            if row["sj_div"] == sj_div and match(row):
                return row
    return None


def has_noncontrolling(rows):
    """보고서에 비지배지분이 한 줄이라도 있는지 (자회사 지분을 100% 갖고 있으면 없다)."""
    return any("NoncontrollingInterests" in r["account_id"] or "비지배" in r["account_nm"]
               for r in rows if r["sj_div"] in ("BS", "IS", "CIS"))


def is_owners_name(name):
    """'지배기업 소유주 ...' 류 이름인지 (비지배·주당이익·포괄손익 줄은 제외)."""
    name = name.replace(" ", "")
    return ("지배" in name and "비지배" not in name
            and not any(word in name for word in ("주당", "희석", "포괄")))


def has_profit_word(name):
    return any(word in name for word in ("순이익", "순손익", "순손실"))


def adds_up_to_profit(rows, candidate, field):
    """후보 줄 + 같은 표의 '비지배' 줄(비어 있으면 0) = 당기순이익이면 True.

    '지배기업 소유주지분' 같은 이름은 순이익 줄인지 포괄이익 줄인지 이름만으로 모른다.
    TYM처럼 같은 이름이 두 번(포괄이익용, 순이익용) 나오기도 해서, 더해서 맞는 쪽을 고른다.
    """
    total = find_row(rows, (candidate["sj_div"],), lambda r: r["account_id"] == "ifrs-full_ProfitLoss")
    owners = amount_of(candidate, field)
    if total is None or owners is None or amount_of(total, field) is None:
        return False
    nci_amounts = {0}  # 비지배 몫이 없거나 빈칸인 경우
    for r in rows:
        if r["sj_div"] == candidate["sj_div"] and "비지배" in r["account_nm"]:
            if amount_of(r, field) is not None:
                nci_amounts.add(amount_of(r, field))
    return any(owners + nci == amount_of(total, field) for nci in nci_amounts)


def owners_profit(corp_code, year, reprt_code, field):
    """지배기업 소유주 귀속 당기순이익. 회사마다 공시 방식이 달라서 차례로 찾아본다.

    0) 별도재무제표(자회사 없음) → 당기순이익 전체
    1) 표준 계정코드 ProfitLossAttributableToOwnersOfParent (IS → CIS)
    2) 지배주주 몫이 계속영업 + 중단영업으로 나뉘어 있으면 둘을 더한다
    3) 표준 코드를 안 쓴 줄(또는 OrdinaryEquityHolders 코드) 중 이름이 '지배기업 소유주 ...'인 줄
       3-1) 이름에 '순이익'이 들어 있으면 그 줄
       3-2) 아니면 + 비지배 줄 = 당기순이익으로 검산되는 줄
    4) 지배/비지배 구분이 아예 없으면 당기순이익 전체
       (비지배지분이 있는 회사면 비지배 몫이 섞인 '근사값'이라 표시한다)
    """
    rows, fs_div = load_report(corp_code, year, reprt_code)
    profit_loss = find_row(rows, INCOME_STATEMENTS, lambda r: r["account_id"] == "ifrs-full_ProfitLoss")

    if fs_div == "OFS":
        if profit_loss is None:
            raise DartError(f"{year}년 {REPORT_NAMES[reprt_code]} 별도재무제표에 당기순이익이 없음")
        return make_item(profit_loss, field, year, reprt_code, fs_div, "연결 없음 → 별도 당기순이익 전체")

    row = find_row(rows, INCOME_STATEMENTS, lambda r: r["account_id"] == PROFIT_OWNERS)
    if row:
        return make_item(row, field, year, reprt_code, fs_div)

    cont = find_row(rows, INCOME_STATEMENTS, lambda r: r["account_id"] == CONTINUING_OWNERS)
    if cont and amount_of(cont, field) is not None:
        item = make_item(cont, field, year, reprt_code, fs_div)
        disc = find_row(rows, (cont["sj_div"],), lambda r: r["account_id"] == DISCONTINUED_OWNERS)
        disc_amount = amount_of(disc, field) if disc else None
        if disc_amount:
            item["amount"] += disc_amount
            item["account"] = (f"지배주주 계속영업손익 + 중단영업손익({disc_amount:,}) "
                               f"[{CONTINUING_OWNERS} + {DISCONTINUED_OWNERS}]")
        else:
            item["account"] += " ※ 중단영업 없음, 계속영업손익 = 당기순이익"
        return item

    candidates = [r for r in rows if r["sj_div"] in INCOME_STATEMENTS
                  and r["account_id"] in (NOT_STANDARD, ORDINARY_OWNERS)
                  and is_owners_name(r["account_nm"])]
    for r in candidates:
        if has_profit_word(r["account_nm"]) and amount_of(r, field) is not None:
            return make_item(r, field, year, reprt_code, fs_div, "표준코드 미사용, 계정 이름으로 찾음")
    for r in candidates:
        if adds_up_to_profit(rows, r, field):
            return make_item(r, field, year, reprt_code, fs_div, "표준코드 미사용, +비지배 = 당기순이익으로 검산")

    if profit_loss is not None:
        if has_noncontrolling(rows):
            note = f"{APPROX}: 지배/비지배 구분이 없어 당기순이익 전체 사용 (비지배 몫 포함)"
        else:
            note = "비지배지분이 없어 당기순이익 전체 사용"
        return make_item(profit_loss, field, year, reprt_code, fs_div, note)

    raise DartError(f"{year}년 {REPORT_NAMES[reprt_code]}에서 지배주주 순이익 계정을 찾지 못함")


def owners_equity(corp_code, year, reprt_code, field):
    """지배기업 소유주지분(자본). 차례로 찾아본다.

    0) 별도재무제표(자회사 없음) → 자본총계 전체
    1) 표준 계정코드 EquityAttributableToOwnersOfParent
    2) 자본총계 − 비지배지분 (비지배지분 칸이 비어 있으면 0으로 본다)
    3) 재무상태표에 비지배지분 줄이 없으면 자본총계 전체
    자본총계·비지배지분은 표준 코드가 없으면 이름('자본총계', '비지배지분')으로도 찾는다.
    """
    rows, fs_div = load_report(corp_code, year, reprt_code)

    if fs_div == "CFS":
        row = find_row(rows, BALANCE_SHEET, lambda r: r["account_id"] == EQUITY_OWNERS)
        if row:
            return make_item(row, field, year, reprt_code, fs_div)

    total = find_row(rows, BALANCE_SHEET, lambda r: r["account_id"] == "ifrs-full_Equity")
    total = total or find_row(rows, BALANCE_SHEET, lambda r: r["account_nm"].replace(" ", "") == "자본총계")
    if total is None:
        raise DartError(f"{year}년 {REPORT_NAMES[reprt_code]}에서 자본총계를 찾지 못함")

    if fs_div == "OFS":
        return make_item(total, field, year, reprt_code, fs_div, "연결 없음 → 별도 자본총계 전체")

    nci = find_row(rows, BALANCE_SHEET, lambda r: r["account_id"] == "ifrs-full_NoncontrollingInterests")
    nci = nci or find_row(rows, BALANCE_SHEET, lambda r: r["account_nm"].replace(" ", "") == "비지배지분")
    if nci is None:
        return make_item(total, field, year, reprt_code, fs_div, "비지배지분 줄이 없어 자본총계 전체 사용")

    item = make_item(total, field, year, reprt_code, fs_div)
    nci_amount = amount_of(nci, field) or 0  # 빈칸이면 0
    item["amount"] -= nci_amount
    item["account"] = f"자본총계 − 비지배지분({nci_amount:,}) ※ 지배주주 지분 줄이 없어 계산"
    return item


def latest_year_with(corp_code, reprt_code):
    """그 보고서가 나와 있는 가장 최근 연도 (올해부터 거슬러 올라가며 확인).

    연결재무제표로 먼저 찾고, 3년 동안 연결이 하나도 없을 때만 별도재무제표로 찾는다.
    (연결이 있는 대부분의 회사에서 별도 조회를 하지 않아 DART 호출을 아낀다)
    """
    this_year = datetime.date.today().year
    for fs_div in ("CFS", "OFS"):
        for year in range(this_year, this_year - 3, -1):
            if fetch_statements(corp_code, year, reprt_code, fs_div) is not None:
                return year
    raise DartError(f"최근 3년 안에 {REPORT_NAMES[reprt_code]}가 없음 (연결·별도 모두)")


def ttm_net_income(stock_code, year=None):
    """TTM 지배주주 순이익(원)과 계산에 쓴 세 숫자의 출처.

    year: '올해' = 3분기보고서가 나온 해. 생략하면 가장 최근 3분기보고서가 있는 해.
    """
    corp_code, corp_name = find_corp_code(stock_code)
    if year is None:
        year = latest_year_with(corp_code, "11014")

    this_q3 = owners_profit(corp_code, year, "11014", "thstrm_add_amount")
    last_annual = owners_profit(corp_code, year - 1, "11011", "thstrm_amount")
    last_q3 = owners_profit(corp_code, year - 1, "11014", "thstrm_add_amount")

    last_q4 = last_annual["amount"] - last_q3["amount"]
    return {
        "corp_name": corp_name,
        "corp_code": corp_code,
        "year": year,
        "ttm": this_q3["amount"] + last_q4,
        "last_q4": last_q4,
        "this_q3": this_q3,
        "last_annual": last_annual,
        "last_q3": last_q3,
    }


def roe_history(stock_code, last_year=None, years=3):
    """최근 사업보고서 years개의 연도별 ROE(%)와 단순 평균.

    각 연도는 그 해의 사업보고서에서 직접 가져온다 (나중 보고서의 '전기' 칸이 아니라).
    last_year: 마지막 사업연도. 생략하면 사업보고서가 나와 있는 가장 최근 연도.
    """
    corp_code, corp_name = find_corp_code(stock_code)
    if last_year is None:
        last_year = latest_year_with(corp_code, "11011")

    rows = []
    for year in range(last_year - years + 1, last_year + 1):
        profit = owners_profit(corp_code, year, "11011", "thstrm_amount")
        # 기말 = 그 해 사업보고서의 당기말(thstrm_amount)
        # 기초 = 같은 보고서의 전기말(frmtrm_amount). 전년도 보고서 대신 같은 보고서를 써서
        #        회계정책 변경 등으로 작년 숫자를 고쳐 다시 낸 경우에도 기초·기말 기준이 맞는다.
        #        전기 칸이 비어 있으면(상장 첫해 등) 전년도 사업보고서의 기말 값을 쓴다.
        end_equity = owners_equity(corp_code, year, "11011", "thstrm_amount")
        try:
            begin_equity = owners_equity(corp_code, year, "11011", "frmtrm_amount")
        except DartError:
            begin_equity = owners_equity(corp_code, year - 1, "11011", "thstrm_amount")
            begin_equity["account"] += " ※ 같은 보고서에 전기 값이 없어 전년도 보고서 기말 값 사용"
        avg_equity = (begin_equity["amount"] + end_equity["amount"]) / 2
        if avg_equity <= 0:
            raise DartError(f"{year}년 평균 지배기업 소유주지분이 0 이하(자본잠식)라 ROE 계산 불가")
        rows.append({
            "year": year,
            "profit": profit,
            "begin_equity": begin_equity,
            "end_equity": end_equity,
            "avg_equity": avg_equity,
            "roe": profit["amount"] / avg_equity * 100,
        })

    average = sum(r["roe"] for r in rows) / len(rows)
    return {"corp_name": corp_name, "years": rows, "average": average}


def approx_notes(*items):
    """계산에 쓴 숫자 중 '근사값'이 있으면 그 설명 목록 (batch.py가 failed.csv에 '주의'로 남긴다)."""
    return [f"{i['source']}: {i['account']}" for i in items if APPROX in i["account"]]


COMPANY_URL = "https://opendart.fss.or.kr/api/company.json"
COMPANY_TTL = 30 * 24 * 60 * 60  # 회사 개황(업종 코드 등)은 잘 안 바뀌어서 30일 동안 재사용


def company_info(corp_code):
    """DART 기업개황(company.json): 회사명, 업종 코드(induty_code, 한국표준산업분류) 등.

    dart_cache/company_{corp_code}.json.gz 에 저장해서 30일 동안 다시 부르지 않는다.
    """
    path = os.path.join(CACHE_DIR, f"company_{corp_code}.json.gz")
    if os.path.exists(path) and time.time() - os.path.getmtime(path) < COMPANY_TTL:
        try:
            with gzip.open(path, "rt", encoding="utf-8") as f:
                return json.load(f)
        except (OSError, EOFError, ValueError):
            pass  # 깨진 파일이면 다시 받는다
    data = request_dart({"crtfc_key": get_api_key(), "corp_code": corp_code},
                        "기업개황", url=COMPANY_URL)
    status = data.get("status")
    if status in ("010", "011", "012", "020", "901"):
        raise DartLimitError(f"DART 사용 불가 ({status}: {data.get('message')})")
    if status != "000":
        raise DartError(f"기업개황 조회 실패 ({status}: {data.get('message')})")
    write_cache(path, data)
    return data


def latest_kospi_csv():
    """collect.py가 만든 kospi_YYYYMMDD.csv 중 가장 최근 날짜 파일."""
    files = sorted(glob.glob("kospi_[0-9]" + "[0-9]" * 7 + ".csv"))
    if not files:
        raise DartLimitError("kospi_날짜.csv가 없습니다. 먼저 collect.py를 실행해주세요.")
    return files[-1]


@functools.lru_cache(maxsize=None)
def read_kospi_rows(path):
    """kospi_날짜.csv 전체 줄. 한 번만 읽는다 (batch에서 종목마다 다시 읽지 않게)."""
    with open(path, newline="", encoding="utf-8-sig") as f:
        return tuple(csv.DictReader(f))  # csv 모듈은 값을 글자로 읽어서 005930의 0이 유지된다


def is_preferred_of(code, name, common_code):
    """code가 common_code(보통주)의 우선주인지.

    KRX 규칙: 우선주는 보통주와 앞 5자리가 같고 6번째 자리만 다르다
    (005930 삼성전자 → 005935 삼성전자우, 37550K DL이앤씨우).
    이름은 '남선알미우'처럼 줄여 쓰기도 해서, 앞부분 대신 '우'가 들어 있는지만 확인한다.
    """
    return (code != common_code
            and code[:5] == common_code[:5]
            and code[5] != "0"
            and "우" in name)


def to_int(text):
    return int(text) if text not in ("", None) else None


def load_market_cap(stock_code, path=None):
    """kospi_날짜.csv에서 보통주와 그 우선주들의 시가총액을 찾아 합친다.

    지배주주 순이익은 보통주·우선주 주주 모두의 몫이라서,
    PER을 구할 때 시가총액도 두 가지를 합쳐야 분자·분모의 범위가 맞는다.
    """
    path = path or latest_kospi_csv()
    rows = read_kospi_rows(path)

    common = next((r for r in rows if r["종목코드"] == stock_code), None)
    if common is None:
        raise DartError(f"{path}에 종목코드 {stock_code}가 없음")
    if to_int(common["시가총액"]) is None:
        raise DartError(f"{path}에 {common['종목명']}의 시가총액이 비어 있음")

    shares, missing = [], []
    for r in rows:
        if r["종목코드"] == stock_code or is_preferred_of(r["종목코드"], r["종목명"], stock_code):
            cap = to_int(r["시가총액"])
            if cap is None:  # 우선주 시가총액이 비어 있으면 합계에서 빼고, 뺐다는 기록을 남긴다
                missing.append(f"{r['종목명']}({r['종목코드']})")
                continue
            shares.append({"code": r["종목코드"], "name": r["종목명"],
                           "close": to_int(r["종가"]), "market_cap": cap})

    return {
        "market_cap": sum(s["market_cap"] for s in shares),  # 보통주 + 우선주
        "shares": shares,
        "missing": missing,
        "krx_per": common["PER"],
        "date": common["날짜"],
        "file": path,
    }


def ttm_per(stock_code, year=None):
    """TTM PER = (보통주 + 우선주 시가총액) ÷ TTM 지배주주 순이익. 적자면 None."""
    cap = load_market_cap(stock_code)
    ttm = ttm_net_income(stock_code, year)
    per = cap["market_cap"] / ttm["ttm"] if ttm["ttm"] > 0 else None
    return {"per": per, "cap": cap, "ttm": ttm}


# ----------------------------------------------------------------------
# 아래는 직접 실행했을 때만 도는 테스트 출력
# ----------------------------------------------------------------------
def jo(amount):
    """원 → '조' 글자 (보기용)."""
    return f"{amount / 1_000_000_000_000:,.2f}조"


def show_source(label, item):
    print(f"  [{label}] {item['amount']:,}원 ({jo(item['amount'])})")
    print(f"      {item['source']} / {item['period']} / 칸 {item['field']}")
    print(f"      계정: {item['account']}")
    print(f"      공시: {item['url']}")


def main(code):
    result = ttm_per(code)
    t, cap = result["ttm"], result["cap"]
    print(f"===== {t['corp_name']} ({code} → corp_code {t['corp_code']}) =====\n")

    print("1) TTM 지배주주 순이익 (연결, 연결이 없으면 별도)")
    show_source(f"{t['year']}년 3분기 누적", t["this_q3"])
    show_source(f"{t['year'] - 1}년 연간", t["last_annual"])
    show_source(f"{t['year'] - 1}년 3분기 누적", t["last_q3"])
    print(f"  {t['year'] - 1}년 4분기 = {jo(t['last_annual']['amount'])} − "
          f"{jo(t['last_q3']['amount'])} = {jo(t['last_q4'])}")
    print(f"  TTM = {jo(t['this_q3']['amount'])} + {jo(t['last_q4'])} = {t['ttm']:,}원 ({jo(t['ttm'])})\n")

    print("2) ROE (지배주주 순이익 ÷ 평균 지배기업 소유주지분)")
    r = roe_history(code)
    for y in r["years"]:
        print(f"  {y['year']}년  ({y['profit']['source']}, {y['profit']['url']})")
        print(f"     평균 자본 = (기초 {jo(y['begin_equity']['amount'])} [frmtrm_amount] + "
              f"기말 {jo(y['end_equity']['amount'])} [thstrm_amount]) ÷ 2 = {jo(y['avg_equity'])}")
        print(f"     ROE = {jo(y['profit']['amount'])} ÷ {jo(y['avg_equity'])} = {y['roe']:.2f}%")
    roe_list = " + ".join(f"{y['roe']:.2f}" for y in r["years"])
    print(f"  3년 평균 = ({roe_list}) ÷ 3 = {r['average']:.2f}%\n")

    print(f"3) TTM PER  (시가총액: {cap['file']}, {cap['date']} 기준)")
    for s in cap["shares"]:
        print(f"  {s['name']}({s['code']}): 종가 {s['close']:,}원, 시가총액 {s['market_cap']:,}원 ({jo(s['market_cap'])})")
    for m in cap["missing"]:
        print(f"  경고: {m} 시가총액이 비어 있어 합계에서 뺐습니다.")
    parts = " + ".join(jo(s["market_cap"]) for s in cap["shares"])
    print(f"  시가총액 합계 = {parts} = {jo(cap['market_cap'])}")
    if result["per"] is None:
        print("  TTM 지배주주 순이익이 0 이하라 PER을 계산하지 않습니다.")
    else:
        print(f"  TTM PER = {jo(cap['market_cap'])} ÷ {jo(t['ttm'])} = {result['per']:.2f}배")
    print(f"  (참고: 같은 파일의 KRX PER = {cap['krx_per']}배, 직전 사업연도 확정실적 기준)")


if __name__ == "__main__":
    try:
        main(sys.argv[1] if len(sys.argv) > 1 else "005930")
    except DartError as e:
        sys.exit(f"계산 실패: {e}")
