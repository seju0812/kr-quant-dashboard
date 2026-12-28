"""총이익 ÷ 자산총계 자료 시험 (PROFIT_PLAN.md). DART만 쓴다. 주가와 수익률은 읽지 않는다.

  점수 = 매출총이익 ÷ 자산총계. 매출총이익이 없으면 매출액 − 매출원가. 매출원가를 따로 적지 않으면 '확인 불가'.
  python profit_data.py --fetch   시험 30곳(PICKS) 자료 받기 (요청 수를 profit_cache/requests2.txt에 적고 LIMIT에서 멈춤)
  python profit_data.py --run     60칸 계산해서 profit_test.csv에 저장
"""
import argparse
import csv
import glob
import gzip
import json
import os
import re
import sys
import zipfile
import io

import report_change as rc

HERE = os.path.dirname(os.path.abspath(__file__))
CACHE = os.path.join(HERE, "profit_cache")       # 이번에 받은 것. git에 올리지 않음
OLD_CACHE = os.path.join(HERE, "dart_cache")     # 전에 받아 둔 재무제표 (읽기만)
LIMIT = 245                                      # 이번 작업에서 쓸 DART 요청 수
UNKNOWN = "확인 불가"
NO_COGS, NO_API, GONE, OTHER = "매출원가 없음", "API에 자료 없음", "상장폐지", "기타"

GROSS = {"매출총이익", "매출총손익", "매출총손실"}
SALES = {"매출액", "매출", "수익(매출액)", "매출및지분법손익", "영업수익"}
COGS = {"매출원가"}
ASSETS = {"자산총계", "총자산", "자산"}


# ---------- 계산 ----------

def plain(name):
    """계정 이름에서 띄어쓰기, 앞 번호(Ⅲ. III. 3.), 뒤의 (손실)·(주석…)을 뗀다. '수익(매출액)'은 그대로."""
    s = re.sub(r"\s", "", name or "")
    s = re.sub(r"^(?:[ⅠⅡⅢⅣⅤⅥⅦⅧⅨⅩIVX]+|\d{1,2})[.．)]", "", s)
    return re.sub(r"\((?:손실|주석?[\d,.~주석]*|연결)\)", "", s)


def amount(row):
    t = (row.get("thstrm_amount") or "").replace(",", "").strip()
    return int(t) if re.fullmatch(r"-?\d+", t) else None


def pick(rows, statements, names):
    """이름이 names인 줄의 금액들 (겹치면 하나로). 손익계산서(IS)에 있으면 포괄손익계산서(CIS)는 보지 않는다."""
    for sj in statements:
        got = {v for r in rows if r["sj_div"] == sj and plain(r["account_nm"]) in names and (v := amount(r)) is not None}
        if got:
            return got
    return set()


def near(a, b):
    """표시 단위(백만원) 반올림만큼은 같다고 본다."""
    return abs(a - b) <= max(2_000_000, abs(b) * 1e-6)


def is_financial(rows):
    """그해 재무상태표에 유동자산 구분이 없으면 금융업으로 본다 (업종 코드의 지금 값을 쓰지 않으려고)."""
    bs = [r for r in rows if r["sj_div"] == "BS"]
    return bool(bs) and not any(re.sub(r"\s", "", r["account_nm"]).endswith("유동자산") for r in bs)


def measure(rows):
    """재무제표 줄 → {"상태", "이유", "총이익", "자산", "방법", "재료"}. 이상하면 채우지 않고 확인 불가."""
    def no(kind, why):
        return {"상태": UNKNOWN, "이유": kind, "설명": why}
    if not rows:
        return no(NO_API, "재무제표 줄이 없음")
    a = pick(rows, ("BS",), ASSETS)
    if len(a) != 1:
        return no(OTHER, f"자산총계가 {len(a)}개")
    assets = a.pop()
    debt, eq = pick(rows, ("BS",), {"부채총계"}), pick(rows, ("BS",), {"자본총계"})
    if len(debt) == 1 and len(eq) == 1 and not near(assets, min(debt) + min(eq)):
        return no(OTHER, "자산총계가 부채총계+자본총계와 다름")
    if assets <= 0:
        return no(OTHER, "자산총계가 0 이하")
    income = ("IS", "CIS")
    gross, sales, cogs = pick(rows, income, GROSS), pick(rows, income, SALES), pick(rows, income, COGS)
    if len(gross) > 1 or len(sales) > 1 or len(cogs) > 1:
        return no(OTHER, "같은 이름의 다른 금액이 여럿")
    diff = min(sales) - abs(min(cogs)) if sales and cogs else None
    if gross:
        g = min(gross)
        if diff is not None and not near(g, diff):
            if not near(-g, diff):            # '매출총손실'을 양수로 적은 경우만 부호를 바꾼다
                return no(OTHER, "매출총이익이 매출액−매출원가와 다름")
            g = -g
        used, how = [("총이익", abs(g))], "매출총이익"
    elif not cogs:
        return no(NO_COGS, "매출총이익도 매출원가도 없음")
    elif diff is None:
        return no(OTHER, "매출원가는 있으나 매출액을 못 찾음")
    else:
        g, how, used = diff, "매출액-매출원가", [("매출액", abs(min(sales))), ("매출원가", abs(min(cogs)))]
    return {"상태": "찾음", "총이익": g, "자산": assets, "방법": how, "재료": used + [("자산총계", assets)]}


# ---------- 처음 낸 보고서의 원문 읽기 ----------

SECTION = re.compile(r"[\d.\-]*(연결)?(?:재무제표|재무상태표|(?:포괄)?손익계산서(?:[및와/,]?(?:연결)?포괄손익계산서)?)")
TERM = re.compile(r"(?:제)?(\d{1,3})\(?[당전]{0,3}\)?기")
YEAR = re.compile(r"(20\d\d)[.년/-]")
MAX_WON = 10**15                        # 자산이 1,000조 원을 넘으면 단위를 잘못 읽은 것으로 본다


def current_columns(rows):
    """표 제목 줄에서 이번 사업연도(가장 큰 '제 N 기', 없으면 가장 늦은 해)의 칸 번호들. 모르면 []."""
    head = []
    for r in rows:
        g = r["grid"]
        if g and re.search(r"[가-힣]", g[0]) and not re.search(r"과목|구분|계정", g[0]) and any(re.search(r"\d", c) for c in g[1:]) \
                and not any(TERM.search(re.sub(r"\s", "", c)) for c in g):
            break
        head.append(g)
    else:
        return []
    for rule in (TERM, YEAR):
        at = {}
        for g in head:
            for i, c in enumerate(g[1:], 1):
                if (m := rule.search(re.sub(r"\s", "", c))) and i not in at:
                    at[i] = int(m.group(1))
        if at:
            return [i for i, n in at.items() if n == max(at.values())]
    return []


def document_rows(blocks):
    """원문의 재무제표 → {"연결": 줄 목록, "별도": 줄 목록}. 그 재무제표가 원문에 없으면 None, 있는데 못 읽으면 [].
    줄은 API와 같은 모양이라 measure로 똑같이 계산한다. 이번 사업연도의 칸을 제목으로 고르고, 금액이 하나로 정해지는 줄만 쓴다."""
    out = {"연결": None, "별도": None}
    tables = {}
    for b in blocks:
        if "table" in b and b["path"] and (m := SECTION.fullmatch(re.sub(r"\s", "", b["path"][-1]))):
            tables.setdefault(b["table"], ("연결" if m.group(1) else "별도", []))[1].append(b)
    for kind, rows in tables.values():
        if sum(any(re.search(r"\d,\d{3}|\d{4}", c) for c in r["grid"][1:]) for r in rows) < 3:
            continue                    # '해당사항 없음'이나 단위만 적힌 표
        if out[kind] is None:
            out[kind] = []
        names = {plain(r["grid"][0]) for r in rows if r["grid"]}
        sj = "BS" if names & ASSETS and "부채총계" in names else "IS" if names & (GROSS | COGS | SALES) else None
        cols = current_columns(rows)
        if not sj or not cols:
            continue
        for r in rows:
            if not r["grid"] or not any(w in (r["unit"] or "").replace(" ", "") for w in ("백만원", "천원", "억원", "원")):
                continue
            got = {v for i in cols if i < len(r["grid"]) and (v := rc.signed(r["grid"][i], r["unit"])) is not None}
            if len(got) == 1:
                out[kind].append({"sj_div": sj, "account_nm": r["grid"][0], "thstrm_amount": str(round(got.pop()))})
    return out


def read_document(blocks):
    """처음 낸 원문의 점수 재료. 연결이 있으면 연결, 없으면 별도. 확실하지 않으면 확인 불가."""
    docs = document_rows(blocks)
    kind = "연결" if docs["연결"] is not None else "별도"
    rows = docs[kind]
    if not rows:
        return {"상태": UNKNOWN, "이유": OTHER, "설명": "처음 낸 원문의 재무제표를 읽지 못함"}, kind
    m = measure(rows)
    if m["상태"] == "찾음":
        if not all(len(pick(rows, ("BS",), {w})) == 1 for w in ("부채총계", "자본총계")):
            m = {"상태": UNKNOWN, "이유": OTHER, "설명": "원문의 자산총계를 부채+자본으로 확인하지 못함"}
        elif m["자산"] > MAX_WON:
            m = {"상태": UNKNOWN, "이유": OTHER, "설명": "원문의 단위가 이상함"}
    return m, kind


def score(rows, fs, api_no, first_no, blocks=None):
    """(결과, 연결/별도, 자료). 처음 낸 보고서의 숫자만 쓴다.
    API 자료가 처음 낸 보고서의 연결이면 그대로 쓴다. 정정본이면 처음 낸 원문을 읽는다.
    API에 별도만 있으면 원문에 연결이 있는지 보고, 있으면 원문의 연결을 읽는다."""
    kind = {"CFS": "연결", "OFS": "별도"}.get(fs, "")
    if not rows or (api_no == first_no and fs == "CFS"):
        return measure(rows), kind, "API"
    if first_no is None or blocks is None:
        return {"상태": UNKNOWN, "이유": OTHER, "설명": "처음 낸 보고서를 확인하지 못함"}, kind, ""
    if api_no == first_no and document_rows(blocks)["연결"] is None:
        return measure(rows), kind, "API"
    return *read_document(blocks), "처음 낸 원문"


def first_filing(items, year):
    """그 사업연도(12월 결산)에 처음 낸 사업보고서.
    '[첨부추가]'와 '[첨부정정]'은 본문 숫자가 그대로인 보고서라 함께 본다 (처음 것이 목록에서 사라지고 이것만 남는 회사가 있음).
    '[기재정정]'은 쓰지 않는다. 그보다 앞선 보고서가 없으면 처음 숫자를 알 수 없으므로 None.
    사는 날은 여기서 고른 보고서의 접수일(rcept_dt)로 정한다."""
    at = [x for x in items if re.fullmatch(rf"(?:\[[^\]]+\])?사업보고서\s*\({year}\.12\)", x["report_nm"].strip())]
    if not at:
        return None
    x = min(at, key=lambda x: x["rcept_no"])
    return x if re.match(r"사업보고서|\[첨부(?:추가|정정)\]", x["report_nm"].strip()) else None


# ---------- 금융감독원 일괄 파일과 제외 규칙 (PROFIT_PLAN.md 5·14절) ----------

BULK = os.path.join(CACHE, "bulk")
FIN_FORMS = ("금융기타", "보험", "은행", "증권")      # 2023 사업연도부터 따로 나온 금융업 양식 파일
SPAC = re.compile(r"스팩|SPAC|기업인수목적", re.I)
REIT = re.compile(r"(?<![메블])리츠(?:코크렙)?(?:\(주\))?$|부동산투자|위탁관리|기업구조조정부동산|선박투자|인프라투융자|투자회사")
FIN_NAME = re.compile(r"금융지주|금융그룹|은행|증권|생명보험|손해보험|화재해상보험|캐피탈")


def current_range(head, balance):
    """일괄 파일 머리글에서 당기 칸의 범위. 2015~2022 손익 파일은 당기가 '빈칸, 당기'로 나뉘고 2023년부터는 한 칸이다."""
    start = head.index("항목명") + 1
    if not balance and head[start] == "":
        return start, head.index("당기") + 1
    if head[start] != "당기":
        raise ValueError("일괄 파일의 머리글이 다름")
    return start, start + 1


def read_bulk(year):
    """(줄, 회사). 줄 {(종목코드, CFS/OFS): API 모양의 줄 목록}, 회사 {종목코드: {이름, 업종, 양식}}. 12월 결산만.
    이름과 업종은 보고서를 낼 때의 값이다. 숫자는 정정된 것일 수 있다."""
    rows, info = {}, {}
    for kind in ("BS", "PL"):
        paths = glob.glob(os.path.join(BULK, f"{year}_4Q_{kind}_*.zip"))
        if len(paths) != 1:
            raise FileNotFoundError(f"{year} {kind} 일괄 파일 {len(paths)}개")
        with zipfile.ZipFile(paths[0]) as zf:
            for item in zf.infolist():
                name = item.filename if item.flag_bits & 0x800 else item.filename.encode("cp437").decode("cp949")
                lines = zf.read(item).decode("cp949").splitlines()
                a, b = current_range([x.strip() for x in lines[0].split("\t")], kind == "BS")
                fs = "CFS" if "연결" in name else "OFS"
                sj = "BS" if kind == "BS" else "CIS" if "포괄" in name else "IS"
                form = next((w for w in FIN_FORMS if w in name), "")
                for line in lines[1:]:
                    c = line.split("\t")
                    if c[7] != f"{year}-12-31":
                        continue
                    code = c[1].strip("[] ")
                    value = next((x.strip() for x in c[a:b] if x.strip()), "")
                    rows.setdefault((code, fs), []).append({"sj_div": sj, "account_nm": c[11].strip(), "thstrm_amount": value})
                    old = info.get(code, {"양식": ""})
                    info[code] = {"이름": c[2], "업종": c[4], "양식": form or old["양식"]}
    return rows, info


def excluded(code, name, industry="", form="", rows=()):
    """그해 자료로만 판단한 제외 이유. 없으면 "".
    name과 industry는 그해 보고서를 낼 때의 값, rows는 그해 재무상태표가 든 줄. 업종을 모르면(일괄 파일에 없는 회사) industry는 ""."""
    if not code.endswith("0"):
        return "우선주"
    if code.startswith("9"):
        return "외국 회사"
    if SPAC.search(name):
        return "스팩"
    if REIT.search(name):
        return "리츠·투자회사"
    if form or industry[:2] in ("65", "66") or (industry[:2] == "64" and industry[:3] != "649"):
        return "금융업"
    if industry[:3] == "649" or not industry:       # 일반 지주회사는 남기고 금융지주는 뺀다
        if FIN_NAME.search(name) or is_financial(rows):
            return "금융업"
    return ""


# ---------- 회사 뽑기 (PROFIT_PLAN.md 7절) ----------

SEED = 20270104                           # 첫 시험은 20261231
TARGETS = (2016, 2023)                    # 사업연도
YEARS = range(2015, 2026)                 # 자료가 있을 수 있는 사업연도
NOW = "20261130"
NOT_COMPANY = re.compile(r"스팩|기업인수목적|리츠|부동산투자|위탁관리|인프라|선박투자|증권|은행|보험|생명|화재|카드|캐피탈|금융지주")
PER_GROUP, POOL = 6, 12
PICKS = os.path.join(HERE, "profit_picks2.csv")
RESULT = os.path.join(HERE, "profit_test2.csv")
FIRST_TEST = set("""028050 010130 010950 450080 018880 030000 004980 002900 004910 023150 026940 055490 222040 357780 310210
041960 122990 417200 189860 019540 032540 226340 070300 053270 119860 090730 035480 087730 221610 152330""".split())   # 첫 시험의 30곳


def caps(market, prefix):
    """그달 마지막 저장 파일의 {종목코드: 시가총액}. 보통주만. 파일 안의 주가 칸은 읽지 않는다."""
    path = sorted(glob.glob(os.path.join(HERE, "krx_cache", f"marketcap_{market}_{prefix}*.json.gz")))[-1]
    with gzip.open(path, "rt", encoding="utf-8") as r:
        return {k: v[1] for k, v in json.load(r).items() if k.endswith("0") and v[1] > 0}


def near_years(listed, targets=TARGETS):
    """목표 연도마다 가장 가까운 상장 연도 (같으면 이른 해). 두 칸이 같은 해가 되지 않게 한다."""
    out = []
    for t in targets:
        left = [y for y in listed if y not in out]
        if not left:
            return None
        out.append(min(left, key=lambda y: (abs(y - t), y)))
    return out


def counted_get(url, **kw):
    """요청 수를 파일에 적고 LIMIT을 넘으면 멈춘다."""
    import requests
    path = os.path.join(CACHE, "requests2.txt")
    n = int(open(path).read()) if os.path.exists(path) else 0
    if n >= LIMIT:
        sys.exit(f"DART 요청 {LIMIT}번에 닿아 멈춥니다")
    with open(path, "w") as w:
        w.write(str(n + 1))
    return requests.get(url, **kw)


def saved(name, f, api, **params):
    """profit_cache에 있으면 읽고, 없으면 한 번 받아 저장한다."""
    path = os.path.join(CACHE, name + ".json.gz")
    if not os.path.exists(path):
        data = json.loads(f.get(api, **params))
        if data.get("status") not in ("000", "013"):
            raise rc.FetchError(f"{name}: 상태 {data.get('status')}")
        with gzip.open(path, "wt", encoding="utf-8") as w:
            json.dump(data, w, ensure_ascii=False)
    with gzip.open(path, "rt", encoding="utf-8") as r:
        return json.load(r)


def groups():
    """[(묶음 이름, 섞은 [(종목코드, [칸 연도 둘])])]. 상장 = 그 사업연도 다음 해 3월 말 목록에 있음."""
    import random
    with open(os.path.join(HERE, "corp_codes.csv"), encoding="utf-8-sig") as r:
        corp = {x["stock_code"]: (x["corp_code"], x["corp_name"]) for x in csv.DictReader(r)}
    at = {(m, y): caps(m, f"{y + 1}03") for m in ("KOSPI", "KOSDAQ") for y in YEARS}
    now = set(caps("KOSPI", NOW)) | set(caps("KOSDAQ", NOW))
    pool = {}
    for code in sorted({c for a in at.values() for c in a}):
        if code not in corp or code in rc.ALL_COMPANIES or code in FIRST_TEST or NOT_COMPANY.search(corp[code][1]):
            continue
        listed = [y for y in YEARS if any(code in at[m, y] for m in ("KOSPI", "KOSDAQ"))]
        if len(listed) < 2 or not (set(listed) & set(TARGETS)):
            continue
        base = next(y for y in listed if y >= TARGETS[0] or y == listed[-1])
        market = "KOSPI" if code in at["KOSPI", base] else "KOSDAQ"
        order = sorted(at[market, base].values(), reverse=True)
        rank = order.index(at[market, base][code]) / len(order)
        size = "큰 회사" if rank < 0.2 else "작은 회사" if rank >= 0.5 else None
        name = "나중에 상장폐지" if code not in now else f"{'코스피' if market == 'KOSPI' else '코스닥'} {size}" if size else None
        if name:
            pool.setdefault(name, []).append((code, near_years(listed)))
    rnd, out = random.Random(SEED), []
    for name in ("코스피 큰 회사", "코스피 작은 회사", "코스닥 큰 회사", "코스닥 작은 회사", "나중에 상장폐지"):
        rnd.shuffle(pool[name])
        out.append((name, pool[name]))
    return corp, out


def choose():
    """앞에서부터 PER_GROUP곳씩. 총이익은 보지 않고 금융업·결산월만 걸러 PICKS에 저장한다."""
    os.makedirs(CACHE, exist_ok=True)
    f = rc.Fetcher(rc.load_key(), get=counted_get)
    corp, gs = groups()
    need = {}
    for _, g in gs:
        for code, ys in g[:POOL]:
            for y in ys:
                need.setdefault(y, []).append(corp[code][0])
    bs = {}      # (고유번호, 연도) → {연결/별도: 유동자산 줄이 있나}
    for y, ks in sorted(need.items()):
        for r in saved(f"multi_{y}", f, "fnlttMultiAcnt.json", corp_code=",".join(ks), bsns_year=y, reprt_code="11011").get("list", []):
            if r["sj_div"] == "BS":
                d = bs.setdefault((r["corp_code"], y), {})
                d[r["fs_div"]] = d.get(r["fs_div"], False) or r["account_nm"].replace(" ", "") == "유동자산"
    out = []
    for name, g in gs:
        n = 0
        print(name, "후보", len(g))
        for code, ys in g[:POOL]:
            k, nm = corp[code]
            have = [bs.get((k, y)) for y in ys]
            why = ""
            if any(h and not any(h.values()) for h in have):
                why = "금융업 (유동자산 구분 없음)"
            elif not any(have):
                ind = saved(f"company_{k}", f, "company.json", corp_code=k).get("induty_code", "")
                why = "금융업 (업종 코드)" if ind[:2] in ("64", "65", "66") and ind[:3] != "649" else ""
            if not why:
                items = saved(f"list_{code}", f, "list.json", corp_code=k, bgn_de="20160101", end_de="20261227",
                              pblntf_detail_ty="A001", last_reprt_at="N", page_count=100).get("list", [])
                if not any(first_filing(items, y) for y in ys):
                    why = "12월 결산이 아니거나 사업보고서 없음"
            if why:
                print("   지나감", code, nm, why)
                continue
            for t, y, h in zip(TARGETS, ys, have):
                out.append({"묶음": name, "종목코드": code, "고유번호": k, "회사": nm, "목표 연도": t, "사업연도": y,
                            "구분": "" if not h else "CFS" if "CFS" in h else "OFS"})
            n += 1
            print("   고름", code, nm, ys)
            if n == PER_GROUP:
                break
        if n < PER_GROUP:
            sys.exit(f"{name}: 후보 {POOL}곳 안에서 {PER_GROUP}곳을 못 채움")
    with open(PICKS, "w", newline="", encoding="utf-8-sig") as w:
        c = csv.DictWriter(w, list(out[0]))
        c.writeheader()
        c.writerows(out)


# ---------- 받기와 계산 ----------

def picks():
    with open(PICKS, encoding="utf-8-sig") as r:
        return list(csv.DictReader(r))


def statements(p, f=None):
    """(재무제표 줄, 연결/별도). 전에 받아 둔 것(dart_cache)이 있으면 그것을 쓴다."""
    k, y = p["고유번호"], p["사업연도"]
    for fs in ([p["구분"]] if p["구분"] else ["CFS", "OFS"]):
        name = f"{k}_{y}_11011_{fs}"
        old = os.path.join(OLD_CACHE, name + ".json.gz")
        if os.path.exists(old):
            with gzip.open(old, "rt", encoding="utf-8") as r:
                rows = json.load(r).get("list")
        elif f or os.path.exists(os.path.join(CACHE, name + ".json.gz")):
            rows = saved(name, f, "fnlttSinglAcntAll.json", corp_code=k, bsns_year=y, reprt_code="11011", fs_div=fs).get("list")
        else:
            raise FileNotFoundError(name)
        if rows:
            return rows, fs
    return [], ""


def filing(p):
    return first_filing(saved(f"list_{p['종목코드']}", None, "").get("list", []), p["사업연도"])


def doc_path(p, row):
    return os.path.join(CACHE, f"{p['종목코드']}_{p['사업연도']}_{row['rcept_no']}.xml")


def fetch():
    f = rc.Fetcher(rc.load_key(), get=counted_get)
    for p in picks():
        statements(p, f)
        row = filing(p)
        if row and not os.path.exists(doc_path(p, row)):
            body = f.get("document.xml", rcept_no=row["rcept_no"])
            if not body.startswith(b"PK"):
                print("  원문이 zip이 아님:", p["회사"], p["사업연도"])
                continue
            with zipfile.ZipFile(io.BytesIO(body)) as zf, open(doc_path(p, row), "wb") as w:
                w.write(zf.read(row["rcept_no"] + ".xml"))
    print("DART 요청 누적", open(os.path.join(CACHE, "requests2.txt")).read())


def run():
    out = []
    for p in picks():
        rows, fs = statements(p)
        row = filing(p)
        blocks = None
        if row and os.path.exists(doc_path(p, row)):
            with open(doc_path(p, row), "rb") as r:
                blocks = rc.parse(rc.decode(r.read()))
        api_no = rows[0]["rcept_no"] if rows else ""
        s, kind, source = score(rows, fs, api_no, row and row["rcept_no"], blocks)
        if s["상태"] != "찾음" and not rows and p["묶음"] == "나중에 상장폐지":
            s["이유"] = GONE
        out.append({**{k: p[k] for k in ("묶음", "종목코드", "회사", "목표 연도", "사업연도")}, "구분": kind, "자료": source,
                    "상태": s["상태"], "이유": s.get("이유", ""), "방법": s.get("방법") or s.get("설명", ""),
                    "총이익": s.get("총이익", ""), "자산총계": s.get("자산", ""),
                    "점수": f"{s['총이익'] / s['자산']:.4f}" if s["상태"] == "찾음" else "",
                    "API 접수번호": api_no, "처음 접수번호": row["rcept_no"] if row else "", "접수일": row["rcept_dt"] if row else ""})
    with open(RESULT, "w", newline="", encoding="utf-8-sig") as w:
        c = csv.DictWriter(w, list(out[0]))
        c.writeheader()
        c.writerows(out)
    for r in out:
        print(*(r[k] for k in ("묶음", "회사", "사업연도", "구분", "자료", "상태", "이유", "방법", "총이익", "자산총계", "점수")), sep=" | ")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--choose", action="store_true", help="시험할 30곳 뽑기")
    ap.add_argument("--fetch", action="store_true", help="60칸 자료 받기")
    ap.add_argument("--run", action="store_true", help="60칸 계산")
    a = ap.parse_args()
    try:
        choose() if a.choose else fetch() if a.fetch else run() if a.run else ap.print_help()
    except rc.FetchError as e:
        sys.exit(str(e))
