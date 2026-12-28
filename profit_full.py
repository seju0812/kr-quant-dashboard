"""총이익 ÷ 자산총계: 2015~2024 사업연도 전체 재무 자료 (PROFIT_PLAN.md 5·13·14·15절). DART만 쓴다. 주가는 읽지 않는다.

  caffeinate -i python profit_full.py --fetch   공시 목록과 필요한 원문 받기 (하나씩, 1초 간격, 이어받기, 하루 DAY_LIMIT번)
  python profit_full.py --plan                  남은 요청 수
  python profit_full.py --build                 칸마다 계산해 profit_full.csv에 저장하고 연도별 표 출력

숫자는 금융감독원 일괄 파일(profit_cache/bulk)에서 가져온다. 그해 사업보고서에 기재정정이 있거나 별도만 있으면 처음 낸 원문을 읽는다.
일괄 파일에 없는 회사는 원문의 회사 이름과 재무상태표로 금융업·스팩 등을 가려낸다.
조회에 실패하면 아무것도 저장하지 않는다. DART가 "없음"이라고 답한 것(013, 014)만 없음으로 적는다.
"""
import argparse
import collections
import csv
import datetime as dt
import glob
import gzip
import html
import io
import json
import os
import re
import shutil
import sys
import zipfile
from concurrent.futures import ProcessPoolExecutor

import profit_data as p
import report_change as rc

YEARS = range(2015, 2025)
FULL = os.path.join(p.CACHE, "full")
COUNT = os.path.join(FULL, "requests.json")          # {날짜(KST): 요청 수}
DAY_LIMIT = 15_000
MIN_FREE_GB = 10
MAX_BAD = 3                                          # 이어서 이만큼 실패하면 멈춤
LIST_END = "20261227"
OUT = os.path.join(p.HERE, "profit_full.csv")
KST = dt.timezone(dt.timedelta(hours=9))
CORRECTED = "기재정정"


class Stop(Exception):
    """더 받지 않고 멈춘다. 다시 실행하면 이어받는다."""


def write_atomic(path, data):
    with open(path + ".tmp", "wb") as w:
        w.write(data)
    os.replace(path + ".tmp", path)


def counted_get(url, **kw):
    """오늘 요청 수를 적고 DAY_LIMIT에 닿으면 멈춘다."""
    import requests
    today = dt.datetime.now(KST).strftime("%Y-%m-%d")
    counts = {}
    if os.path.exists(COUNT):
        with open(COUNT) as r:
            counts = json.load(r)
    if counts.get(today, 0) >= DAY_LIMIT:
        raise SystemExit(f"오늘 DART 요청 {counts[today]}번: 하루 상한 {DAY_LIMIT}번이라 멈춥니다. 내일 다시 실행하면 이어받습니다.")
    counts[today] = counts.get(today, 0) + 1
    write_atomic(COUNT, json.dumps(counts).encode())
    return requests.get(url, **kw)


def corps():
    with open(os.path.join(p.HERE, "corp_codes.csv"), encoding="utf-8-sig") as r:
        return {x["stock_code"]: x["corp_code"] for x in csv.DictReader(r)}


def listed(day):
    """{종목코드: 시장}. 저장된 그달 마지막 목록의 종목코드만 읽는다 (가격과 시가총액은 읽지 않음). 보통주만."""
    out = {}
    for market in ("KOSPI", "KOSDAQ"):
        path = sorted(glob.glob(os.path.join(p.HERE, "krx_cache", f"marketcap_{market}_{day}*.json.gz")))[-1]
        with gzip.open(path, "rt", encoding="utf-8") as r:
            out.update({c: market for c in json.load(r) if c.endswith("0")})
    return out


def year_cells(year):
    """그해 상장 보통주마다 {연도, 종목코드, 시장, 이름, 제외, fs, rows}. 일괄 파일에 없으면 fs는 ""."""
    rows, info = p.read_bulk(year)
    out = []
    for code, market in sorted(listed(f"{year + 1}03").items()):
        i = info.get(code)
        fs = "CFS" if (code, "CFS") in rows and any(r["sj_div"] == "BS" for r in rows[code, "CFS"]) else "OFS" if i else ""
        body = rows.get((code, fs), [])
        why = p.excluded(code, i["이름"], i["업종"], i["양식"], body) if i else "외국 회사" if code.startswith("9") else ""
        out.append({"연도": year, "종목코드": code, "시장": market, "이름": i["이름"] if i else "", "제외": why, "fs": fs,
                    "rows": [] if why else body})
    return out


def cells():
    with ProcessPoolExecutor(5) as ex:
        return [c for part in ex.map(year_cells, YEARS) for c in part]


# ---------- 저장된 것 찾기 ----------

def list_path(code):
    old = os.path.join(p.CACHE, f"list_{code}.json.gz")
    return old if os.path.exists(old) else os.path.join(FULL, f"list_{code}.json.gz")


def read_list(code):
    with gzip.open(list_path(code), "rt", encoding="utf-8") as r:
        return json.load(r).get("list", [])


def doc_path(code, year, no):
    """있는 원문의 경로, 없으면 None."""
    name = f"{code}_{year}_{no}.xml"
    for path in (os.path.join(FULL, name + ".gz"), os.path.join(p.CACHE, name), os.path.join(p.HERE, "report_cache", name)):
        if os.path.exists(path):
            return path
    return None


def missing_path(no):
    return os.path.join(FULL, f"missing_{no}.txt")


def read_doc(path):
    with (gzip.open if path.endswith(".gz") else open)(path, "rb") as r:
        return rc.decode(r.read())


def corrected(items, year):
    """그해 사업보고서의 기재정정이 목록에 있는가."""
    return any(re.match(rf"\[{CORRECTED}\]사업보고서\s*\({year}\.12\)", x["report_nm"].strip()) for x in items)


def need_doc(cell, items):
    """처음 낸 원문이 필요하면 그 공시 줄. 일괄 파일에 없거나, 정정이 있거나, 별도만 있을 때."""
    if cell["제외"]:
        return None
    if cell["fs"] == "CFS" and not corrected(items, cell["연도"]):
        return None
    return p.first_filing(items, cell["연도"])


# ---------- 받기 ----------

def get_list(f, corp):
    """공시 목록 JSON 바이트. DART가 정상(000)이나 없음(013)으로 답했을 때만 돌려준다."""
    body = f.get("list.json", corp_code=corp, bgn_de="20160101", end_de=LIST_END, pblntf_detail_ty="A001",
                 last_reprt_at="N", page_count=100)
    data = json.loads(body)
    check_status(data.get("status"))
    if data["status"] not in ("000", "013"):
        raise rc.FetchError(f"상태 {data['status']}")
    if int(data.get("total_page", 1)) > 1:
        raise rc.FetchError("공시가 100건이 넘음")
    return gzip.compress(json.dumps(data, ensure_ascii=False).encode("utf-8"))


def check_status(status):
    if status in ("010", "011", "012", "020", "021", "901"):       # 키, 접근 권한, 한도 문제는 계속해도 모두 실패한다
        raise Stop(f"DART 상태 {status}")


def get_doc(f, no):
    """(원문 gzip 바이트, ""), 또는 DART가 파일이 없다고 답하면 (None, 상태)."""
    body = f.get("document.xml", rcept_no=no)
    if body.startswith(b"PK"):
        with zipfile.ZipFile(io.BytesIO(body)) as zf:
            names = [n for n in zf.namelist() if n.split("/")[-1] == no + ".xml"]      # 옛 보고서는 '/접수번호.xml'로 들어 있기도 하다
            if len(names) != 1:
                raise rc.FetchError(f"zip 안에 본문이 {len(names)}개")
            return gzip.compress(zf.read(names[0])), ""
    m = re.search(rb"<status>(\d{3})</status>", body)
    status = m.group(1).decode() if m else "모름"
    check_status(status)
    if status in ("013", "014"):
        return None, status
    raise rc.FetchError(f"원문이 zip이 아님 (상태 {status})")


def run_queue(items, work, label):
    """하나씩 처리한다. 실패한 것은 저장하지 않고 넘어가되, 이어서 MAX_BAD번 실패하면 멈춘다. 실패 수를 돌려준다."""
    bad = failed = 0
    for n, item in enumerate(items, 1):
        try:
            work(item)
            bad = 0
        except (rc.FetchError, ValueError, KeyError, zipfile.BadZipFile) as e:
            bad += 1
            failed += 1
            print(f"  실패 {item[0]} {label}: {e if isinstance(e, rc.FetchError) else type(e).__name__}", flush=True)
            if bad >= MAX_BAD:
                raise Stop(f"이어서 {MAX_BAD}번 실패")
        if n % 500 == 0:
            print(f"  {label} {n}/{len(items)} {dt.datetime.now(KST):%H:%M}", flush=True)
    return failed


def todo(all_cells):
    """(받을 목록 [종목코드], 받을 원문 [(종목코드, 연도, 접수번호)]). 원문은 목록이 있는 회사만 알 수 있다."""
    codes = sorted({c["종목코드"] for c in all_cells if not c["제외"]})
    lists = [(c,) for c in codes if not os.path.exists(list_path(c))]
    docs = []
    have = {c: read_list(c) for c in codes if os.path.exists(list_path(c))}
    for c in all_cells:
        row = need_doc(c, have.get(c["종목코드"], []))
        if row and not doc_path(c["종목코드"], c["연도"], row["rcept_no"]) and not os.path.exists(missing_path(row["rcept_no"])):
            docs.append((c["종목코드"], c["연도"], row["rcept_no"]))
    return lists, docs


def fetch():
    os.makedirs(FULL, exist_ok=True)
    free = shutil.disk_usage(p.HERE).free / 1e9
    if free < MIN_FREE_GB:
        raise Stop(f"디스크 여유 {free:.0f}GB: {MIN_FREE_GB}GB보다 적음")
    all_cells, corp = cells(), corps()
    f = rc.Fetcher(rc.load_key(), get=counted_get)
    lists, _ = todo(all_cells)
    print(f"디스크 여유 {free:.0f}GB, 받을 목록 {len(lists)}개", flush=True)
    failed = run_queue(lists, lambda x: write_atomic(os.path.join(FULL, f"list_{x[0]}.json.gz"), get_list(f, corp[x[0]])), "목록")
    _, docs = todo(all_cells)
    print(f"받을 원문 {len(docs)}개", flush=True)

    def one(x):
        body, status = get_doc(f, x[2])
        if body is None:
            write_atomic(missing_path(x[2]), f"DART 상태 {status}\n".encode())
        else:
            write_atomic(os.path.join(FULL, f"{x[0]}_{x[1]}_{x[2]}.xml.gz"), body)
    failed += run_queue(docs, one, "원문")
    lists, docs = todo(all_cells)
    print(f"끝. 이번 요청 {f.count}번, 실패 {failed}, 남은 목록 {len(lists)}, 남은 원문 {len(docs)}", flush=True)
    return len(lists) + len(docs)


# ---------- 계산 ----------

def document_info(xml, blocks):
    """원문의 (회사 이름, 재무상태표 계정 줄들). 일괄 파일에 없는 회사를 가려낼 때 쓴다."""
    m = re.search(r"<COMPANY-NAME[^>]*>([^<]*)", xml)
    rows = [{"sj_div": "BS", "account_nm": b["cells"][0]} for b in blocks
            if "table" in b and b["path"] and b["cells"] and b["cells"][0] and p.SECTION.fullmatch(re.sub(r"\s", "", b["path"][-1]))]
    return rc.clean(m.group(1)) if m else "", rows if any(p.plain(r["account_nm"]) in p.ASSETS for r in rows) else []


SHIP = re.compile(r"선박투자회사")
BLANK_CHECK = re.compile(r"기업인수목적|스팩(?:\(주\))?$")          # "아인스팩씨엔에스" 같은 일반 회사는 걸리지 않게
MERGED = re.compile(r"합병\s*등기일?[^가-힣]{0,12}(20\d\d)|(20\d\d)\s*[년.\-/]\s*\d{1,2}\s*[월.\-/]\s*\d{1,2}\s*일?[^.가-힣]{0,5}합병\s*등기")


def vehicle(name):
    """정식 회사 이름으로 본 투자 상품의 종류. 아니면 "" (PROFIT_PLAN.md 5-10절)."""
    return "선박투자회사" if SHIP.search(name) else "스팩" if BLANK_CHECK.search(name) else "리츠·투자회사" if p.REIT.search(name) else ""


def no_sales(rows):
    """일괄 파일의 손익계산서는 있는데 매출(영업수익)이 없거나 0인가."""
    pl = [r for r in rows if r["sj_div"] != "BS"]
    sales = [r for r in pl if re.match(r"(매출액?|영업수익|수익)(\(|$)", re.sub(r"^[^가-힣]+|\s", "", r["account_nm"]))]
    return bool(pl) and not any(re.search("[1-9]", r["thstrm_amount"] or "") for r in sales)


def still_spac(xml, year, rows):
    """결산일에 아직 스팩이었나: 매출이 없고, 원문에 기업인수목적이 나오고, 합병등기일이 다음 해."""
    if not xml or not no_sales(rows):
        return False
    text = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", xml)).replace("&cr;", " "))
    return "기업인수목적" in text and any(str(year + 1) in m for m in MERGED.findall(text))


def build_cell(cell):
    code, year = cell["종목코드"], cell["연도"]
    out = {"연도": year, "종목코드": code, "시장": cell["시장"], "이름": cell["이름"], "제외": cell["제외"], "정정": "", "구분": "", "자료": "",
           "상태": "", "이유": "", "설명": "", "총이익": "", "자산총계": "", "점수": "", "접수번호": "", "접수일": ""}
    if cell["제외"]:
        return out
    items = read_list(code)
    first = p.first_filing(items, year)
    fixed = corrected(items, year)
    out["정정"] = "정정" if fixed else ""
    if first:
        out.update({"접수번호": first["rcept_no"], "접수일": first["rcept_dt"]})
        out["제외"] = vehicle(first["corp_name"])
        if out["제외"]:
            out["이름"] = out["이름"] or first["corp_name"]
            return out
    path = first and need_doc(cell, items) and doc_path(code, year, first["rcept_no"])
    broken = ""
    try:
        xml = read_doc(path) if path else None
    except ValueError:                               # 깨진 글자가 있는 원문은 읽지 않는다 (rc.decode)
        xml, broken = None, ", 원문 글자가 깨짐"
    if still_spac(xml, year, cell["rows"]):
        out["제외"] = "결산일에 아직 스팩"
        return out
    blocks = rc.parse(xml) if xml else None
    if not cell["fs"]:
        if not any(re.search(rf"사업보고서\s*\({year}\.12\)", x["report_nm"]) for x in items):
            out["제외"] = "12월 결산 사업보고서 없음"
            return out
        if blocks:
            out["이름"], bs = document_info(xml, blocks)
            out["제외"] = p.excluded(code, out["이름"], "", "", bs)
            if out["제외"]:
                return out
        out.update({"상태": p.UNKNOWN, "이유": p.NO_API, "설명": "일괄 파일에 없음" + ("" if blocks else ", 원문도 확인 못 함") + broken})
        return out
    no = first and first["rcept_no"]
    s, kind, source = p.score(cell["rows"], cell["fs"], "정정본" if fixed or not first else no, no, blocks)
    out.update({"구분": kind, "자료": "일괄 파일" if source == "API" else source, "상태": s["상태"], "이유": s.get("이유", ""),
                "설명": s.get("방법") or s.get("설명", "") + broken})
    if s["상태"] == "찾음":
        out.update({"총이익": s["총이익"], "자산총계": s["자산"], "점수": f"{s['총이익'] / s['자산']:.6f}"})
    return out


def build():
    all_cells = cells()
    lists, docs = todo(all_cells)
    if lists or docs:
        raise Stop(f"아직 받지 못한 것이 있음: 목록 {len(lists)}, 원문 {len(docs)}")
    with ProcessPoolExecutor(6) as ex:
        out = list(ex.map(build_cell, all_cells, chunksize=100))
    now = listed(p.NOW)
    for r in out:
        r["상장폐지"] = "" if r["종목코드"] in now else "폐지"
    with open(OUT, "w", newline="", encoding="utf-8-sig") as w:
        c = csv.DictWriter(w, list(out[0]))
        c.writeheader()
        c.writerows(out)
    table(out)


def table(out):
    for y in YEARS:
        rows = [r for r in out if r["연도"] == y]
        t = [r for r in rows if not r["제외"]]
        ok = [r for r in t if r["상태"] == "찾음"]
        print(y, "상장", len(rows), "대상", len(t), "점수", len(ok), dict(collections.Counter(r["이유"] for r in t if r["상태"] != "찾음")),
              "폐지", sum(bool(r["상장폐지"]) for r in t), "원문에서", sum(r["자료"] == "처음 낸 원문" for r in ok),
              "정정 때문에 확인 불가", sum(lost_by_correction(r) for r in t), "제외", dict(collections.Counter(r["제외"] for r in rows if r["제외"])))


def lost_by_correction(r):
    """나중에 정정했다는 사실 때문에 확인 불가가 된 칸 (매출원가가 없는 회사와 일괄 파일에 없는 회사는 빼고)."""
    return not r["제외"] and r["정정"] == "정정" and r["상태"] == p.UNKNOWN and r["이유"] == p.OTHER


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    for a in ("fetch", "plan", "build"):
        ap.add_argument("--" + a, action="store_true")
    a = ap.parse_args()
    try:
        if a.fetch:
            sys.exit(1 if fetch() else 0)
        elif a.plan:
            x, y = todo(cells())
            print("남은 목록", len(x), "남은 원문 (목록이 있는 회사만)", len(y))
        elif a.build:
            build()
        else:
            ap.print_help()
    except (Stop, rc.FetchError) as e:
        sys.exit(f"멈춤: {e}")
