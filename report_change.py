"""사업보고서 두 해를 비교해 새로 생긴 위험을 찾는 추출 시험 (REPORT_CHANGE_PLAN.md).

  .venv/bin/python report_change.py --fetch     # 5곳의 2024·2025 사업보고서 받기 (DART만, 이미 있으면 안 받음)
  .venv/bin/python report_change.py             # 5곳 비교 결과 (받은 원문만 읽음, 접속 없음)
  .venv/bin/python report_change.py --check     # 티에이치엔 정답 확인
  .venv/bin/python report_change.py --full --code 019180   # 새 글·사라진 글 원문까지

  .venv/bin/python report_change.py --fetch-old # 처음 보는 5곳의 옛 보고서 (최대 20개), --old 로 비교

외화는 ECOS 기말 매매기준율(report_fx.py)로 바꾼다. 없는 통화는 확인 불가.
주가·수익률은 읽지도 계산하지도 않는다. 소송 금액은 청구액이고 예상 손실이 아니다.
"""
import argparse
import html
import io
import json
import math
import os
import re
import sys
import time
import zipfile
from collections import Counter

HERE = os.path.dirname(os.path.abspath(__file__))
CACHE = os.path.join(HERE, "report_cache")     # DART 원본. git에 올리지 않음
API = "https://opendart.fss.or.kr/api/"
PAUSE_SEC = 1.0      # 요청 사이 간격
MAX_FAILS = 3        # 연속 실패가 이 횟수면 멈춤

# 원문을 보기 전에 시장·크기·업종만으로 정함 (2026-12-28)
COMPANIES = {   # 종목코드: (DART 고유번호, 이름, 시장·크기, 업종)
    "019180": ("00118965", "티에이치엔", "코스피·작은 회사", "자동차 부품"),
    "047040": ("00124540", "대우건설", "코스피·큰 회사", "건설"),
    "005360": ("00121288", "모나미", "코스피·작은 회사", "문구"),
    "247540": ("01160363", "에코프로비엠", "코스닥·큰 회사", "이차전지 소재"),
    "052600": ("00244783", "한네트", "코스닥·작은 회사", "현금지급기 운영"),
}
ALIASES = {"대우건설": ("대우건설", "DAEWOO", "DNL", "DWNIGERIA")}   # 소송 표에 적힌 다른 이름
YEARS = (2024, 2025)   # 사업연도 (12월 결산)

# 처음 보는 회사와 옛 보고서 시험 (2026-12-28, 원문을 보기 전에 업종·크기·시장만으로 정함. 하나는 나중에 상장폐지된 회사)
OLD_COMPANIES = {
    "003490": ("00113526", "대한항공", "코스피·큰 회사", "항공"),
    "000220": ("00144818", "유유제약", "코스피·작은 회사", "제약"),
    "078340": ("00476498", "컴투스", "코스닥·큰 회사", "게임"),
    "043650": ("00256715", "국순당", "코스닥·작은 회사", "주류"),
    "084180": ("00243979", "수성웹툰", "코스닥·작은 회사, 2026년 상장폐지", "당시 업종은 원문에서 확인"),
}
OLD_PAIRS = ((2016, 2017), (2020, 2021))
MAX_OLD_REPORTS = 20
ALL_COMPANIES = {**COMPANIES, **OLD_COMPANIES}
UNKNOWN = "확인 불가"


# ---------- 받기 (DART만) ----------

class FetchError(Exception):
    """메시지에 주소·키를 넣지 않는다."""


class Fetcher:
    """하나씩, PAUSE_SEC 간격. 연속 MAX_FAILS번 실패하면 멈춘다."""

    def __init__(self, key, get=None, sleep=time.sleep):
        if get is None:
            import requests
            get = requests.get
        self.key, self._get, self._sleep = key, get, sleep
        self.fails = self.count = 0

    def get(self, name, **params):
        while True:
            if self.count:
                self._sleep(PAUSE_SEC)
            self.count += 1
            try:
                r = self._get(API + name, params={"crtfc_key": self.key, **params}, timeout=60)
                if r.status_code != 200:
                    raise FetchError(f"HTTP {r.status_code}")
                self.fails = 0
                return r.content
            except Exception as e:   # requests 예외 문구에는 주소(키 포함)가 들어가므로 종류만 남긴다
                why = str(e) if isinstance(e, FetchError) else type(e).__name__
                self.fails += 1
                print(f"  요청 실패 {self.fails}/{MAX_FAILS}: {name} ({why})")
                if self.fails >= MAX_FAILS:
                    raise FetchError(f"연속 {MAX_FAILS}번 실패해서 멈춥니다 ({why})") from None


def load_key():
    from dotenv import load_dotenv
    load_dotenv(os.path.join(HERE, ".env"))
    key = os.getenv("DART_API_KEY")
    if not key:
        sys.exit("DART_API_KEY가 없습니다. .env를 확인해주세요.")
    return key


def fetch_list(f, code, corp, name, start, end):
    path = os.path.join(CACHE, f"list_{code}.json")
    if os.path.exists(path):
        return
    body = f.get("list.json", corp_code=corp, bgn_de=start, end_de=end, pblntf_detail_ty="A001", last_reprt_at="N", page_count=100)
    data = json.loads(body)
    if data.get("status") != "000":
        raise FetchError(f"{name} 공시 목록: 상태 {data.get('status')}")
    with open(path, "wb") as w:
        w.write(body)


def fetch_report(f, code, year, row, name):
    """원문 하나. 이미 있으면 받지 않고 False."""
    out = os.path.join(CACHE, f"{code}_{year}_{row['rcept_no']}.xml")
    if os.path.exists(out):
        return False
    body = f.get("document.xml", rcept_no=row["rcept_no"])
    if not body.startswith(b"PK"):
        raise FetchError(f"{name} {year}: 원문이 zip이 아님")
    with zipfile.ZipFile(io.BytesIO(body)) as zf:
        with open(out, "wb") as w:   # 본문 파일만 (감사보고서 첨부는 이름에 _가 붙음)
            w.write(zf.read(row["rcept_no"] + ".xml"))
    print(f"  받음: {name} {year} {row['report_nm'].strip()} 접수 {row['rcept_dt']}")
    return True


def fetch_all():
    os.makedirs(CACHE, exist_ok=True)
    f = Fetcher(load_key())
    for code, (corp, name, _, _) in COMPANIES.items():
        fetch_list(f, code, corp, name, f"{YEARS[0] + 1}0101", f"{YEARS[-1] + 1}1227")
        for year in YEARS:
            for row in filings(code, year):
                fetch_report(f, code, year, row, name)
    print(f"DART 요청 {f.count}번")


def fetch_old():
    """옛 보고서: 해마다 처음 낸 보고서 하나씩 (정정은 받지 않음), 모두 MAX_OLD_REPORTS개까지."""
    os.makedirs(CACHE, exist_ok=True)
    f, n = Fetcher(load_key()), 0
    for code, (corp, name, _, _) in OLD_COMPANIES.items():
        fetch_list(f, code, corp, name, "20170101", "20221231")
        for year in (y for pair in OLD_PAIRS for y in pair):
            rows = filings(code, year)
            if not rows:
                print(f"  없음: {name} {year}")
                continue
            if n >= MAX_OLD_REPORTS:
                raise FetchError(f"{MAX_OLD_REPORTS}개를 넘어서 멈춥니다")
            n += 1
            fetch_report(f, code, year, rows[0], name)
    print(f"DART 요청 {f.count}번, 보고서 {n}개")


def filings(code, year):
    """그 사업연도 사업보고서 접수 목록 (정정 포함, 접수일 순)."""
    with open(os.path.join(CACHE, f"list_{code}.json"), encoding="utf-8") as r:
        rows = json.load(r)["list"]
    return sorted((x for x in rows if f"({year}.12)" in x["report_nm"]), key=lambda x: x["rcept_no"])


# ---------- 원문 → 블록 ----------

TOKEN = re.compile(r"<(/?)([A-Za-z][\w-]*)([^>]*)>")
CELL = {"TD", "TH", "TE", "TU"}


def clean(text):
    return re.sub(r"\s+", " ", html.unescape(text).replace("\x1f", "").replace("\u3000", " ").replace("\xa0", " ")).strip()


def parse(xml):
    """DART 원문을 순서대로 읽어 블록 목록으로 만든다.
    문단: {"path": 목차, "text": 글}   표의 한 줄: {"path", "table": 표 번호, "head": 제목 줄인가, "cells": [...], "codes": [...]}"""
    blocks, path, buf = [], [], []
    depth_cell = 0
    table = no = 0
    row = codes = spans = None
    head = in_title = False
    pos = 0
    for m in TOKEN.finditer(xml):
        if m.start() > pos:
            buf.append(xml[pos:m.start()])
        pos = m.end()
        close, tag = m.group(1), m.group(2).upper()
        if tag.startswith("SECTION-"):
            level = int(tag[8:])
            path = path[:level - 1]
            if not close:
                path = path + [""] * (level - len(path))
            buf = []
        elif tag == "TITLE":
            if close:
                t = clean("".join(buf).replace("\x1f", ""))
                if path:
                    path = path[:-1] + [t]
                blocks.append({"path": tuple(path), "text": t, "title": True})
            buf = []
        elif tag == "TABLE":
            if not close:
                no += 1
                table = no
            buf = []
        elif tag == "THEAD":
            head = not close
        elif tag == "TR":
            if close and row is not None:
                if row:
                    blocks.append({"path": tuple(path), "table": table, "head": head, "cells": row, "codes": codes,
                                   "spans": spans})
                row = None
            elif not close:
                row, codes, spans = [], [], []
            buf = []
        elif tag in CELL:
            if close:
                if row is not None:
                    row.append(clean(" ".join(buf)))
                depth_cell = 0
            else:
                depth_cell = 1
                if row is not None:
                    c = re.search(r'ACODE="([^"]+)"', m.group(3))
                    codes.append(c.group(1) if c else "")
                    spans.append(tuple(int(x.group(1)) if (x := re.search(w + r'="(\d+)"', m.group(3))) else 1
                                       for w in ("COLSPAN", "ROWSPAN")))
            buf = []
        elif tag == "P" and not depth_cell:
            parts = [""]     # 한 문단에 앞 주석의 끝 문장과 '33. 특수관계자 거래'가 같이 들어 있는 경우 나눈다
            for piece in "".join(buf).split("\x1f"):
                if re.match(r"\s*\d{1,2}\. ?[^\d\s]", piece) and parts[-1].strip():
                    parts.append("")
                parts[-1] += piece
            for t in map(clean, parts):
                if t:
                    blocks.append({"path": tuple(path), "text": t})
            buf = []
        elif depth_cell:
            buf.append(" ")
        elif tag == "SPAN" and close:
            buf.append("\x1f")
    return annotate(blocks)




UNIT_WORDS = (("조원", 10**12), ("억원", 10**8), ("백만원", 10**6), ("천원", 1000), ("원", 1))
CURRENCIES = "USD|CNY|BRL|EUR|JPY|HUF|CAD|GBP|VND|INR|PHP|MXN|THB|PLN|RMB|IQD|NGN|KWD|QAR"
UNIT_RE = re.compile(r"\(?\s*(?:원화)?단위\s*[:;]?\s*([^)]*)\)?")


def expand(rows):
    """COLSPAN·ROWSPAN을 펼쳐 모든 줄의 칸 위치를 맞춘다. 펼친 칸에는 같은 글을 넣는다."""
    carry = {}   # 칸 위치: [남은 줄 수, 글]
    for r in rows:
        out, col = [], 0
        cells = iter(zip(r["cells"], r["spans"]))
        nxt = next(cells, None)
        while nxt is not None or any(c >= col for c in carry):
            if col in carry:
                out.append(carry[col][1])
                carry[col][0] -= 1
                if not carry[col][0]:
                    del carry[col]
                col += 1
            elif nxt is not None:
                text, (cs, rs) = nxt
                for _ in range(cs):
                    out.append(text)
                    if rs > 1:
                        carry[col] = [rs - 1, text]
                    col += 1
                nxt = next(cells, None)
            else:
                out.append("")
                col += 1
        r["grid"] = out


def annotate(blocks):
    """표마다 칸을 펼치고, 각 줄에 단위(unit)와 당기/전기(period)를 붙인다.
    XBRL식 주석은 '당기 | (단위 : 원)' 한 줄짜리 표 뒤에 본표가 온다."""
    tables = {}
    for b in blocks:
        if "table" in b:
            tables.setdefault(b["table"], []).append(b)
    for rows in tables.values():
        expand(rows)
    unit = period = None
    path = None
    for b in blocks:
        if b["path"] != path:
            path, unit, period = b["path"], None, None
        texts = b["cells"] if "table" in b else [b["text"]]
        for t in texts:
            if len(t) < 60 and (m := UNIT_RE.search(t)):
                unit = m.group(1)
        small = "table" in b and len(tables[b["table"]]) <= 3
        first = next((t for t in texts if t), "").replace(" ", "")
        if small and first in ("당기", "당기말", "전기", "전기말"):
            period = first[:2]
        elif "table" not in b or (len(tables[b["table"]]) == 1 and sum(map(bool, texts)) == 1) \
                or (small and first.endswith("공시")):
            period = None      # 문단이나 한 칸짜리 설명 줄이 나오면 새 표 묶음
        b["unit"], b["period"] = unit, period
    return blocks


def money(text, unit=None):
    """칸 하나의 금액 → (통화, 금액). '-'는 (KRW, 0). 숫자가 아니면 None."""
    t = text.strip()
    if t in ("-", "–", "—"):
        return ("KRW", 0)
    m = re.fullmatch(rf"({CURRENCIES})?\s*\(?(-?[\d,]+(?:\.\d+)?)\)?", t)
    if not m or not re.search(r"\d", t):
        return None
    v = float(m.group(2).replace(",", ""))
    if m.group(1):
        return (m.group(1).replace("RMB", "CNY"), v)
    for word, mult in UNIT_WORDS:
        if word in (unit or "").replace(" ", ""):
            return ("KRW", v * mult)
    return None    # 단위를 모르면 금액으로 쓰지 않는다


PROSE_MONEY = re.compile(rf"(?:({CURRENCIES})\s*([\d,]+(?:\.\d+)?)(\s*백만|\s*천)?)|(?:([\d,]+(?:\.\d+)?)\s*(조|억|백만|천)?\s*원)")


def prose_money(sentence):
    """글 속 금액. '전기말: 310억원'처럼 전기 금액은 뺀다."""
    out = []
    for m in PROSE_MONEY.finditer(sentence):
        if re.search(r"전기(말)?\s*[:;]?\s*(\d+건,?\s*)?$", sentence[:m.start()]):
            continue
        if m.group(1):
            mult = {"백만": 10**6, "천": 1000}.get((m.group(3) or "").strip(), 1)
            out.append((m.group(1).replace("RMB", "CNY"), float(m.group(2).replace(",", "")) * mult))
        else:
            mult = {"조": 10**12, "억": 10**8, "백만": 10**6, "천": 1000}.get(m.group(5), 1)
            digits = m.group(4).replace(",", "")
            if digits:
                out.append(("KRW", float(digits) * mult))
    return out


# ---------- 항목 분리 ----------

ITEMS = ("소송·우발부채", "위험 관리", "임원 변경", "경영진단")
NOTE_HEAD = re.compile(r"^(?:주석\s*)?(\d{1,2})(?:[-.]\d{1,2})?\.?\s*([^\d\s].*)$")


def section(blocks, *words):
    """목차 제목(마지막 또는 중간 단계)에 words가 모두 들어간 부분."""
    return [b for b in blocks if any(all(w in t for w in words) for t in b["path"])]


def notes(blocks):
    """(주석 블록, 연결인가). 연결 주석이 있으면 연결, 없거나 '해당사항 없음'이면 별도.
    XBRL식 보고서는 주석 하나하나가 '3. 연결재무제표 주석'과 같은 단계의 제목이라, 제목 순서로 구간을 자른다."""
    con, sep, now = [], [], None
    for b in blocks:
        if b.get("title"):
            t = b["text"]
            if re.match(r"^\d+\. 연결재무제표 주석", t):
                now = con
            elif re.match(r"^\d+\. 재무제표 주석", t):
                now = sep
            elif re.match(r"^\d+\. (재무제표|배당에 관한)", t) or re.match(r"^[IVX]+\. ", t):
                now = None
        if now is not None:
            now.append(b)
    return (con, True) if len(con) > 20 else (sep, False)


def note(blocks, words):
    """주석에서 제목에 words 중 하나가 들어간 주석. 제목이 목차에 있는 형식과, 본문 문단 '32. 우발상황…'인 형식 둘 다 찾는다.
    못 찾으면 None."""
    body, _ = notes(blocks)
    found = [b for b in body if any(any(w in t for w in words) and NOTE_HEAD.match(t) and "재무제표 주석" not in t
                                    for t in b["path"])]
    if found:
        return found
    out, on, cur = [], False, 0
    for b in body:
        t = b.get("text", "")
        m = re.match(r"^(\d{1,2})\.\s*([^\d\s].*)$", t)
        if m and cur <= int(m.group(1)) <= cur + 3:   # 주석 번호는 차례로 커진다 (본문 속 '1. …' 목록과 구분)
            new = int(m.group(1))
            if new > cur:
                cur = new
                on = any(w in m.group(2)[:30] for w in words)
        if on:
            out.append(b)
    return out or None


def item_blocks(blocks):
    """항목별 (본문 블록 목록 또는 None, 찾은 곳 이름들)."""
    out = {}
    legal = section(blocks, "우발부채 등에 관한 사항")
    legal_note = note(blocks, ("우발",))
    out["소송·우발부채"] = {"본문": legal or None, "주석": legal_note}
    out["위험 관리"] = {"본문": section(blocks, "위험관리 및 파생거래") or None, "주석": note(blocks, ("재무위험관리", "금융위험관리"))}
    out["임원 변경"] = {"본문": section(blocks, "임원 및 직원 등의 현황") or None}
    out["경영진단"] = {"본문": section(blocks, "이사의 경영진단") or None}
    return out


# ---------- 글 비교 ----------

SPLIT = re.compile(r"(?<=[다음함임됨])\.\s*|(?=\(\d{1,2}\)\s?[^\d])|(?=[①-⑳])|(?<=\s)(?=[가-하]\.\s)|(?<=\s)(?=\d{1,2}\.\s?[^\d\s])")
NEW_SIM = 0.5     # 작년 모든 문장과 이보다 덜 닮으면 새 글
MIN_LEN = 15


def sentences(blocks):
    """글 문장 목록 (전기 표 제외, 중복 제거). 표 안의 긴 글(XBRL 주석)도 글로 본다."""
    seen, out = set(), []
    for b in blocks or []:
        if b.get("title") or b.get("period") == "전기":
            continue
        for t in ([b["text"]] if "text" in b else [c for c in b["cells"] if len(c) >= 40]):
            for s in SPLIT.split(t):
                s = (s or "").strip()
                k = mask(s)
                if len(k) >= MIN_LEN and k not in seen:
                    seen.add(k)
                    out.append(s)
    return out


def mask(s):
    """띄어쓰기·문장부호를 없애고 숫자를 0으로. 해마다 띄어쓰기가 달라져서 글자 단위로 비교한다."""
    return re.sub(r"\d+", "0", re.sub(r"[\s,.ㆍ·\-※'\"“”‘’:;]", "", s))


def grams(s, n=3):
    m = mask(s)
    return {m[i:i + n] for i in range(max(1, len(m) - n + 1))}


def unmatched(a, b):
    """a 문장 중 b의 어느 문장과도 NEW_SIM 이상 닮지 않은 것 (닮음 = 3글자 조각 자카드)."""
    gb = [grams(x) for x in b]
    out = []
    for s in a:
        g = grams(s)
        if not any(len(g & h) / len(g | h) >= NEW_SIM for h in gb if min(len(g), len(h)) / max(len(g), len(h)) >= NEW_SIM):
            out.append(s)
    return out


def numbers(texts):
    return {n for t in texts for n in (x.replace(",", "") for x in re.findall(r"\d[\d,]*(?:\.\d+)?", t)) if len(n) >= 4 and not re.fullmatch(r"(19|20)\d\d", n)}


def similarity(a, b):
    """논문식 점수 재료: 두 해 글 전체의 코사인·자카드 (숫자 가림, 2글자 조각). 어느 쪽이든 비면 None."""
    def count(ss):
        c = Counter()
        for s in ss:
            m = mask(s)
            c.update(m[i:i + 2] for i in range(len(m) - 1))
        return c
    x, y = count(a), count(b)
    if not x or not y:
        return None
    dot = sum(v * y[k] for k, v in x.items())
    norm = math.sqrt(sum(v * v for v in x.values()) * sum(v * v for v in y.values()))
    return {"코사인": dot / norm, "자카드": len(x.keys() & y.keys()) / len(x.keys() | y.keys())}


# ---------- 소송 ----------

LEGAL = re.compile(r"소송|피소|제소|계류|중재")
CORP = re.compile(r"\(주\)|㈜|주식회사|\(유\)|\s")


def norm(s):
    return CORP.sub("", s)


def side(plaintiff, defendant, company):
    """회사가 피고인가 원고인가. 이름이 안 보이면(예: '코리아신탁 외2') 확인 불가."""
    names = [norm(x).upper() for c in ([company] if isinstance(company, str) else company) for x in ALIASES.get(c, (c,)) if norm(x)]
    if any(x in norm(defendant).upper() for x in names):
        return "피고"
    return "원고" if any(x in norm(plaintiff).upper() for x in names) else UNKNOWN


def cases(blocks, company):
    """사건 목록. 세 형식을 읽는다: (가) 원고·피고·소송가액 표, (나) XBRL '제소(원고)/피소(피고)' 표, (다) 글 속 금액."""
    out, header = [], None
    table = None
    counts = {}
    for b in blocks or []:
        if b.get("period") == "전기":
            continue
        if "table" in b:
            g = b["grid"]
            joined = "|".join(g)
            if b["table"] != table:
                table, header = b["table"], None
            if "원고" in g and "피고" in g:       # (가) 제목 줄
                col = {"원고": g.index("원고"), "피고": g.index("피고")}
                for i, c in enumerate(g):
                    k = c.replace(" ", "")
                    if "가액" in k or "금액" in k:
                        col.setdefault("금액", i)
                    elif "내용" in k:
                        col.setdefault("내용", i)
                    elif "제기일" in k:
                        col.setdefault("제기일", i)
                header = ("표", col)
                continue
            if "제소(원고)" in joined or "피소(피고)" in joined:   # (나) 제목 줄
                header = ("xbrl", {i: ("원고" if "원고" in c else "피고") for i, c in enumerate(g) if "(원고)" in c or "(피고)" in c})
                continue
            if header and header[0] == "표":
                c = header[1]
                if max(c.values()) < len(g) and g[c["원고"]] and g[c["원고"]] not in ("합계", "-"):
                    out.append({"형식": "표", "원고": g[c["원고"]], "피고": g[c["피고"]],
                                "내용": g[c["내용"]] if "내용" in c else "",
                                "제기일": g[c["제기일"]] if "제기일" in c else "",
                                "입장": side(g[c["원고"]], g[c["피고"]], company),
                                "금액": money(g[c["금액"]], b["unit"]) if "금액" in c else None})
            elif header:
                label = g[0]
                cur = re.search(rf"\[({CURRENCIES})", label)
                for i, who in header[1].items():
                    if i >= len(g):
                        continue
                    if "건수" in label and g[i].isdigit():
                        counts[who] = int(g[i])
                    elif "금액" in label or "가액" in label:
                        amt = money(f"{cur.group(1)} {g[i]}" if cur else g[i], b["unit"])
                        if amt and amt[1]:
                            out.append({"형식": "xbrl", "원고": "", "피고": "", "내용": "", "제기일": "", "입장": who, "금액": amt})
            if not header or header[0] == "xbrl":
                out += prose_cases([c for c in b["cells"] if len(c) >= 40], counts)
        elif not b.get("title"):
            out += prose_cases([b["text"]], counts)
    return out, counts


BOILER = re.compile(r"현재 \d심|현재로서는|(?:연결회사|회사|당사|지배기업)는|소송대리인|(?:소송|중재)의 (?:최종 )?결과")


def case_key(s):
    """소송 설명에서 '결과를 예측할 수 없다' 같은 상투 문구 앞까지. 사건을 알아보는 부분."""
    return BOILER.split(s, maxsplit=1)[0]


def prose_cases(texts, counts=None):
    """글 속 사건 (금액이 없으면 금액 None). 정책 설명·'해당사항 없음'은 뺀다."""
    out = []
    listed = None          # '피소되어 … 소송사건은 3건입니다' 뒤의 ①②③은 같은 입장
    for s in (x for t in texts for x in SPLIT.split(t) if x):
        numbered = listed and re.match(r"[①-⑳]", s)
        if not LEGAL.search(s) or re.search(r"해당\s?사항|(사건은|소송은|중재는|사건이|소송이) 없|소송충당부채 등을 인식", s):
            continue
        if len(mask(case_key(s))) < 10:
            continue
        if not (numbered or re.search(r"계류|진행|피소|제기|청구", s)) or re.search(r"가액이.*이상인", s):
            continue
        n = re.search(r"(피소|제소).*(?:사건은|소송은) (?:총 )?(\d+)건입니다", s)
        if n:                      # '피소되어 계류 중인 소송사건은 3건입니다' 는 사건이 아니라 건수
            if counts is not None:
                counts["피고" if n.group(1) == "피소" else "원고"] = int(n.group(2))
            listed = "피고" if n.group(1) == "피소" else "원고"
            continue
        totals = [(m.group(1), int(m.group(2).replace(",", "")), prose_money(m.group(3)))
                  for m in re.finditer(r"(피신청인|신청인|원고|피고)(?:으)?로 (?:계류|진행)\s?중인 (?:소송|중재)사건은 ([\d,]+)건\(([^)]*)\)", s)]
        if totals:
            for who, n, amt in totals:
                out.append({"형식": "합계", "원고": "", "피고": "", "내용": f"{who} {n}건", "제기일": "",
                            "입장": "피고" if who in ("피고", "피신청인") else "원고", "금액": amt[0] if amt else None})
            continue
        who = "피고" if re.search(r"피소|피고로서|피고로 ", s) else "원고" if "원고" in s else UNKNOWN
        if numbered and who == UNKNOWN:
            who = listed
        amts = prose_money(s) or [None]
        for a in amts:
            out.append({"형식": "글", "원고": "", "피고": "", "내용": s, "제기일": "", "입장": who, "금액": a})
    return out


def same_case(a, b):
    if a["형식"] != b["형식"]:
        return False
    if a["형식"] == "글":
        x, y = grams(case_key(a["내용"])), grams(case_key(b["내용"]))
        return len(x & y) / len(x | y) >= NEW_SIM or len(x & y) / min(len(x), len(y)) >= 0.7
    if a["형식"] == "xbrl":
        return a["입장"] == b["입장"] and a["금액"][0] == b["금액"][0]
    if a["형식"] == "합계":
        return a["내용"].split()[0] == b["내용"].split()[0]
    def alike(keys):
        x, y = ({norm(c[k])[i:i + 2] for k in keys for i in range(len(norm(c[k])) - 1)} for c in (a, b))
        return len(x & y) / max(1, len(x | y))
    if a["제기일"] and b["제기일"]:
        if a["제기일"] != b["제기일"]:
            return False
        other = {"피고": ["원고"], "원고": ["피고"]}.get(a["입장"] if a["입장"] == b["입장"] else "", ["원고", "피고"])
        near = a["금액"] and b["금액"] and a["금액"][0] == b["금액"][0] and \
            0.7 <= a["금액"][1] / max(1, b["금액"][1]) <= 1.4
        return alike(other) >= 0.3 or bool(near)     # 제기일이 같으면 상대방 이름이나 금액이 비슷한지만 확인 (KIPIC = Kuwait Integrated …)
    return alike(["원고", "피고"]) >= NEW_SIM


TAX = re.compile(r"관세|법인세|부가가치세|부가세|취득세|소득세|지방세|재산세|조세|세금|과징금|추징금")
TAX_OFFICE = re.compile(r"세무서|세무국|세무당국|과세당국|국세청|관세청|세관")
IMPOSED = re.compile(r"부과|과세|추징|경정")
UNDO = re.compile(r"무효|취소|불복|이의")


def burden(c):
    """지면 회사가 부담하는 소송인가. 피고면 그렇다. 원고여도 세금·관세·과징금 부과를 되돌려 달라는 소송이면 그렇다.
    이미 낸 세금을 돌려 달라는 소송(환급)은 져도 새로 낼 돈이 없으므로 넣지 않는다."""
    if c["입장"] == "피고":
        return True
    t = " ".join((c["원고"], c["피고"], c["내용"]))
    return c["입장"] == "원고" and bool(UNDO.search(t) and IMPOSED.search(t) and (TAX.search(t) or TAX_OFFICE.search(t)))


def link(body, note_cases, counts):
    """XBRL 주석의 '원고 1건·피고 1건' 금액을 본문 사건과 잇는다. 주석 건수가 1이고 본문에 그 입장의 사건도 1건일 때만."""
    for c in note_cases:
        if c["형식"] != "xbrl" or counts.get(c["입장"]) != 1:
            continue
        same = [x for x in body or [] if x["형식"] == "글" and x["입장"] == c["입장"]]
        if len(same) == 1 and same[0]["금액"] is None:
            c["내용"] = "본문과 연결: " + same[0]["내용"]
            c["비교"] = "기존, 금액 처음 나옴" if same[0]["비교"].startswith("기존") else same[0]["비교"]


def exposure(res, new_only=False):
    """남아 있는 소송의 크기 {(부담/원고/확인 불가, 통화): 금액}. 바뀐 것만이 아니라 기존 소송도 센다.
    '부담' = 피고 + 세금 부과를 다투는 원고 소송 (burden).
    '합계' 문장이 있으면 그것을, 없으면 사건을 더한다. 본문과 주석은 같은 소송을 두 번 적으므로 더하지 않고 큰 쪽을 쓴다."""
    out = {}
    for x in res["소송"].values():
        rows = x["사건"] if x else []
        moved = []
        if new_only:
            rows = [c for c in rows if c["비교"] == "새로 나옴" and c["형식"] != "합계"]
        elif any(c["형식"] == "합계" for c in rows):      # 원고 합계 안의 세금 소송은 부담으로 옮긴다
            moved = [c for c in rows if c["형식"] == "표" and c["입장"] == "원고" and burden(c) and c["금액"]]
            rows = [c for c in rows if c["형식"] == "합계"]
        part = {}
        for c in rows:
            if c["금액"]:
                k = ("부담" if burden(c) else c["입장"], c["금액"][0])
                part[k] = part.get(k, 0) + c["금액"][1]
        for c in moved:
            cur, v = c["금액"]
            part[("부담", cur)] = part.get(("부담", cur), 0) + v
            part[("원고", cur)] = part.get(("원고", cur), 0) - v
        for k, v in part.items():
            out[k] = max(v, out.get(k, 0))
    return out


# ---------- 자본총계, 실제 부채, 특수관계자 기타채무, 임원 ----------

def equity(blocks):
    """(원, 연결/별도). 재무상태표의 '자본총계' 첫 숫자(당기말). 못 찾으면 None."""
    for name, word in (("연결", "연결 재무상태표"), ("별도", "재무상태표")):
        for b in blocks:
            if "table" in b and re.search(r"^\d+-1\. " + word, b["path"][-1] if b["path"] else ""):
                if b["grid"] and re.sub(r"\s", "", b["grid"][0]) == "자본총계":
                    for c in b["grid"][1:]:
                        v = money(c, b["unit"])
                        if v:
                            return v[1], name
    return None


def booked(blocks):
    """소송·관세·분쟁 때문에 실제 부채로 적은 금액이 있는 주석 문장과, 충당부채 주석의 소송 줄."""
    body, _ = notes(blocks)
    out = []
    for s in sentences(body):
        if re.search(r"소송|관세|중재|분쟁", s) and re.search(r"충당부채|미지급비용|미지급금|부채로", s) and re.search(r"계상|인식", s):
            if prose_money(s):
                out.append((s, prose_money(s)))
    for b in note(blocks, ("충당부채",)) or []:
        if "table" in b and b["period"] != "전기" and "소송" in " ".join(b["grid"]):
            out.append((" | ".join(x for x in b["grid"] if x), []))
    return out


OWED = re.compile(r"충당부채|미지급비용|미지급금|부채로|부채를|채무로")


def owed(blocks):
    """주석에서 '무엇을 얼마만큼 부채로 적었다'는 글과 금액. 소송이 아닌 부채도 모두."""
    return [(s, m) for s in sentences(notes(blocks)[0]) if OWED.search(s) and re.search(r"계상|인식|설정|반영", s) and (m := prose_money(s))]


def vanished_liabilities(old, new):
    """작년에 금액이 적힌 부채 설명 중 올해 주석 어디에도 비슷한 글이 없는 것.
    부채가 없어졌다는 뜻이 아니라, 얼마 남았는지 알 수 없게 됐다는 표시다."""
    a = owed(old)
    gone = set(unmatched([s for s, _ in a], sentences(notes(new)[0])))
    return [(s, m, bool(re.search(r"소송|분쟁|중재", s) or TAX.search(s))) for s, m in a if s in gone]


def related_payables(blocks):
    """특수관계자 '기타채무' {회사: 원}. 회사가 줄인 표와 회사가 칸인 표(XBRL)를 모두 읽는다. 표를 못 찾으면 None."""
    out, found = {}, False
    rows = {}
    current = True
    for b in note(blocks, ("특수관계자",)) or []:
        if "table" not in b:
            continue
        head0 = next((c for c in b["cells"] if c), "").replace(" ", "")
        if head0 in ("당기말", "당기"):
            current = True
        elif head0 in ("전기말", "전기"):
            current = False
        if b["period"] == "전기" or (b["period"] is None and not current):
            continue
        t = rows.setdefault(b["table"], {"heads": [], "col": None})
        g = b["grid"]
        if b["head"] or any(c.replace(" ", "") == "기타채무" for c in g[1:]):
            t["heads"].append(g)
            for i, c in enumerate(g):
                if i and re.sub(r"\s|등$", "", c) == "기타채무":
                    t["col"] = i
            continue
        label = re.sub(r"\s", "", g[0]) if g else ""
        if t["col"] is not None and t["col"] < len(g):           # 회사가 줄
            v = money(g[t["col"]], b["unit"])
            name = next((c for c in reversed(g[:t["col"]]) if c and money(c, "원") is None), "")
            if v is not None and name and not re.search(r"합\s*계|소\s*계", name):
                found = True
                out[norm(name)] = out.get(norm(name), 0) + v[1]
        elif re.match(r"기타(유동|지급)?채무", label) and t["heads"]:   # 회사가 칸 (맨 아래 제목 줄이 회사 이름)
            for i in range(1, len(g)):
                name = next((h[i] for h in reversed(t["heads"]) if i < len(h) and h[i]), "")
                v = money(g[i], b["unit"])
                if v and name and not re.search(r"합\s*계|소\s*계", name):
                    found = True
                    out[norm(name)] = out.get(norm(name), 0) + v[1]
    return out if found else None


def executives(blocks):
    """{(이름, 출생년월): (직위, 등기)}. 임원 표를 못 찾으면 None."""
    out, col = {}, None
    table = None
    for b in blocks or []:
        if "table" not in b:
            continue
        g = [c.replace(" ", "") for c in b["grid"]]
        if "성명" in g and "직위" in g and "출생년월" in g:
            reg = next((i for i, c in enumerate(g) if "등기임원" in c), None)
            col, table = (g.index("성명"), g.index("출생년월"), g.index("직위"), reg), b["table"]
            continue
        if col and b["table"] == table and not b["head"] and len(g) > max(x for x in col if x is not None):
            birth = re.findall(r"\d+", g[col[1]])
            if len(birth) >= 2:
                out[(g[col[0]], f"{int(birth[0])}.{int(birth[1]):02d}")] = (g[col[2]], g[col[3]] if col[3] is not None else "")
    return out or None


# ---------- 두 해 비교 ----------


def legal_word(blocks, found):
    """사건이 0건일 때 왜 0건인지. 없다고 적은 것과 아예 말이 없는 것을 구분한다."""
    if found:
        return "사건 있음"
    text = " ".join(b.get("text") or " ".join(b["cells"]) for b in blocks)
    if re.search(r"소송사건[^.]{0,20}(해당\s?사항|없)", text):
        return "회사가 '없음'이라고 적음"
    return "소송이 적혀 있으나 읽지 못함 (확인 불가)" if re.search(r"계류|피소|제소", text) else "소송을 언급하지 않음"


def exec_change(ea, eb):
    """이름+출생년월로 같은 사람을 찾는다. 이름은 같은데 출생년월만 다르면 표기 차이일 수 있어 따로 적는다."""
    come, gone = eb.keys() - ea.keys(), ea.keys() - eb.keys()
    odd = {n for n, _ in come} & {n for n, _ in gone}
    return {"새 임원": sorted({(n, *eb[(n, y)]) for n, y in come if n not in odd}),
            "나간 임원": sorted({(n, *ea[(n, y)]) for n, y in gone if n not in odd}),
            "직위 변경": sorted((k[0], ea[k][0], eb[k][0]) for k in ea.keys() & eb.keys() if ea[k][0] != eb[k][0]),
            "출생년월이 다른 같은 이름": sorted(odd)}


def xbrl(blocks):
    return any("_" in c for b in blocks for c in b.get("codes", ()))


def compare(old, new, company, year=YEARS[1], rates=None):
    """작년·올해 블록 → 결과 dict. 못 찾은 것은 '변화 없음'이 아니라 '확인 불가'."""
    res = {"환율": rates or {}, "항목": {}, "자본총계": equity(new), "작년 자본총계": equity(old)}
    io, in_ = item_blocks(old), item_blocks(new)
    for item in ITEMS:
        for place in in_[item]:
            a, b = io[item][place], in_[item][place]
            if a is None or b is None:
                res["항목"][(item, place)] = {"상태": UNKNOWN, "이유": "작년" * (a is None) + "·" * (a is None and b is None)
                                          + "올해" * (b is None) + " 보고서에서 못 찾음"}
                continue
            sa, sb = sentences(a), sentences(b)
            if not sa or not sb:
                res["항목"][(item, place)] = {"상태": "글 없음", "이유": "제목은 있으나 비교할 문장이 없음 (표만 있거나 해당사항 없음)"}
                continue
            res["항목"][(item, place)] = {
                "상태": "비교함", "문장": (len(sa), len(sb)), "새 글": unmatched(sb, sa), "사라진 글": unmatched(sa, sb),
                "새 숫자": sorted(numbers(sb) - numbers(sa)), "닮음": similarity(sa, sb),
                "형식 바뀜": xbrl(a) != xbrl(b)}
    # 임원
    ea, eb = executives(io["임원 변경"]["본문"]), executives(in_["임원 변경"]["본문"])
    res["임원"] = None if ea is None or eb is None else exec_change(ea, eb)
    # 소송: 본문과 주석을 따로 읽어, 바뀐 것뿐 아니라 남아 있는 것도 모두 적는다
    res["소송"] = {}
    for place in ("본문", "주석"):
        a, b = io["소송·우발부채"][place], in_["소송·우발부채"][place]
        if b is None:
            res["소송"][place] = None
            continue
        ca, _ = cases(a, company)
        cb, n = cases(b, company)
        for c in cb:
            match = [x for x in ca if same_case(c, x)]
            if a is None:
                c["비교"] = UNKNOWN
            elif match:
                before = match[0]["금액"]
                c["비교"] = "기존" if before == c["금액"] else "기존, 금액 바뀜" if before else "기존, 금액 처음 나옴"
            elif (y := re.match(r"(\d{4})", c["제기일"])) and int(y.group(1)) < year:
                c["비교"] = "새로 나옴"
                c["메모"] = "제기는 그 전 해"      # 공시 기준 금액을 넘었거나 작년에 빠졌던 것
            else:
                c["비교"] = "작년에 같은 형식 없음" if c["형식"] == "xbrl" and not any(x["형식"] == "xbrl" for x in ca) else "새로 나옴"
        res["소송"][place] = {"사건": cb, "말": legal_word(b, cb), "건수": n, "사라짐": [x for x in ca if not any(same_case(c, x) for c in cb)]}
    if res["소송"]["주석"]:
        link((res["소송"]["본문"] or {}).get("사건"), res["소송"]["주석"]["사건"], res["소송"]["주석"]["건수"])
    res["실제 부채"] = {"작년": booked(old), "올해": booked(new)}
    res["사라진 부채 설명"] = vanished_liabilities(old, new) if notes(old)[0] and notes(new)[0] else None
    pa, pb = related_payables(old), related_payables(new)
    res["특수관계자 기타채무"] = None if pa is None or pb is None else {
        k: (pa.get(k), pb[k]) for k in sorted(pb) if pb[k] and not pa.get(k)}
    return res


def to_won(amount, rates):
    """(통화, 금액) → 원. 환율이 없는 통화는 None (확인 불가)."""
    if amount is None:
        return None
    if amount[0] == "KRW":
        return amount[1]
    return amount[1] * rates[amount[0]] if rates and amount[0] in rates else None


def ratio(amount, eq, rates=None):
    """자본총계 대비 %. 자본총계가 0 이하이거나 환율이 없으면 None (확인 불가)."""
    v = to_won(amount, rates)
    return None if v is None or eq is None or eq[0] <= 0 else v / eq[0] * 100


def latest(code, year, before=None):
    """그 사업연도 보고서 중 before(YYYYMMDD) 전날까지 접수된 가장 늦은 것 (정정 포함). 없으면 None."""
    rows = [r for r in filings(code, year) if before is None or r["rcept_dt"] < before]
    return rows[-1] if rows else None


def load(code, year, row):
    return parse(read_xml(code, year, row))


def read_xml(code, year, row):
    with open(os.path.join(CACHE, f"{code}_{year}_{row['rcept_no']}.xml"), encoding="utf-8", errors="replace") as r:
        return r.read()


def company_name(xml):
    """그 보고서를 낼 때의 회사 이름 (나중에 이름이 바뀐 회사 때문에 원문에서 읽는다)."""
    m = re.search(r"<COMPANY-NAME[^>]*>([^<]*)", xml)
    return clean(m.group(1)) if m else ""


def run(code, years=YEARS, rates=None):
    """rates: {통화: 원} (올해 기말). None이면 ECOS에서 읽는다(받아 둔 값은 다시 받지 않음)."""
    if rates is None:
        import report_fx
        rates = report_fx.year_end(years[1])[0]
    new = filings(code, years[1])[0]                       # 올해: 처음 낸 보고서
    if code in OLD_COMPANIES:
        old = filings(code, years[0])[0]                   # 옛 시험은 처음 낸 보고서만 받았다
    else:
        old = latest(code, years[0], before=new["rcept_dt"])   # 작년: 올해 보고서가 나올 때 볼 수 있던 가장 최근 것
    xml = read_xml(code, years[1], new)
    names = (ALL_COMPANIES[code][1], company_name(xml))
    return old, new, compare(load(code, years[0], old), parse(xml), names, years[1], rates)


def won(a, rates=None):
    if a is None:
        return UNKNOWN
    if a[0] == "KRW":
        return f"{a[1] / 1e8:,.1f}억원"
    v = to_won(a, rates)
    return f"{a[0]} {a[1]:,.0f}" + (f" ({v / 1e8:,.1f}억원)" if v is not None else f" (원화 {UNKNOWN})")


def pct(a, eq, rates):
    p = ratio(a, eq, rates)
    return UNKNOWN if p is None else f"{p:.1f}%"


def show(code, full=False, years=YEARS):
    old, new, r = run(code, years)
    _, name, size, sector = ALL_COMPANIES[code]
    fx = r["환율"]
    print(f"\n=== {name} ({code}, {size}, {sector}) {years[0]}→{years[1]}")
    print(f"작년 {old['report_nm'].strip()} {old['rcept_dt']} / 올해 {new['report_nm'].strip()} {new['rcept_dt']}")
    eq = r["자본총계"]
    print(f"자본총계: {won(('KRW', eq[0])) + ' (' + eq[1] + ')' if eq else UNKNOWN}")
    for (item, place), x in r["항목"].items():
        if x["상태"] != "비교함":
            print(f"[{item}/{place}] {x['상태']} - {x['이유']}")
            continue
        s = x["닮음"]
        print(f"[{item}/{place}] 문장 {x['문장'][0]}→{x['문장'][1]}, 새 글 {len(x['새 글'])}, 사라진 글 {len(x['사라진 글'])}, "
              f"새 숫자 {len(x['새 숫자'])}, 코사인 {s['코사인']:.3f}, 자카드 {s['자카드']:.3f}"
              + (" ※ 주석 형식이 바뀌어 글 비교를 믿기 어려움" if x["형식 바뀜"] else ""))
        if full:
            for t in x["새 글"]:
                print("    + " + t[:220])
            for t in x["사라진 글"]:
                print("    - " + t[:220])
    print(f"[임원] {r['임원'] if r['임원'] else UNKNOWN}")
    for place, x in r["소송"].items():
        if x is None:
            print(f"[소송/{place}] {UNKNOWN}")
            continue
        print(f"[소송/{place}] {x['말']}, {len(x['사건'])}줄, 건수 표시 {x['건수'] or '-'}, 사라짐 {len(x['사라짐'])}")
        for c in x["사건"]:
            if full or c["비교"] != "기존":
                who = c["입장"] + ("(세금: 부담)" if c["입장"] == "원고" and burden(c) else "")
                print(f"    {c['비교']}{' (' + c['메모'] + ')' if c.get('메모') else ''} | {who} | {won(c['금액'], fx)} | "
                      f"자본 대비 {pct(c['금액'], eq, fx)} | {c['제기일']} "
                      f"{(c['원고'] + '→' + c['피고'] + ' ') if c['원고'] else ''}{c['내용'][:110]}")
    for label, only in (("남아 있는 소송 전체", False), ("새로 나온 소송", True)):
        e = exposure(r, only)
        print(f"[{label}] " + (", ".join(f"{who} {won((cur, v), fx)} 자본의 {pct((cur, v), eq, fx)}" for (who, cur), v in sorted(e.items()))
                               or "금액 없음"))
    for y, rows in r["실제 부채"].items():
        for t, amt in rows:
            print(f"[실제 부채/{y}] {[won(a) for a in amt]} {t[:200]}")
    v = r["사라진 부채 설명"]
    print(f"[사라진 부채 설명] {UNKNOWN if v is None else f'{len(v)}개 (소송·세금 {sum(x[2] for x in v)}개)'}")
    for t, amt, legal in v or []:
        if legal or full:
            print(f"    {'소송·세금' if legal else '기타'} | {', '.join(won(a, fx) for a in amt[:3])} | {t[:200]}")
    rp = r["특수관계자 기타채무"]
    print(f"[특수관계자 기타채무 새로 생김] {UNKNOWN if rp is None else {k: won(('KRW', v[1])) for k, v in rp.items()} or '없음'}")
    return r


def check_thn():
    """사람이 미리 비교해 둔 티에이치엔 정답과 맞는지. 하나라도 틀리면 False."""
    _, _, r = run("019180")
    body, notes_ = r["소송"]["본문"]["사건"], r["소송"]["주석"]["사건"]
    by = {c["입장"]: c for c in notes_}
    new = " ".join(r["항목"][("소송·우발부채", "본문")]["새 글"])
    rp = r["특수관계자 기타채무"] or {}
    tests = {
        "브라질 관세 소송 글은 기존 (새 글로 잡지 않음)": "BRASIL" not in new and body[0]["비교"] == "기존",
        "브라질 소송 금액 BRL 155,314,657이 올해 처음 나옴": by["원고"]["금액"] == ("BRL", 155314657.0) and by["원고"]["비교"] == "기존, 금액 처음 나옴",
        "새 소송 1건: 본사 피고, 심양동해삼명전장 제기": [c["입장"] for c in body if c["비교"] == "새로 나옴"] == ["피고"] and "심양동해삼명전장" in new,
        "새 소송 금액 CNY 13,332,024": by["피고"]["금액"] == ("CNY", 13332024.0) and by["피고"]["비교"] == "새로 나옴",
        "브라질 관세 소송은 원고여도 부담": burden(by["원고"]),
        "작년 관세 370억원 부채 설명이 올해 사라짐": any(legal and ("KRW", 370e8) in m for _, m, legal in r["사라진 부채 설명"] or []),
        "심양동해 기타채무 없음 → 2,606,677,428원": rp.get("심양동해삼명전장") == (0.0, 2606677428.0),
    }
    for k, ok in tests.items():
        print("맞음" if ok else "틀림", k)
    return all(tests.values())


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--fetch", action="store_true")
    ap.add_argument("--fetch-old", action="store_true", help="처음 보는 5곳의 옛 보고서 받기")
    ap.add_argument("--old", action="store_true", help="처음 보는 5곳의 옛 보고서 비교")
    ap.add_argument("--check", action="store_true", help="티에이치엔 정답 확인")
    ap.add_argument("--full", action="store_true", help="새 글·사라진 글 원문까지")
    ap.add_argument("--code", choices=list(ALL_COMPANIES), help="한 회사만")
    args = ap.parse_args()
    if args.fetch or args.fetch_old:
        try:
            (fetch_old if args.fetch_old else fetch_all)()
        except FetchError as e:
            sys.exit(str(e))
    elif args.check:
        sys.exit(0 if check_thn() else 1)
    elif args.old:
        for c in ([args.code] if args.code else OLD_COMPANIES):
            for pair in OLD_PAIRS:
                show(c, args.full, pair)
    else:
        for c in ([args.code] if args.code else COMPANIES):
            show(c, args.full)
