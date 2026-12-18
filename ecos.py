"""한국은행 ECOS Open API로 소비자물가지수(CPI)와 기준금리를 받아 macro.csv로 저장한다.

  .venv/bin/python ecos.py

순서
  1. StatisticTableList로 통계표 코드(901Y009, 722Y001)가 기대한 통계표가 맞는지 확인
  2. StatisticItemList에서 항목 이름("총지수", "한국은행 기준금리")으로 월별(M) 항목 코드를 찾음
  3. StatisticSearch로 월별 값을 받아 macro.csv(날짜, cpi, cpi_yoy, base_rate)로 저장

ECOS 응답은 ecos_cache/에 gzip JSON으로 저장해서 재실행 때 다시 씀
(통계 값은 매달 갱신되므로 1일, 통계표·항목 목록은 30일 동안).
"""

import csv
import gzip
import hashlib
import json
import os
import sys
import time
from datetime import date

import requests
from dotenv import load_dotenv

BASE_URL = "https://ecos.bok.or.kr/api"
START_MONTH = "201501"        # macro.csv 첫 달
PAGE_SIZE = 1000              # 한 번에 받을 행 수
OUTPUT = "macro.csv"
SHOW_LAST = 12                # 화면에 보여줄 최근 개월 수

CACHE_DIR = "ecos_cache"
DATA_TTL = 24 * 60 * 60       # 통계 값 캐시: 1일
META_TTL = 30 * 24 * 60 * 60  # 통계표·항목 목록 캐시: 30일
REQUEST_DELAY = 0.1
MAX_TRIES = 3

# 받을 통계: 통계표 코드, 통계표 이름에 들어 있어야 할 말, 항목 이름
SERIES = {
    "cpi": {"stat_code": "901Y009", "table_word": "소비자물가지수", "item_name": "총지수"},
    "base_rate": {"stat_code": "722Y001", "table_word": "기준금리", "item_name": "한국은행 기준금리"},
}

HEADER = ["날짜", "cpi", "cpi_yoy", "base_rate"]


class EcosError(Exception):
    """ECOS 호출이나 응답 확인이 실패했을 때."""


def get_api_key():
    load_dotenv()
    key = os.getenv("ECOS_API_KEY")
    if not key:
        raise EcosError(".env에 ECOS_API_KEY가 없습니다.")
    return key


# ---------- 캐시 ----------

def cache_path(service, parts):
    """요청 내용(서비스 + 인자)으로 캐시 파일 이름을 만든다. API 키는 이름에 넣지 않는다."""
    name = "_".join([service, *parts])
    if len(name) > 80:
        name = service + "_" + hashlib.sha1(name.encode()).hexdigest()[:16]
    return os.path.join(CACHE_DIR, name + ".json.gz")


def read_cache(path, ttl):
    if not os.path.exists(path) or time.time() - os.path.getmtime(path) > ttl:
        return None
    with gzip.open(path, "rt", encoding="utf-8") as f:
        return json.load(f)


def write_cache(path, data):
    os.makedirs(CACHE_DIR, exist_ok=True)
    tmp = path + ".tmp"
    with gzip.open(tmp, "wt", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)
    os.replace(tmp, path)   # 다 쓴 뒤에 바꿔치기: 중간에 끊겨도 깨진 캐시가 남지 않음


# ---------- 호출 ----------

def call_ecos(service, parts, ttl):
    """ECOS API 한 번 호출. 결과 본문(dict)을 돌려준다.

    URL 모양: {BASE_URL}/{서비스}/{키}/json/kr/{시작}/{끝}/{인자...}
    """
    path = cache_path(service, parts)
    cached = read_cache(path, ttl)
    if cached is not None:
        return cached

    key = get_api_key()
    url = "/".join([BASE_URL, service, key, "json", "kr", *parts])
    for attempt in range(1, MAX_TRIES + 1):
        try:
            time.sleep(REQUEST_DELAY)
            response = requests.get(url, timeout=30)
            response.raise_for_status()
            data = response.json()
            break
        except (requests.RequestException, ValueError) as e:
            # 오류 메시지에 URL(=API 키)이 들어갈 수 있어서 키를 가린다
            message = str(e).replace(key, "***")
            if attempt == MAX_TRIES:
                raise EcosError(f"{service} 호출 실패: {message}") from None
            time.sleep(attempt)

    if service in data:
        write_cache(path, data[service])
        return data[service]

    # 실패하면 {"RESULT": {"CODE": "INFO-200", "MESSAGE": "해당하는 데이터가 없습니다."}} 모양
    result = data.get("RESULT", {})
    raise EcosError(f"{service} {'/'.join(parts)}: {result.get('CODE')} {result.get('MESSAGE')}")


def fetch_all(service, args, ttl):
    """페이지를 넘기며 row를 모두 모은다."""
    rows, start = [], 1
    while True:
        body = call_ecos(service, [str(start), str(start + PAGE_SIZE - 1), *args], ttl)
        rows.extend(body.get("row", []))
        total = int(body.get("list_total_count", 0))
        start += PAGE_SIZE
        if start > total:
            return rows


# ---------- 코드 확인 ----------

def check_table(stat_code, table_word):
    """StatisticTableList로 통계표 코드가 기대한 통계표인지 확인한다."""
    rows = fetch_all("StatisticTableList", [stat_code], META_TTL)
    tables = [r for r in rows if r.get("STAT_CODE") == stat_code]
    if not tables:
        raise EcosError(f"통계표 {stat_code}가 StatisticTableList에 없습니다.")
    table = tables[0]
    if table_word not in table["STAT_NAME"]:
        raise EcosError(f"통계표 {stat_code}는 '{table['STAT_NAME']}'입니다 ('{table_word}' 아님).")
    if table.get("SRCH_YN") != "Y":
        raise EcosError(f"통계표 {stat_code}는 조회할 수 없는 통계표입니다.")
    return table


def find_item(stat_code, item_name, cycle="M"):
    """StatisticItemList에서 항목 이름과 주기로 항목 코드를 찾는다."""
    rows = fetch_all("StatisticItemList", [stat_code], META_TTL)
    found = [r for r in rows if r["ITEM_NAME"] == item_name and r["CYCLE"] == cycle]
    if len(found) != 1:
        raise EcosError(f"{stat_code}에서 '{item_name}'({cycle}) 항목을 {len(found)}개 찾았습니다.")
    return found[0]


def resolve_series():
    """SERIES마다 통계표를 확인하고 항목 코드를 찾아서 붙인다."""
    resolved = {}
    print("통계표·항목 코드 확인")
    for column, spec in SERIES.items():
        table = check_table(spec["stat_code"], spec["table_word"])
        item = find_item(spec["stat_code"], spec["item_name"])
        resolved[column] = {**spec, "item_code": item["ITEM_CODE"], "unit": item["UNIT_NAME"],
                            "end": item["END_TIME"]}
        print(f"  {column:<9} {spec['stat_code']} {table['STAT_NAME']}"
              f" → 항목 {item['ITEM_CODE']} '{item['ITEM_NAME']}'"
              f" (월별 {item['START_TIME']}~{item['END_TIME']}, 단위 {item['UNIT_NAME']})")
    return resolved


# ---------- 데이터 ----------

def shift_month(yyyymm, months):
    year, month = int(yyyymm[:4]), int(yyyymm[4:])
    index = year * 12 + (month - 1) + months
    return f"{index // 12:04d}{index % 12 + 1:02d}"


def fetch_monthly(series, start, end):
    """월별 값을 {YYYYMM: float}로 돌려준다."""
    args = [series["stat_code"], "M", start, end, series["item_code"]]
    rows = fetch_all("StatisticSearch", args, DATA_TTL)
    values = {}
    for r in rows:
        if r["ITEM_CODE1"] != series["item_code"]:
            continue
        if r["DATA_VALUE"] not in ("", None):
            values[r["TIME"]] = float(r["DATA_VALUE"])
    return values


def yoy(values, month):
    """전년 동월 대비 상승률(%). 작년 같은 달 값이 없으면 None."""
    now, before = values.get(month), values.get(shift_month(month, -12))
    if now is None or before is None:
        return None
    return round((now / before - 1) * 100, 2)


def build_rows(cpi, base_rate):
    months = sorted(m for m in set(cpi) | set(base_rate) if m >= START_MONTH)
    rows = []
    for m in months:
        rows.append({
            "날짜": f"{m[:4]}-{m[4:]}",
            "cpi": cpi.get(m),
            "cpi_yoy": yoy(cpi, m),
            "base_rate": base_rate.get(m),
        })
    return rows


def save_csv(rows, path=OUTPUT):
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=HEADER)
        writer.writeheader()
        for row in rows:
            writer.writerow({k: "" if v is None else v for k, v in row.items()})


def show(v, digits):
    return "-" if v is None else f"{v:.{digits}f}"


def main():
    series = resolve_series()
    end = date.today().strftime("%Y%m")
    # cpi_yoy를 2015년 1월부터 계산하려면 2014년 값도 필요하다
    cpi = fetch_monthly(series["cpi"], shift_month(START_MONTH, -12), end)
    base_rate = fetch_monthly(series["base_rate"], START_MONTH, end)

    rows = build_rows(cpi, base_rate)
    save_csv(rows)
    print(f"\n{OUTPUT} 저장: {len(rows)}개월 ({rows[0]['날짜']} ~ {rows[-1]['날짜']})")
    print(f"  cpi: 소비자물가지수 총지수({series['cpi']['unit']}), "
          f"cpi_yoy: 전년 동월 대비(%), base_rate: 월말 기준금리(%)")

    print(f"\n최근 {SHOW_LAST}개월")
    print(f"{'날짜':<8} {'cpi':>8} {'cpi_yoy':>8} {'base_rate':>10}")
    for row in rows[-SHOW_LAST:]:
        print(f"{row['날짜']:<9} {show(row['cpi'], 2):>8} {show(row['cpi_yoy'], 2):>8}"
              f" {show(row['base_rate'], 2):>10}")


if __name__ == "__main__":
    try:
        main()
    except EcosError as e:
        sys.exit(f"실패: {e}")
