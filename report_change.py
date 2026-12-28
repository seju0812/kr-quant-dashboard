"""사업보고서 두 해를 비교해 새로 생긴 위험을 찾는 추출 시험 (REPORT_CHANGE_PLAN.md).

  .venv/bin/python report_change.py --fetch     # 5곳의 2024·2025 사업보고서 받기 (DART만, 이미 있으면 안 받음)
  .venv/bin/python report_change.py             # 5곳 비교 결과 (받은 원문만 읽음, 접속 없음)
  .venv/bin/python report_change.py --check     # 티에이치엔 정답 확인
  .venv/bin/python report_change.py --full --code 019180   # 새 글·사라진 글 원문까지

  .venv/bin/python report_change.py --fetch-old # 처음 보는 5곳의 옛 보고서 (최대 20개), --old 로 비교

외화는 ECOS 기말 매매기준율(report_fx.py)로 바꾼다. 없는 통화는 확인 불가.
소송 추출(목록·금액·합계)은 참고용, 점수에 쓰지 않음: 새 회사 시험 불합격 (REPORT_CHANGE_PLAN.md 16·17절).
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
# 합격선 시험 (REPORT_CHANGE_PLAN.md 13·15절). 원문을 보기 전에 시장·크기·업종만으로 정함 (2026-12-28, 난수 20261228)
NEW_COMPANIES = {
    "000660": ("00164779", "SK하이닉스", "코스피·큰 회사", "반도체"),
    "000300": ("00126089", "디에이치오토넥스", "코스피·작은 회사", "자동차 부품"),
    "041510": ("00260930", "에스엠", "코스닥·큰 회사", "음악·공연"),
    "010280": ("00138303", "아이티센엔텍", "코스닥·작은 회사", "정보기술 서비스"),
    "068400": ("00201450", "SK렌터카", "코스피, 나중에 상장폐지", "자동차 임대"),
}
# 글 비교 시험 (REPORT_CHANGE_PLAN.md 17·20절). 원문을 보기 전에 같은 방법으로 정함 (2026-12-28, 난수 20261229)
TEXT_COMPANIES = {
    "011170": ("00165413", "롯데케미칼", "코스피·큰 회사", "화학"),
    "155660": ("00110608", "DSR", "코스피·작은 회사", "1차 금속(와이어로프)"),
    "074600": ("00468374", "원익큐엔씨", "코스닥·큰 회사", "석영유리 부품"),
    "060540": ("00379229", "에스에이티", "코스닥·작은 회사", "정밀기기"),
    "057880": ("00410739", "푸른소나무", "코스닥, 나중에 상장폐지", "DART 업종코드 872"),
}
# 마지막 글 비교 시험 (REPORT_CHANGE_PLAN.md 23절). 규칙을 커밋한 뒤 난수로 뽑아 채운다
LAST_COMPANIES = {
    "034220": ("00105873", "엘지디스플레이", "코스피·큰 회사", "디스플레이"),
    "015760": ("00159193", "한국전력공사", "코스피·큰 회사", "전기"),
    "012030": ("00163345", "DB Inc.", "코스피·작은 회사", "정보기술 서비스"),
    "015890": ("00153339", "태경산업", "코스피·작은 회사", "화학"),
    "115160": ("00787057", "휴맥스", "코스닥·큰 회사", "전자제품 도매"),
    "065060": ("00258102", "지엔코", "코스닥·큰 회사", "의류"),
    "217190": ("00666204", "제너셈", "코스닥·작은 회사", "기계"),
    "066590": ("00301422", "스모트로닉", "코스닥·작은 회사", "자동차 부품"),
    "034300": ("00217947", "신세계건설", "나중에 상장폐지", "건설"),
    "222810": ("01091382", "세토피아", "나중에 상장폐지", "1차 금속"),
}
OLD_PAIRS = ((2016, 2017), (2020, 2021))
MAX_OLD_REPORTS = 40
ALL_COMPANIES = {**COMPANIES, **OLD_COMPANIES, **NEW_COMPANIES, **TEXT_COMPANIES, **LAST_COMPANIES}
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


def fetch_old(companies=OLD_COMPANIES):
    """옛 보고서: 해마다 처음 낸 보고서 하나씩 (정정은 받지 않음), 모두 MAX_OLD_REPORTS개까지."""
    os.makedirs(CACHE, exist_ok=True)
    f, n = Fetcher(load_key()), 0
    for code, (corp, name, _, _) in companies.items():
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


BREAK = re.compile(r"&(?:amp;)?cr;")        # 옛 보고서의 줄바꿈 표시
EDITOR = re.compile(r"<(COMMENT|LIBRARYLIST)\b[^>]*>.*?</\1>", re.S)   # '◆click◆ … 삽입' 같은 DART 편집기 안내문


def clean(text):
    return re.sub(r"\s+", " ", html.unescape(BREAK.sub(" ", text)).replace("\x1f", "").replace("\u3000", " ").replace("\xa0", " ")).strip()


def parse(xml):
    """DART 원문을 순서대로 읽어 블록 목록으로 만든다.
    문단: {"path": 목차, "text": 글}   표의 한 줄: {"path", "table": 표 번호, "head": 제목 줄인가, "cells": [...], "codes": [...]}"""
    blocks, path, buf = [], [], []
    depth_cell = 0
    table = no = 0
    row = codes = spans = None
    head = in_title = False
    pos = 0
    xml = EDITOR.sub("", xml)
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
            for i, line in enumerate(BREAK.split("".join(buf))):
                for j, piece in enumerate(line.split("\x1f")):
                    new_line = i and not j and re.match(r"\s*(\d{1,2}|[가-하])\s?[.)]\s?[^\d\s]", piece)
                    if (new_line or re.match(r"\s*\d{1,2}\. ?[^\d\s]", piece)) and clean(parts[-1]):
                        parts.append("")
                    parts[-1] += ("&cr;" if i and not j else "") + piece
            for t in parts:
                if clean(t):
                    first = next(x for x in map(clean, BREAK.split(t)) if x)
                    blocks.append({"path": tuple(path), "text": clean(t), "line": first})
            buf = []
        elif depth_cell:
            buf.append(" ")
        elif tag == "SPAN" and close:
            buf.append("\x1f")
    return annotate(blocks)


HEAD = re.compile(r"^(?:[-–·•ㆍ]\s?)?(\d{1,2}|\d \d(?=\s?\.)|[가-하])\s?([.)])\s?([^\d\s].*)$")     # '3. 제목', '3 )제목', '31 . 제목', '4 7. 제목', '- 가. 제목'
HEAD_PAREN = re.compile(r"^\((\d{1,2})(\))\s?\.?\s?([^\d\s].*)$")     # '(3) 제목', '(3). 제목'
ORDER = "가나다라마바사아자차카타파하"


def heading(b):
    """문단이 번호 붙은 제목으로 시작하면 (번호, 모양, 띄어쓰기를 없앤 제목). 아니면 None."""
    if "text" not in b:
        return None
    if m := HEAD_PAREN.match(b["text"]):
        line = HEAD_PAREN.match(b.get("line", ""))
        return (int(m.group(1)), "(수)", re.sub(r"\s", "", (line or m).group(3))[:30]) if int(m.group(1)) else None
    if not (m := HEAD.match(b["text"])):
        return None
    mark = m.group(1).replace(" ", "")
    no = int(mark) if mark.isdigit() else ORDER.find(mark) + 1
    line = HEAD.match(b.get("line", ""))
    title = re.sub(r"\s", "", (line or m).group(3))[:30]
    return (no, ("수" if mark.isdigit() else "가") + m.group(2), title) if no else None


UNIT_WORDS = (("조원", 10**12), ("억원", 10**8), ("백만원", 10**6), ("천원", 1000), ("원", 1))
CURRENCIES = ("KRW|USD|CNY|BRL|EUR|JPY|HUF|CAD|GBP|VND|INR|PHP|MXN|THB|PLN|RMB|IQD|NGN|KWD|QAR|"
              "NIS|ILS|AUD|SGD|HKD|CHF|RUB|TRY|MYR|IDR|TWD|SAR|AED|KZT|CZK|EGP")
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
    used = None          # 이 단위를 쓴 본표 번호. 그 뒤에 문단이 나오면 단위는 끝난다
    for b in blocks:
        if b["path"] != path:
            path, unit, period = b["path"], None, None
        texts = b["cells"] if "table" in b else [b["text"]]
        if "table" in b and len(tables[b["table"]]) > 1:
            used = b["table"]
        elif "table" not in b and used is not None:
            unit = used = None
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


NUM = r"\d[\d,]*(?:\.\d+)?"
MULT = {"조": 10**12, "억": 10**8, "천만": 10**7, "백만": 10**6, "십만": 10**5, "만": 10**4, "천": 1000}
WORDS = "조|억|천만|백만|십만|만|천"
PROSE_MONEY = re.compile(
    rf"(?P<cur>{CURRENCIES})\s*(?P<n1>{NUM})\s*(?P<u1>{WORDS}|million)?(?!\s*원)"
    rf"|(?<![\d,.])(?P<n2>{NUM})\s*(?P<u2>{WORDS})?\s*(?P<usd>달러|불(?![가-힣]))"
    rf"|(?<![\d,.])(?P<won>(?:{NUM}\s*(?:조|억|천만|백만|만)\s*)*(?:{NUM}\s*\(?\s*(?:{WORDS})?|))\s*원(?![고인])")


def prose_money(sentence):
    """글 속 금액. '1억 5,000만원', 'US$ 3백만', '2,224,037 천원'을 읽는다. '전기말: 310억원'처럼 전기 금액은 뺀다."""
    out = []
    sentence = re.sub(r"\((?:전기|전기말)[^)]*\)", "", sentence)      # '(전기말 1건, 총 소송금액: 42백만원)'
    sentence = re.sub(r"US\$|미화\s*\$?(?=\s*\d)|(?<![A-Za-z])\$(?=\s*\d)", "USD ", sentence)
    num = lambda x: float(x.replace(",", ""))      # noqa: E731
    for m in PROSE_MONEY.finditer(sentence):
        if re.search(r"전기(말)?\s*[:;]?\s*(\d+건,?\s*)?$", sentence[:m.start()]):
            continue
        if m.group("cur"):
            u = m.group("u1")
            out.append((m.group("cur").replace("RMB", "CNY"), num(m.group("n1")) * (10**6 if u == "million" else MULT.get(u, 1))))
        elif m.group("usd"):
            if not re.search(r"(캐나다|호주|홍콩|싱가포르|대만)\s*$", sentence[:m.start()]):
                out.append(("USD", num(m.group("n2")) * MULT.get(m.group("u2"), 1)))
        elif parts := re.findall(rf"({NUM})\s*\(?\s*({WORDS})?", m.group("won")):
            out.append(("KRW", sum(num(n) * MULT.get(u, 1) for n, u in parts)))
    return out


# ---------- 항목 분리 ----------

ITEMS = ("소송·우발부채", "위험 관리", "임원 변경", "경영진단")
NOTE_HEAD = re.compile(r"^(?:주석\s*)?(\d{1,2})(?:[-.]\d{1,2})?\.?\s*([^\d\s].*)$")


def section(blocks, *words):
    """목차 제목(마지막 또는 중간 단계)에 words가 모두 들어간 부분."""
    return [b for b in blocks if any(all(w in t for w in words) for t in b["path"])]


# DART 서식의 표준 항목 이름 (띄어쓰기 없앤 제목의 처음). 소송 글이나 위험 관리 글 안에는 나올 수 없는 다른 항목이다.
OTHER_LEGAL = re.compile(r"(?:그밖의|기타)?(?:제[재제](?:현황|등|사항|조치|$)|(?:공시서류)?작성기준일이?후|(?:공모|사모)(?:및사모)?자금의?사용|직접금융자금|"
                         r"외국지주회사|합병등의?사후|중소기업(?:기준|확인|검토)|녹색(?:경영|기술|기업)|보호예수|정부의?인증|기업인수목적회사)")
OTHER_RISK = re.compile(r"(?:경영상의?)?주요계약|연구개발(?:활동|조직|담당|비용|실적|$)|(?:그밖에|그밖의|기타)투자의사결정|기업인수목적회사|지적재산권|"
                        r"수주(?:상황|현황)|매출(?:실적|에관한|및수주)|생산(?:설비|및설비)|주요(?:제품|원재료)")
OTHER_DERIV = re.compile(r"(?:신용)?파생(?:금융)?상품|풋백옵션|파생거래")     # 옛 목차에서 '위험관리'와 같은 단계의 제목일 때만 다른 항목
INLINE = re.compile(r"(?<=\s)(\d{1,2}|[가-하])\s?([.)])\s?(?=[^\d\s])")
TITLE_LEN = 40


def bare(b):
    """제목 줄의 글에서 글머리와 번호를 떼고 띄어쓰기를 없앤 것."""
    return re.sub(r"\s", "", re.sub(r"^(?:\d{1,2}_|[-–·•ㆍ<\[【(]?\s?(?:\d{1,2}|[가-하])\s?[.)]+|[-–·•ㆍ■□○●◆▶※<\[【]+)\s?", "", b.get("line") or b.get("text", "")))


def is_other(title, shape, on, item):
    """제목(띄어쓰기 없음)이 item이 아닌 다른 항목의 것인가. shape·on은 (번호, 모양)."""
    if item == "소송":
        return bool(OTHER_LEGAL.match(title)) and not re.search("소송|취소", title[:TITLE_LEN])
    return bool(OTHER_RISK.match(title) or (OTHER_DERIV.match(title) and shape and shape[1] == on[1] and shape[0] > on[0]))


def other_at(b, on, item):
    """이 문단에서 다른 항목이 시작되는 글자 위치. 없으면 None. 문단 맨 앞이면 0, 줄바꿈 없이 문단 속에 붙어 있으면 그 자리."""
    if "text" not in b:
        return None
    h = heading(b)
    line = bare(b)
    if (h and is_other(h[2], h[:2], on, item)) or (not h and len(line) <= TITLE_LEN and not re.search(r"(?:다|음|함)\.?$", line) and is_other(line, None, on, item)):
        return 0
    for m in INLINE.finditer(b["text"]):
        mark = m.group(1)
        no = int(mark) if mark.isdigit() else ORDER.find(mark) + 1
        if is_other(re.sub(r"\s", "", b["text"][m.end():m.end() + 60]), (no, ("수" if mark.isdigit() else "가") + m.group(2)), on, item):
            return m.start()
    return None


def part(blocks, chapter, title, item, paren=False, doubt=None):
    """옛 목차: chapter 장 안에서 번호 붙은 제목에 title이 들어간 부분. 같은 모양의 다음 번호나 다른 항목의 제목이 나오면 끝난다.
    '(3) 제목' 꼴은 보통 작은 제목이라, '3. 제목' 꼴로 하나도 못 찾았을 때만 본다. 끝나는 제목 없이 장이 끝나면 doubt에 적는다."""
    out, on = [], None
    for b in blocks:
        if not b["path"] or not re.search(chapter, b["path"][0]):
            if on and doubt is not None:
                doubt.append("끝나는 제목을 못 찾음")
            on = None
            continue
        h = heading(b)
        if on and h and h[1] == on[1] and on[0] < h[0] <= on[0] + 2:
            on = None
        at = other_at(b, on, item) if on else None
        if at == 0:
            on = None
        if not on and h and (h[1] == "(수)") == paren and re.search(title, h[2]):
            on, at = h, other_at(b, h, item)
        if on and at:
            out.append({**b, "text": b["text"][:at].strip()})
            on = None
            continue
        if on and not b.get("title"):
            out.append(b)
    if on and doubt is not None:
        doubt.append("끝나는 제목을 못 찾음")
    return out or ([] if paren else part(blocks, chapter, title, item, True, doubt))


def loose_legal(blocks, doubt=None):
    """번호가 없는 '중요한 소송사건' 제목부터 제재·공모자금 같은 다음 제목 전까지 (옛 목차에서 번호 붙은 제목을 못 찾았을 때)."""
    out, on = [], False
    for b in blocks:
        if not b["path"] or "그 밖에 투자자" not in b["path"][0]:
            if on and doubt is not None:
                doubt.append("끝나는 제목을 못 찾음")
            on = False
            continue
        line = re.sub(r"\s", "", b.get("line", ""))
        if len(line) <= TITLE_LEN and re.search(r"소송사건|우발채무|우발부채", line):
            on = True
        elif len(line) <= TITLE_LEN and (re.search(r"제재|작성기준일이후|자금의사용|중소기업|합병등", line) or is_other(bare(b), None, None, "소송")):
            on = False
        if on and not b.get("title"):
            out.append(b)
    return out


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
            elif re.match(r"^\d+\. (재무제표|배당에 관한|기타 재무에 관한)", t) or re.match(r"^[IVX]+\. ", t):
                now = None
        if now is not None:
            now.append(b)
    return (con, True) if len(con) > 20 else (sep, False)


def note_heads(body):
    """문단 제목 'N. 제목'으로 된 주석의 [(블록 위치, 번호, 제목)]. 본문 속 '1. … 2. …' 목록과 섞여 있으므로,
    번호가 차례로(가끔 하나둘 건너뛰며) 이어지는 가장 긴 줄기를 고른다."""
    cand = [(i, h[0], h[2]) for i, b in enumerate(body) if not b.get("title") and (h := heading(b)) and h[1] == "수."]
    best = []          # (점수, 앞 후보)
    for k, (_, n, _) in enumerate(cand):
        top = (1.0 - 0.3 * (n - 1), None)
        for j in range(k):
            gap = n - cand[j][1]
            if 1 <= gap <= 3 and best[j][0] + 1 - 0.3 * (gap - 1) > top[0]:
                top = (best[j][0] + 1 - 0.3 * (gap - 1), j)
        best.append(top)
    if not best:
        return []
    k, out = max(range(len(best)), key=lambda i: best[i][0]), []
    while k is not None:
        out.append(cand[k])
        k = best[k][1]
    return out[::-1]


NEXT_NOTE = re.compile(r"특수관계자|보고기간(?:후|이후)|현금흐름|주당(?:순)?(?:이익|손익)|영업부문|부문별|부문정보|매각예정|중단영업|사업결합|배당금|자본금|이익잉여금|법인세|재무제표의?승인")


def note(blocks, words, doubt=None):
    """주석에서 제목에 words 중 하나가 들어간 주석. 제목이 목차에 있는 형식과, 본문 문단 '32. 우발상황…'인 형식 둘 다 찾는다.
    못 찾으면 None. 다음 주석 번호가 건너뛰었거나 뒤 번호의 다른 주석 제목이 안에 있으면 doubt에 적는다."""
    body, _ = notes(blocks)
    found = [b for b in body if any(any(w in t.replace(" ", "") for w in words) and NOTE_HEAD.match(t) and "재무제표 주석" not in t
                                    for t in b["path"])]
    if found:
        return found
    out, heads = [], note_heads(body)
    if len(heads) < 5:       # 줄기가 이보다 짧으면 주석 제목을 알아본 것이 아니다
        return None
    for (i, no, title), (end, after) in zip(heads, [h[:2] for h in heads[1:]] + [(len(body), None)]):
        if any(w in title for w in words):
            out += body[i:end]
            if doubt is not None:
                if after and after > no + 1:
                    doubt.append(f"다음 주석 {no + 1}번 제목을 못 찾음")
                for b in body[i + 1:end]:
                    m = re.match(r"(\d ?\d|\d)\s?[.:,]?\s?(?=[가-힣])", b.get("line", "") if len(b.get("line", "")) <= TITLE_LEN else "")
                    if m and int(m.group(1).replace(" ", "")) > no and NEXT_NOTE.match(re.sub(r"\s", "", b["line"][m.end():])):
                        doubt.append("다른 주석의 제목이 안에 있음")
    return out or None


def item_blocks(blocks, doubts=None):
    """항목별 (본문 블록 목록 또는 None, 찾은 곳 이름들). 새 목차(2022년 접수분부터)를 먼저, 없으면 옛 목차에서 찾는다.
    doubts(dict)를 주면 읽은 범위가 수상한 (항목, 자리)에 이유 목록을 적는다."""
    def first(key, *tries):
        for t in tries:
            why = []
            if got := t(why):
                if why and doubts is not None:
                    doubts[key] = sorted(set(why))
                return got
        return None

    def old_risk(title):
        def go(d):
            if got := part(blocks, "사업의 내용", title, "위험", doubt=d):
                got = lead_in(blocks, got)
                if outside(blocks, got, "사업의 내용", "시장위험|위험관리"):
                    d.append("같은 항목의 제목이 범위 밖에 남아 있음")
            return got
        return go
    legal, risk = "소송·우발부채", "위험 관리"
    return {
        legal: {"본문": first((legal, "본문"), lambda d: section(blocks, "우발부채 등에 관한 사항"),
                            lambda d: part(blocks, "그 밖에 투자자", "소송|우발", "소송", doubt=d), lambda d: loose_legal(blocks, d)),
                "주석": first((legal, "주석"), lambda d: note(blocks, ("우발", "소송", "계류"), d), lambda d: note(blocks, ("약정",), d))},
        risk: {"본문": first((risk, "본문"), lambda d: section(blocks, "위험관리 및 파생거래"),
                           old_risk("위험관리"), old_risk("시장위험")),
               "주석": first((risk, "주석"), lambda d: note(blocks, ("재무위험관리", "금융위험관리"), d), lambda d: note(blocks, ("위험관리", "위험의관리"), d))},
        "임원 변경": {"본문": section(blocks, "임원 및 직원", "현황") or None},
        "경영진단": {"본문": section(blocks, "이사의 경영진단") or None}}


def lead_in(blocks, got):
    """위험 관리 글 바로 앞에 붙은 '가. 주요 시장위험' 같은 윗제목 줄을 범위에 넣는다."""
    pos = {id(b): i for i, b in enumerate(blocks)}
    i = pos.get(id(got[0]))
    while i and not blocks[i - 1].get("title") and (h := heading(blocks[i - 1])) and re.search("시장위험|위험관리", h[2]) and len(bare(blocks[i - 1])) <= TITLE_LEN:
        i -= 1
        got = [blocks[i]] + got
    return got


def outside(blocks, got, chapter, mine):
    """같은 장에서 읽은 범위 밖에 남아 있는 같은 항목의 제목 줄이 있는가 (덜 읽었거나 엉뚱한 작은 제목을 읽었을 수 있음)."""
    inside, texts = {id(b) for b in got}, [b["text"] for b in got if b.get("text")]
    return any("text" in b and b["path"] and chapter in b["path"][0] and id(b) not in inside and (h := heading(b)) and re.search(mine, h[2])
               and len(bare(b)) <= TITLE_LEN and not any(b["text"].startswith(t) for t in texts) for b in blocks)


LONG_GAP = 3     # 두 해 글 길이가 이 배수 넘게 다르면 범위를 다시 확인한다 (길이만으로 버리지 않는다)


def recheck(blocks, got, item, place):
    """길이가 크게 달라졌을 때만 하는 더 꼼꼼한 확인. 같은 장에서 읽은 범위 밖에 같은 항목의 제목이 남아 있거나(덜 읽음),
    범위 안에 다른 항목 이름이 든 제목 줄이 있으면(더 읽음) 이유를 돌려준다. 목차에 있는 제목으로 찾은 항목은 끝이 분명하므로 보지 않는다."""
    if item not in ITEMS[:2]:
        return []
    if place == "주석":
        return ["다른 주석의 제목이 안에 있음"] if any(re.fullmatch(rf"(?:{NEXT_NOTE.pattern})\S{{0,12}}", bare(b)) and not re.match(r"\d{1,2}\s?[-.]\s?\d", b["line"])
                                             for b in got if b.get("line") and not b.get("title")) else []
    if section(blocks, "우발부채 등에 관한 사항" if item == ITEMS[0] else "위험관리 및 파생거래"):
        return []
    chapter, mine, other = (("그 밖에 투자자", r"소송(?:사건|의?현황)|우발(?:채무|부채)", OTHER_LEGAL) if item == ITEMS[0]
                            else ("사업의 내용", r"시장위험|위험관리", OTHER_RISK))
    why = ["같은 항목의 제목이 범위 밖에 남아 있음"] if outside(blocks, got, chapter, mine) else []
    if any((h := heading(b)) and len(h[2]) < 30 and other.search(h[2]) and not re.search("소송|위험", h[2]) for b in got if "text" in b):
        why.append("다른 항목 이름이 든 제목이 안에 있음")
    return why


# ---------- 글 비교 ----------

SPLIT = re.compile(r"(?<=[다음함임됨])\s?\.\s*|(?=\(\*\d{1,2}\)\s?[^\d])|(?=\(\d{1,2}\)\s?[^\d])|(?=[①-⑳])|(?<=\s)(?=[가-하]\.\s)|(?<=\s)(?=\d{1,2}\.\s?[^\d\s])")
NEW_SIM = 0.5     # 작년 모든 문장과 이보다 덜 닮으면 새 글
SHINGLE, HELD = 8, 0.8     # 다만 8글자 조각의 80% 이상이 작년 글 전체에 그대로 있으면 새 글이 아님 (문장을 끊은 자리만 다른 경우)
SCORE_N = 5       # 점수 A는 5글자 조각의 코사인으로 센다. 2글자는 아무 관계 없는 한국어 글도 절반쯤 닮게 나온다
MIN_SCORE = 100   # 어느 해든 글이 이보다 짧으면(띄어쓰기·문장부호 뺀 글자 수) 점수 대신 확인 불가. 문장 두세 개라 하나만 바뀌어도 점수가 크게 뛴다
MIN_ITEMS = 3     # 점수 A의 본문 네 항목 중 점수가 있는 것이 이보다 적으면 회사 점수도 확인 불가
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
    """띄어쓰기·문장부호·괄호를 없애고 숫자를 0으로. 해마다 띄어쓰기가 달라져서 글자 단위로 비교한다."""
    return re.sub(r"\d+", "0", re.sub(r"[\W_]", "", s))


def grams(s, n=3):
    m = mask(s)
    return {m[i:i + n] for i in range(max(1, len(m) - n + 1))}


def shingles(blocks):
    """그 항목의 글 전체(문단과 표의 칸, 전기 표 제외)에 나온 SHINGLE글자 조각."""
    m = mask("".join(t for b in blocks if b.get("period") != "전기" for t in ([b["text"]] if "text" in b else b["cells"])))
    return {m[i:i + SHINGLE] for i in range(len(m) - SHINGLE + 1)}


def unmatched(a, b, whole=frozenset()):
    """a 문장 중 b의 어느 문장과도 NEW_SIM 이상 닮지 않고(3글자 조각 자카드), 다른 해 글 전체(whole)에 그대로 있지도 않은 것."""
    gb = [grams(x) for x in b]
    out = []
    for s in a:
        g, k = grams(s), grams(s, SHINGLE)
        if len(k & whole) >= HELD * len(k):
            continue
        if not any(len(g & h) / len(g | h) >= NEW_SIM for h in gb if min(len(g), len(h)) / max(len(g), len(h)) >= NEW_SIM):
            out.append(s)
    return out


def numbers(texts):
    return {n for t in texts for n in (x.replace(",", "") for x in re.findall(r"\d[\d,]*(?:\.\d+)?", t)) if len(n) >= 4 and not re.fullmatch(r"(19|20)\d\d", n)}


def similarity(a, b):
    """점수 A 재료: 두 해 글 전체의 코사인·자카드 (숫자 가림, SCORE_N글자 조각). 어느 해든 MIN_SCORE글자보다 짧으면 None."""
    if min(sum(len(mask(s)) for s in x) for x in (a, b)) < MIN_SCORE:
        return None

    def count(ss):
        c = Counter()
        for s in ss:
            m = mask(s)
            c.update(m[i:i + SCORE_N] for i in range(len(m) - SCORE_N + 1))
        return c
    x, y = count(a), count(b)
    if not x or not y:
        return None
    dot = sum(v * y[k] for k, v in x.items())
    norm = math.sqrt(sum(v * v for v in x.values()) * sum(v * v for v in y.values()))
    return {"코사인": min(1.0, dot / norm), "자카드": len(x.keys() & y.keys()) / len(x.keys() | y.keys())}


def score_a(res):
    """점수 A = 본문 네 항목의 (1 − 코사인) 평균. 0이면 그대로, 1이면 완전히 다름. 항목이 MIN_ITEMS개보다 적으면 None (확인 불가)."""
    v = [1 - x["닮음"]["코사인"] for (_, place), x in res["항목"].items() if place == "본문" and x.get("닮음")]
    return (sum(v) / len(v), len(v)) if len(v) >= MIN_ITEMS else None


# ---------- 소송 (참고용, 점수에 쓰지 않음: REPORT_CHANGE_PLAN.md 17절) ----------

LEGAL = re.compile(r"소송|피소|제소|계류(?!장|시설)|중재")
CORP = re.compile(r"\(주\)|㈜|주식회사|\(유\)|\s")


def norm(s):
    return CORP.sub("", s)


def side(plaintiff, defendant, company):
    """회사가 피고인가 원고인가. 이름이 안 보이면(예: '코리아신탁 외2') 확인 불가."""
    names = [company] if isinstance(company, str) else company
    for text, who in ((defendant, "피고"), (plaintiff, "원고")):
        if any(named(x, text) for x in names) or SELF.search(text):
            return who
    return UNKNOWN


def named(name, text):
    """text에 이 회사가 나오나. '한국공항'이 '한국공항공사'에 걸리지 않게 이름 앞뒤가 끊기는지 본다."""
    if name in ALIASES:
        return any(x in norm(text).upper() for x in ALIASES[name])
    key = norm(name).upper()
    if len(key) < 2:
        return False
    pat = r"(?<![가-힣A-Z0-9])" + r"\s*".join(map(re.escape, key)) + r"(?=$|[^가-힣A-Z0-9]|(?:외|등|및|과|와|은|는|이|가|을|를|의|에|로)(?![가-힣]{2}))"
    return bool(re.search(pat, re.sub(r"\(주\)|㈜|주식회사|\(유\)", " ", text).upper()))


SELF = re.compile(r"당사(?!자)|당회사|본사|지배기업|지배회사|연결실체|연결회사|연결기업|종속기업|종속회사")
PARTY = re.compile(r"(피고인|피고|원고|피신청인|신청인|채무자|채권자|피청구인|청구인)\s*(?:\([^)]*\))?\s*[:：]")


def parties(text):
    """'원고 : 가 피고(반소원고) : 나' → (원고 쪽 글, 피고 쪽 글)."""
    out = {"원고": [], "피고": []}
    marks = list(PARTY.finditer(text))
    for m, end in zip(marks, [x.start() for x in marks[1:]] + [len(text)]):
        out["피고" if m.group(1).startswith("피") or m.group(1) == "채무자" else "원고"].append(text[m.end():end].strip(" ,-/"))
    return " ".join(out["원고"]), " ".join(out["피고"])


def affiliates(blocks):
    """종속회사 이름들 ('상호 | 설립일 | 주소 | 주요사업' 표). 종속회사가 피고인 소송도 연결 회사의 부담이다."""
    out, table, col = set(), None, None
    for b in blocks:
        if "table" not in b:
            continue
        g = [c.replace(" ", "") for c in b["grid"]]
        if "상호" in g and any(c.startswith(("설립일", "주요사업")) for c in g):
            table, col = b["table"], g.index("상호")
        elif b["table"] == table and col < len(g) and len(norm(g[col])) >= 3 and not b["head"]:
            out.add(g[col])
    return tuple(sorted(out))


CLOSED = re.compile(r"(?:소송|절차|사건|재판)[^.]{0,12}(?:종결|종료)|판결\s?확정|확정\s?판결")
VERTICAL = {"제기일": re.compile(r"소?제기일"), "당사자": re.compile(r"당사자"), "원고": re.compile(r"^원고"), "피고": re.compile(r"^피고"),
            "내용": re.compile(r"소송의?내용|사건내용|청구내용"), "금액": re.compile(r"소송가액|소송금액|청구금액|^소가|소송물가액"),
            "진행": re.compile(r"진행|향후소송일정|대응방안")}


def vertical_cases(rows, company):
    """세로 표: '소제기일 | …', '소송 당사자 | 원고 : 가 피고 : 나', '소송가액 | …' (DART 표준 서식). 아니면 None."""
    marks = []
    for b in rows:
        g = b["grid"]
        label = re.sub(r"\s", "", g[0]) if g else ""
        marks.append(next((k for k, p in VERTICAL.items() if len(label) <= 25 and p.search(label)), None))
    if not ("당사자" in marks or ("원고" in marks and "피고" in marks)) or len(set(marks) - {None}) < 3:
        return None
    out = []
    for col in range(1, max(len(b["grid"]) for b in rows)):
        now = {}
        groups = [now]
        for b, k in zip(rows, marks):
            if k is None or col >= len(b["grid"]):
                continue
            text = b["grid"][col].strip(" -")
            if col > 1 and text == b["grid"][col - 1].strip(" -"):
                continue                       # 가로로 합친 칸
            if k in now and k != "진행":        # 같은 표에 다음 사건
                now = {}
                groups.append(now)
            now[k] = (now.get(k, "") + " " + text).strip()
            now["단위"] = b["unit"]
        for x in groups:
            plain, defend = parties(x.get("당사자", ""))
            plain, defend = plain or x.get("원고", ""), defend or x.get("피고", "")
            if not (plain or defend or x.get("당사자")):
                continue
            who = side(plain, defend, company)
            for amt, flip, unread in case_amounts(x.get("금액", ""), x.get("단위")):
                out.append({"형식": "표", "원고": plain, "피고": defend, "내용": x.get("내용", ""), "제기일": x.get("제기일", ""),
                            "입장": {"피고": "원고", "원고": "피고"}.get(who, who) if flip else who, "금액": amt,
                            "못 읽은 금액": unread, "끝남": bool(CLOSED.search(x.get("진행", "")))})
    return out


def case_amounts(text, unit):
    """소송가액 칸 → [(금액, 반소인가, 못 읽었나)]. '(약 USD …)' 같은 환산값은 뺀다. 반소는 원고와 피고가 뒤바뀐 청구다."""
    t = re.sub(r"\((?:약|한화|원화|환산|≒)[^)]*\)", "", text)
    v = money(t.strip(" -총약"), unit) if t.strip(" -") else None
    if v:
        return [(v, False, False)]
    out = []
    for piece in re.split(r"(?=반소\s*[:：])|(?<=\d)\s+-\s", t):
        flip = piece.strip(" -").startswith("반소")
        out += [(a, flip, False) for a in prose_money(piece)]
    return out or [(None, False, bool(re.search(r"\d", re.sub(r"제?\s?\d+\s?(?:소송|심|차|건)", "", t))))]


def cases(blocks, company):
    """사건 목록. 네 형식을 읽는다: (가) 원고·피고·소송가액 가로 표, (나) XBRL '제소(원고)/피소(피고)' 표, (다) 글, (라) 세로 표."""
    out, header = [], None
    table = None
    counts = {}
    rows = {}
    for b in blocks or []:
        if "table" in b:
            rows.setdefault(b["table"], []).append(b)
    tall = {}
    lead = (UNKNOWN, -9)          # 표 바로 앞 글이 말하는 입장 ('당사가 피고로 계류중인 소송은 다음과 같습니다')
    blocks = blocks or []
    for i, b in enumerate(blocks):
        if b.get("period") == "전기":
            continue
        if "table" in b:
            if b["table"] not in tall:
                tall[b["table"]] = vertical_cases(rows[b["table"]], company)
                out += tall[b["table"]] or []
            if tall[b["table"]] is not None:
                continue
            g = b["grid"]
            joined = "|".join(g)
            if b["table"] != table:
                table, header, start = b["table"], None, i
            if "제소(원고)" in joined or "피소(피고)" in joined:   # (나) 제목 줄
                header = ("xbrl", {i: ("원고" if "원고" in c else "피고") for i, c in enumerate(g) if "(원고)" in c or "(피고)" in c})
                continue
            if any("건수" in c for c in g) and any(re.search("가액|금액", c) for c in g):       # '구분 | 건수 | 소송금액' 합계 표
                header = ("건수", next(i for i, c in enumerate(g) if re.search("가액|금액", c)), next(i for i, c in enumerate(g) if "건수" in c))
                continue
            if header and header[0] == "건수":
                who = re.search(r"원고|제소|피고|피소", g[0])
                if who and max(header[1:]) < len(g) and re.search(r"[1-9]", g[header[2]]):
                    v = money(g[header[1]], b["unit"]) or next(iter(prose_money(g[header[1]])), None)
                    who = "피고" if who.group(0)[0] == "피" else "원고"
                    out.append({"형식": "합계", "원고": "", "피고": "", "내용": f"{who} {g[header[2]]}건", "제기일": "", "입장": who,
                                "금액": v if v and v[1] else None, "못 읽은 금액": v is None and bool(re.search(r"\d", g[header[1]]))})
                continue
            if col := case_columns(g):       # (가) 제목 줄
                header = ("표", col)
                continue
            if header and header[0] == "표":
                c = header[1]
                get = lambda k: g[c[k]] if k in c and c[k] < len(g) else ""      # noqa: E731
                plain, defend = parties(get("당사자"))
                plain, defend = plain or get("원고"), defend or get("피고")
                who = side(plain, defend, company)
                if who == UNKNOWN and lead[1] >= start - 3:
                    who = lead[0]
                elif who == UNKNOWN and bool(plain) != bool(defend) and ("원고" in c) != ("피고" in c):      # 상대방 칸만 있는 표
                    who = "피고" if plain else "원고"
                if max(c.values()) < len(g) and (plain or defend or get("내용")) and not any(
                        re.fullmatch(r"합\s*계|소\s*계|계|-", x) for x in (g[0], plain or defend or get("내용"))) and "해당사항" not in joined.replace(" ", ""):
                    v = money(get("금액"), b["unit"]) or next(iter(prose_money(get("금액"))), None)
                    v = v if v and v[1] else None              # '-'는 0원이 아니라 안 적힘
                    out.append({"형식": "표", "원고": plain, "피고": defend, "내용": get("내용"), "제기일": get("제기일"),
                                "입장": who, "금액": v,
                                "못 읽은 금액": v is None and bool(re.search(r"\d", get("금액"))),
                                "끝남": bool(CLOSED.search(get("진행")))})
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
                out += prose_cases([c for c in b["cells"] if len(c) >= 40], counts, company)
        elif not b.get("title"):
            says = {prose_side(t, company) for t in SPLIT.split(b["text"]) if t and LEGAL.search(t)} & {"피고", "원고"}
            if len(says) == 1 and not ("원고로" in b["text"] and "피고로" in b["text"]):      # 원고·피고를 함께 말하면 표의 입장을 모른다
                lead = (says.pop(), i)
            after = blocks[i + 1] if i + 1 < len(blocks) else {}
            got = prose_cases([b["text"]], counts, company)
            if after.get("table") and vertical_cases(rows[after["table"]], company):      # 표 바로 앞의 '② … 청구소송'은 그 표의 제목
                got = [c for c in got if c["금액"] or c["입장"] != UNKNOWN]
            out += got
    return out, counts


def case_columns(g):
    """가로 표의 제목 줄이면 {원고, 피고, 금액, 내용, 제기일, 진행: 칸 번호}. '피고'만 있는 표도 금액이나 사건 칸이 있으면 읽는다."""
    k = [re.sub(r"\s", "", c) for c in g]
    col = {}
    for i, c in enumerate(k):
        if len(c) > 15:
            continue
        for name, pat in (("원고", r"^원고|\(원고\)$"), ("피고", r"^피고|\(피고\)$"), ("당사자", r"당사자"), ("금액", r"가액|금액|^소가"), ("내용", r"내용|사건명|^사건$"), ("제기일", r"제기일"),
                          ("진행", r"진행|상황|비고")):
            if name not in col and re.search(pat, c):
                col[name] = i
                break
    if "원고" in col and "피고" in col or "당사자" in col and ("금액" in col or "내용" in col):
        return col
    if "금액" not in col or "내용" not in col:
        return None
    return col if "원고" in col or "피고" in col or any(re.search(r"법원|사건번호", c) for c in k) else None


BOILER = re.compile(r"현재 \d심|현재로서는|(?:연결회사|회사|당사|지배기업)는|소송대리인|(?:소송|중재)의 (?:최종 )?결과")


NONE = re.compile(r"해당\s?사항|(?:사건|소송|중재)(?:은|는|이|등은|\s?등은)?\s?없")


def case_key(s):
    """소송 설명에서 '결과를 예측할 수 없다' 같은 상투 문구 앞까지. 사건을 알아보는 부분."""
    key = BOILER.split(s, maxsplit=1)[0]
    return key if len(mask(key)) >= 10 else s


LISTED = re.compile(r"(?<=\s)(?=\d{1,2}\)\s?[가-힣])")       # '… 해당사항 없음" 5) 그 밖의 우발부채 등 …'
OTHER_DEFENDANT = re.compile(r"([^\s,]+)(?:을|를) (?:피고로|상대로)")


def prose_side(s, company=()):
    """글 한 문장에서 회사의 입장. 회사가 아닌 곳을 피고로 한 남의 소송이면 '제3자', 모르면 확인 불가."""
    if re.search(r"피소|(?<![을를] )피고로|피고인 (?:사건|소송)", s):
        return "피고"
    names = [company] if isinstance(company, str) else company
    m = OTHER_DEFENDANT.search(s)
    if m and "원고로" not in s:
        ours = SELF.search(m.group(1)) or m.group(1).endswith("회사") or any(named(n, m.group(1)) for n in names)
        if ours:
            return "피고"
        if "피고로" in m.group(0):
            return "제3자"
        return "원고" if re.match(r"\W*(?:\(\d+\)|[가-하]\.)?\s*(?:당기말 현재 )?(?:당사|회사|연결\S+|지배\S+)(?:는|은|가)", s) else UNKNOWN
    return "원고" if re.search(r"원고로|원고인 (?:사건|소송)|제소하", s) else UNKNOWN


def two_sides(s):
    """'원고로 2건(100백만원), 피고로 3건(200백만원)' → [(원고, 금액), (피고, 금액)]. 어느 쪽 금액인지 분명할 때만."""
    marks = list(re.finditer(r"(원고|피고)(?:으)?로|(제소|피소)", s))
    order = ["피고" if m.group(1) == "피고" or m.group(2) == "피소" else "원고" for m in marks]
    if len(set(order)) != 2:
        return []
    ends = [m.start() for m in marks[1:]] + [len(s)]
    each = [prose_money(s[m.start():e]) for m, e in zip(marks, ends)]
    if "각각" in s and len(order) == 2 and len(prose_money(s)) == 2:
        return list(zip(order, prose_money(s)))
    if len(order) == 2 and all(len(x) == 1 for x in each):
        return [(w, x[0]) for w, x in zip(order, each)]
    return []


def prose_cases(texts, counts=None, company=()):
    """글 속 사건 (금액이 없으면 금액 None). 정책 설명·'해당사항 없음'은 뺀다."""
    out = []
    listed = None          # '피소되어 … 소송사건은 3건입니다' 뒤의 ①②③은 같은 입장
    for s in (y for t in texts for x in SPLIT.split(t) if x for y in LISTED.split(x)):
        numbered = listed and re.match(r"[①-⑳]", s)
        if not LEGAL.search(s) or NONE.search(s) or "소송충당부채 등을 인식" in s:
            continue
        if re.search(r"(?:다음|아래|하기)[와의]?\s?(?:표)?[와과]?\s?같", s) and not prose_money(s):
            continue                   # '소송사건은 다음과 같습니다' 는 뒤에 나올 표의 머리말
        if len(mask(BOILER.split(s, maxsplit=1)[0])) < 10 and not re.search(r"소송\s?가액|소송\s?금액|피소|피고로", s):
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
        who = prose_side(s, company)
        if numbered and who == UNKNOWN:
            who = listed
        both = two_sides(s)
        if both:
            out += [{"형식": "글", "원고": "", "피고": "", "내용": f"{w}: {s}", "제기일": "", "입장": w, "금액": a, "끝남": False} for w, a in both]
            continue
        amts = prose_money(s) or [None]
        settled = bool(re.search(r"합의(?:하였|했|에 따라)|종결(?:되|하기로|하였)|취하(?:되|하였)", s))
        if not re.search(r"소송\s?가액|소송\s?금액|청구\s?금액|청구액|소가", s) and (settled or re.search(r"충당부채|계상|지급 완료", s)):
            amts = [None]              # 합의금이나 충당부채로 잡은 금액
        if who == UNKNOWN and amts == [None] and out and out[-1]["형식"] == "글":
            continue                   # 앞 소송의 경과를 이어서 설명하는 문장
        for a in amts:
            out.append({"형식": "글", "원고": "", "피고": "", "내용": s, "제기일": "", "입장": who, "금액": a, "끝남": settled})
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
        x, y = (re.findall(r"\d+", c["제기일"])[:3] for c in (a, b))
        if [int(i) for i in x[:len(y)]] != [int(i) for i in y[:len(x)]]:        # '2014.12.01' = '2014. 12. 1.' = '2014.12'
            # 상고하면서 날짜를 바꿔 적기도 한다. 내용 설명이 길고 비슷할 때만 같은 소송으로 본다
            return min(len(mask(c["내용"])) for c in (a, b)) >= 15 and alike(["내용"]) >= 0.6 and alike(["원고", "피고"]) >= NEW_SIM
        other = {"피고": ["원고"], "원고": ["피고"]}.get(a["입장"] if a["입장"] == b["입장"] else "", ["원고", "피고"])
        near = a["금액"] and b["금액"] and a["금액"][0] == b["금액"][0] and \
            0.7 <= a["금액"][1] / max(1, b["금액"][1]) <= 1.4
        if not any(norm(c[k]) for c in (a, b) for k in other):      # 상대방 이름이 두 해 모두 없음
            return alike(["피고", "원고", "내용"]) >= NEW_SIM
        return alike(other) >= 0.3 or bool(near)     # 제기일이 같으면 상대방 이름이나 금액이 비슷한지만 확인 (KIPIC = Kuwait Integrated …)
    if bool(a["원고"]) != bool(b["원고"]) or bool(a["피고"]) != bool(b["피고"]):     # 한 해의 표에만 원고(피고) 칸이 있음
        keys = [k for k in ("원고", "피고", "내용") if a[k] and b[k]]
        x, y = ({norm(c[k])[i:i + 2] for k in keys for i in range(len(norm(c[k])) - 1)} for c in (a, b))
        return "내용" in keys and len(x & y) / max(1, min(len(x), len(y))) >= 0.7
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


def live(c):
    """남아 있는 회사 소송인가. 끝난 소송과 남의 소송은 금액에 넣지 않는다."""
    return not c.get("끝남") and c["입장"] != "제3자"


def exposure_text(res, new_only=False):
    """소송 금액 한 줄. 못 읽음(확인 불가), 소송 없음, 금액이 안 적힘을 서로 다른 말로 적는다. 빈 결과를 '없음'으로 바꾸지 않는다."""
    fx, eq = res["환율"], res["자본총계"]
    read = {k: x for k, x in res["소송"].items() if x is not None}
    missed = [k for k, x in res["소송"].items() if x is None]
    if not read:
        return f"{UNKNOWN} (소송 부분을 못 읽음)"
    tail = f" (※ {missed[0]}은 못 읽음)" if missed else ""
    found = [c for x in read.values() for c in x["사건"]]
    rows = [c for c in found if live(c)]
    if new_only:
        if rows and all(c["비교"] == UNKNOWN for c in rows):
            return f"{UNKNOWN} (작년 소송 부분을 못 읽어 새 소송인지 모름)"
        rows = [c for c in rows if c["비교"] == "새로 나옴"]
    blind = sum(bool(c.get("못 읽은 금액")) for c in rows)
    e = {k: v for k, v in exposure(res, new_only).items() if v}
    if e:
        return ", ".join(f"{who} {won((cur, v), fx)} 자본의 {pct((cur, v), eq, fx)}" for (who, cur), v in sorted(e.items())) + (
            f" (※ 금액을 읽지 못한 소송 {blind}건은 빠짐)" if blind else "") + tail
    if blind:
        return f"{UNKNOWN} (금액 칸에 글자가 있으나 읽지 못함)"
    if rows:
        return "금액이 적혀 있지 않음" + tail
    if found:
        return ("새 소송 없음" if new_only else "남은 소송 없음 (적힌 소송은 모두 끝났거나 남의 소송)") + tail
    words = [x["말"] for x in read.values()]
    if res.get("다른 소송 글") or any(UNKNOWN in w for w in words):
        return f"{UNKNOWN} (소송 글이 있으나 사건으로 읽지 못함)"
    if any("없음" in w for w in words):
        return "소송 없음 (회사가 없다고 적음)" + tail
    return f"{UNKNOWN} ({missed[0]}을 못 읽음)" if missed else "소송을 언급하지 않음"


def exposure(res, new_only=False):
    """남아 있는 소송의 크기 {(부담/원고/확인 불가, 통화): 금액}. 바뀐 것만이 아니라 기존 소송도 센다.
    '부담' = 피고 + 세금 부과를 다투는 원고 소송 (burden).
    '합계' 문장이 있으면 그것을, 없으면 사건을 더한다. 본문과 주석은 같은 소송을 두 번 적으므로 더하지 않고 큰 쪽을 쓴다."""
    out = {}
    for x in res["소송"].values():
        rows = x["사건"] if x else []
        moved = []
        if new_only:
            rows = [c for c in rows if c["비교"] == "새로 나옴" and c["형식"] != "합계" and live(c)]
        elif any(c["형식"] == "합계" for c in rows):      # 원고 합계 안의 세금 소송은 부담으로 옮긴다
            moved = [c for c in rows if c["형식"] == "표" and c["입장"] == "원고" and burden(c) and c["금액"]]
            rows = [c for c in rows if c["형식"] == "합계"]
        else:
            rows = [c for c in rows if live(c)]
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

def signed(text, unit):
    """재무제표 칸의 금액(원). 괄호와 △는 음수."""
    t = text.strip()
    neg = bool(re.match(r"^(?:[△▲-]|\()", t))
    v = money(t.strip("△▲-() "), unit)
    return None if v is None else -v[1] if neg else v[1]


def row_name(b):
    """재무제표 줄 이름: 'Ⅲ. 자 본 총 계' → '자본총계'."""
    return re.sub(r"^[\dIVXⅠ-Ⅻ]+[.)]|\s", "", b["grid"][0].strip()) if b["grid"] else ""


def equity(blocks):
    """(원, 연결/별도). 재무상태표의 '자본총계' 당기말. 못 찾으면 None.
    칸 순서를 믿지 않고(주석 번호 칸이 끼는 표가 있음), 요약재무정보의 자본총계와 같거나 자산총계−부채총계와 같은 칸만 쓴다."""
    total = re.compile(r"자본(?:의)?총계")
    short = []
    for b in blocks:
        if "table" in b and any("요약" in t for t in b["path"]) and total.fullmatch(row_name(b)):
            v = next((x for c in b["grid"][1:] if (x := signed(c, b["unit"])) is not None), None)
            if v is not None:
                short.append((v, unit_size(b["unit"])))
    for name, new, old in (("연결", r"^\d+-1\. 연결 재무상태표", r"^\d+\. 연결재무제표$"), ("별도", r"^\d+-1\. 재무상태표", r"^\d+\. 재무제표$")):
        table, seen = None, {}
        for b in blocks:
            if "table" not in b or not b["path"] or not (re.search(new, b["path"][-1]) or re.search(old, b["path"][-1])):
                continue
            if b["table"] != table:
                table, seen = b["table"], {}
            k = row_name(b)
            if k in ("자산총계", "부채총계"):
                seen[k] = b
            if not total.fullmatch(k):
                continue
            for i, c in enumerate(b["grid"][1:], 1):
                v = signed(c, b["unit"])
                if v is None:
                    continue
                if any(abs(v - x) <= size for x, size in short):
                    return v, name
                side_by = [signed(seen[x]["grid"][i], b["unit"]) if x in seen and i < len(seen[x]["grid"]) else None for x in ("자산총계", "부채총계")]
                if None not in side_by and abs(side_by[0] - side_by[1] - v) <= 2 * unit_size(b["unit"]):
                    return v, name
    return None


def unit_size(unit):
    return next((m for w, m in UNIT_WORDS if w in (unit or "").replace(" ", "")), 1)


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
    if re.search(r"소송(?:(?!견질|어음|보증|채무|영향|결과|예측|금액|가액|\d\)|\.).){0,50}?(?:해당\s?사항|없(?:음|습|으|다))", text):
        return "회사가 '없음'이라고 적음"
    return f"소송이 적혀 있으나 읽지 못함 ({UNKNOWN})" if re.search(r"계류\s?중|피소|제소|소송", text) else "소송을 언급하지 않음"


STRONG = re.compile(r"소송가액|소송금액|소송충당부채\s?\(?\s?[\d,]{4,}|피소되|계류\s?중인 (?:중요한 )?소송|소송이 (?:진행|계류)|피고로|피고인 사건")


def legal_elsewhere(blocks):
    """사건을 하나도 못 찾았을 때, 주석과 '그 밖에 투자자…' 장 전체에 소송 글이 남아 있는지. 있으면 '없음'이라고 하지 않는다."""
    where = notes(blocks)[0] + [b for b in blocks if b["path"] and "그 밖에 투자자" in b["path"][0]]
    return [s for b in where for t in ([b["text"]] if "text" in b else b["cells"]) for s in SPLIT.split(t)
            if s and STRONG.search(s) and not NONE.search(s)]


def exec_change(ea, eb):
    """이름+출생년월로 같은 사람을 찾는다. 이름은 같은데 출생년월만 다르면 표기 차이일 수 있어 따로 적는다."""
    come, gone = eb.keys() - ea.keys(), ea.keys() - eb.keys()
    odd = {n for n, _ in come} & {n for n, _ in gone}
    return {"새 임원": sorted({(n, *eb[(n, y)]) for n, y in come if n not in odd}),
            "나간 임원": sorted({(n, *ea[(n, y)]) for n, y in gone if n not in odd}),
            "직위 변경": sorted((k[0], ea[k][0], eb[k][0]) for k in ea.keys() & eb.keys()
                            if ea[k][0] != eb[k][0] and (ea[k][0] != eb[k][1] and eb[k][0] != ea[k][1]
                                                         or ("대표" in ea[k][0]) != ("대표" in eb[k][0]))),   # '사외이사'를 등기 칸으로 옮겨 적은 것은 변경이 아님
            "출생년월이 다른 같은 이름": sorted(odd)}


def xbrl(blocks):
    return any("_" in c for b in blocks for c in b.get("codes", ()))


def compare(old, new, company, year=YEARS[1], rates=None):
    """작년·올해 블록 → 결과 dict. 못 찾은 것은 '변화 없음'이 아니라 '확인 불가'."""
    company = tuple([company] if isinstance(company, str) else company)
    was, company = company + affiliates(old), company + affiliates(new)
    res = {"환율": rates or {}, "항목": {}, "자본총계": equity(new), "작년 자본총계": equity(old)}
    do, dn = {}, {}
    io, in_ = item_blocks(old, do), item_blocks(new, dn)
    for item in ITEMS:
        for place in in_[item]:
            a, b = io[item][place], in_[item][place]
            if a is None or b is None:
                res["항목"][(item, place)] = {"상태": UNKNOWN, "이유": "작년" * (a is None) + "·" * (a is None and b is None)
                                          + "올해" * (b is None) + " 보고서에서 못 찾음"}
                continue
            sa, sb = sentences(a), sentences(b)
            la, lb = (sum(len(mask(s)) for s in x) for x in (sa, sb))
            far = max(la, lb) > LONG_GAP * min(la, lb)
            why = [f"{when} {w}" for when, d, bl, got in (("작년", do, old, a), ("올해", dn, new, b))
                   for w in d.get((item, place), []) + (recheck(bl, got, item, place) if far else [])]
            if why:
                res["항목"][(item, place)] = {"상태": UNKNOWN, "이유": "읽은 범위가 수상함: " + ", ".join(why)}
                continue
            if not sa or not sb:
                res["항목"][(item, place)] = {"상태": "글 없음", "이유": "제목은 있으나 비교할 문장이 없음 (표만 있거나 해당사항 없음)"}
                continue
            res["항목"][(item, place)] = {
                "상태": "비교함", "문장": (len(sa), len(sb)), "새 글": unmatched(sb, sa, shingles(a)), "사라진 글": unmatched(sa, sb, shingles(b)),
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
        ca, _ = cases(a, was)
        cb, n = cases(b, company)
        for c in cb:
            match = [x for x in ca if same_case(c, x)]
            if a is None:
                c["비교"] = UNKNOWN
            elif match:
                before = min(match, key=lambda x: (x["금액"] != c["금액"], x["입장"] != c["입장"]))["금액"]
                c["비교"] = "기존" if before == c["금액"] else "기존, 금액 바뀜" if before else "기존, 금액 처음 나옴"
            elif (y := re.match(r"(\d{4})", c["제기일"])) and int(y.group(1)) < year:
                c["비교"] = "새로 나옴"
                c["메모"] = "제기는 그 전 해"      # 공시 기준 금액을 넘었거나 작년에 빠졌던 것
            else:
                c["비교"] = "작년에 같은 형식 없음" if c["형식"] == "xbrl" and not any(x["형식"] == "xbrl" for x in ca) else "새로 나옴"
        res["소송"][place] = {"사건": cb, "말": legal_word(b, cb), "건수": n, "사라짐": [x for x in ca if not any(same_case(c, x) for c in cb)]}
    res["다른 소송 글"] = [] if any(x and x["사건"] for x in res["소송"].values()) else legal_elsewhere(new)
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


def decode(data, what=""):
    """머리말의 encoding은 믿지 않는다 (2018~2022년 접수분은 UTF-8이라고 적고 CP949로 저장됨).
    한 글자도 틀리지 않게 읽히는 쪽을 쓰고, 둘 다 안 되면 멈춘다. 깨진 글자로 계속하지 않는다."""
    for enc in ("utf-8", "cp949"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            pass
    raise ValueError(f"글자를 읽을 수 없습니다 (UTF-8도 CP949도 아님): {what}")


def read_xml(code, year, row):
    name = f"{code}_{year}_{row['rcept_no']}.xml"
    with open(os.path.join(CACHE, name), "rb") as r:
        return decode(r.read(), name)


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
    if code not in COMPANIES:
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
              f"새 숫자 {len(x['새 숫자'])}, " + (f"바뀐 정도 {1 - s['코사인']:.3f}, 자카드 {s['자카드']:.3f}" if s else f"바뀐 정도 {UNKNOWN} (한 해라도 {MIN_SCORE}글자 미만)")
              + (" ※ 주석 형식이 바뀌어 글 비교를 믿기 어려움" if x["형식 바뀜"] else ""))
        if full:
            for t in x["새 글"]:
                print("    + " + t[:220])
            for t in x["사라진 글"]:
                print("    - " + t[:220])
    a = score_a(r)
    print(f"[점수 A] {f'{a[0]:.3f} (본문 {a[1]}개 항목)' if a else UNKNOWN}")
    print(f"[임원] {r['임원'] if r['임원'] else UNKNOWN}")
    print("[소송] 참고용, 점수에 쓰지 않음")
    for place, x in r["소송"].items():
        if x is None:
            print(f"[소송/{place}] {UNKNOWN}")
            continue
        print(f"[소송/{place}] {x['말']}, {len(x['사건'])}줄, 건수 표시 {x['건수'] or '-'}, 사라짐 {len(x['사라짐'])}")
        for c in x["사건"]:
            if full or c["비교"] != "기존":
                who = c["입장"] + ("(세금: 부담)" if c["입장"] == "원고" and burden(c) else "") + (" 끝남" if c.get("끝남") else "")
                print(f"    {c['비교']}{' (' + c['메모'] + ')' if c.get('메모') else ''} | {who} | {won(c['금액'], fx)} | "
                      f"자본 대비 {pct(c['금액'], eq, fx)} | {c['제기일']} "
                      f"{(c['원고'] + '→' + c['피고'] + ' ') if c['원고'] else ''}{c['내용'][:110]}")
    for label, only in (("남아 있는 소송 전체", False), ("새로 나온 소송", True)):
        print(f"[{label}] {exposure_text(r, only)}")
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
    ap.add_argument("--fetch-new", action="store_true", help="합격선 시험 5곳의 옛 보고서 받기")
    ap.add_argument("--new", action="store_true", help="합격선 시험 5곳의 옛 보고서 비교")
    ap.add_argument("--fetch-text", action="store_true", help="글 비교 시험 5곳의 옛 보고서 받기")
    ap.add_argument("--text", action="store_true", help="글 비교 시험 5곳의 옛 보고서 비교")
    ap.add_argument("--fetch-last", action="store_true", help="마지막 글 비교 시험 10곳의 옛 보고서 받기")
    ap.add_argument("--last", action="store_true", help="마지막 글 비교 시험 10곳의 옛 보고서 비교")
    ap.add_argument("--check", action="store_true", help="티에이치엔 정답 확인")
    ap.add_argument("--full", action="store_true", help="새 글·사라진 글 원문까지")
    ap.add_argument("--code", choices=list(ALL_COMPANIES), help="한 회사만")
    args = ap.parse_args()
    if args.fetch or args.fetch_old or args.fetch_new or args.fetch_text or args.fetch_last:
        try:
            fetch_all() if args.fetch else fetch_old(LAST_COMPANIES if args.fetch_last else TEXT_COMPANIES if args.fetch_text else NEW_COMPANIES if args.fetch_new else OLD_COMPANIES)
        except FetchError as e:
            sys.exit(str(e))
    elif args.check:
        sys.exit(0 if check_thn() else 1)
    elif args.old or args.new or args.text or args.last:
        for c in ([args.code] if args.code else LAST_COMPANIES if args.last else TEXT_COMPANIES if args.text else NEW_COMPANIES if args.new else OLD_COMPANIES):
            for pair in OLD_PAIRS:
                if all(filings(c, y) for y in pair):
                    show(c, args.full, pair)
                else:
                    print(f"\n=== {ALL_COMPANIES[c][1]} {pair[0]}→{pair[1]}: 보고서 없음")
    else:
        for c in ([args.code] if args.code else COMPANIES):
            show(c, args.full)
