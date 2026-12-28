"""만든 예시로만 하는 테스트 (report_change.py). 받은 원문도 DART도 쓰지 않는다.

  .venv/bin/python test_report_change.py
"""
import contextlib
import io
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import report_change as rc  # noqa: E402

CO = "가나전자"


def p(*texts):
    return "".join(f"<P>{t}</P>" for t in texts)


def table(rows, head=1, unit=None):
    """rows의 칸은 글자 또는 (글자, 가로 칸 수, 세로 칸 수)."""
    def cell(c, tag):
        t, cs, rs = c if isinstance(c, tuple) else (c, 1, 1)
        return f'<{tag} COLSPAN="{cs}" ROWSPAN="{rs}">{t}</{tag}>'
    out = f"<TABLE><TBODY><TR><TD></TD><TD>(단위 : {unit})</TD></TR></TBODY></TABLE>" if unit else ""
    body = "".join("<TR>" + "".join(cell(c, "TH" if i < head else "TD") for c in r) + "</TR>" for i, r in enumerate(rows))
    h = body.split("</TR>")
    return out + "<TABLE><THEAD>" + "".join(x + "</TR>" for x in h[:head]) + "</THEAD><TBODY>" + "".join(
        x + "</TR>" for x in h[head:] if x) + "</TBODY></TABLE>"


def sec(level, title, body):
    return f"<SECTION-{level}><TITLE>{title}</TITLE>{body}</SECTION-{level}>"


def report(legal, legal_note="", related="", execs=(), notes_extra="", equity="1,000,000", xbrl=False):
    """작은 사업보고서. xbrl=True면 주석이 '주석 32. … (연결)' 제목을 가진 새 형식, 아니면 문단 제목인 옛 형식."""
    filler = "".join(p(f"{i}. 주석제목{chr(44032 + i)}", "설명 문장") for i in range(1, 32))
    if xbrl:
        note = (sec(2, "3. 연결재무제표 주석", "") + "".join(sec(2, f"주석 {i}. 제목 (연결)", p("설명")) for i in range(1, 32))
                + sec(2, "주석 32. 우발부채 및 약정사항 (연결)", legal_note) + sec(2, "주석 33. 특수관계자 거래 (연결)", related))
    else:
        note = sec(2, "3. 연결재무제표 주석", filler + p("32. 우발상황 및 약정사항") + legal_note + p("33. 특수관계자 거래") + related + notes_extra)
    ex = table([["성명", "출생년월", "직위", "등기임원여부"], *execs], unit="주") if execs else ""
    return rc.parse(
        sec(1, "II. 사업의 내용", sec(2, "5. 위험관리 및 파생거래", p("회사는 환율 위험을 줄이기 위해 파생상품을 쓰고 있습니다.")))
        + sec(1, "III. 재무에 관한 사항", sec(2, "2. 연결재무제표", sec(3, "2-1. 연결 재무상태표", table(
            [["", "당기", "전기"], ["자본총계", equity, "1"]], unit="천원"))) + note + sec(2, "4. 재무제표", "") + sec(2, "5. 재무제표 주석", ""))
        + sec(1, "IV. 이사의 경영진단 및 분석의견", p("매출은 새 제품 판매가 늘어 작년보다 10% 증가했습니다."))
        + sec(1, "VIII. 임원 및 직원 등에 관한 사항", sec(2, "1. 임원 및 직원 등의 현황", ex))
        + sec(1, "XI. 그 밖에 투자자 보호를 위하여 필요한 사항", sec(2, "2. 우발부채 등에 관한 사항", legal)))


OLD_SUIT = "(1) 해외법인이 원고로서 계류중인 소송사건은 세관을 피고로한 관세부과 무효 청구 관련 행정소송 1건이며, 소송대리인을 선임하여 대응하고 있습니다."
NEW_SUIT = "(2) 당기말 현재 본사가 피고로서 계류중인 소송사건은 관계기업 다라상사가 제기한 민사소송 1건이 진행중이며, 소송대리인을 선임하여 대응하고 있습니다."
XBRL_LEGAL = ("<TABLE><TBODY><TR><TE>법적소송우발부채에 대한 공시</TE></TR></TBODY></TABLE>" + table(
    [["", "제소(원고)", "피소(피고)"], ["소송 건수", "1", "1"], ["소송 금액, BRA [BRL, 일]", "5,000", ""], ["소송 금액, CNY [CNY, 일]", "", "300"]]))


def shown(code_result):
    """show()가 쓰는 소송 금액 줄."""
    return rc.exposure_text(code_result), rc.exposure_text(code_result, new_only=True)


def test_unread_is_never_none():
    """가장 위험한 오류: 소송 부분을 못 읽었는데 '금액 없음'이라고 적는 것. 못 읽음, 소송 없음, 금액 안 적힘을 모두 다르게 적는다."""
    good = report(p(OLD_SUIT))
    unread = rc.parse(sec(1, "III. 재무에 관한 사항", p("내용")))
    for old, new in ((good, unread), (unread, unread)):
        for t in shown(rc.compare(old, new, CO)):
            assert t.startswith(rc.UNKNOWN) and "없음" not in t, t
    # 작년을 못 읽었으면 올해 소송이 '새로 나온 것인지' 모른다
    suit = "당사는 손해배상 관련 소송 1건(소송금액: 42백만원)에 피소되었습니다."
    now, fresh = shown(rc.compare(unread, report(p(suit)), CO))
    assert "0.4억원" in now and fresh.startswith(rc.UNKNOWN), (now, fresh)
    # 회사가 '없음'이라고 적음 / 말이 없음 / 소송은 있으나 금액이 안 적힘
    none = shown(rc.compare(good, report(p("가. 중요한 소송사건 : 해당사항 없음"), p("계류중인 소송사건은 없습니다.")), CO))[0]
    assert none.startswith("소송 없음"), none
    no_amt = shown(rc.compare(good, report(p(OLD_SUIT)), CO))[0]
    assert no_amt.startswith("금액이 적혀 있지 않음"), no_amt
    # 금액 칸에 글자가 있는데 못 읽었으면 '안 적힘'이 아니다
    bad = table([["원고", "피고", "소송의 내용", "소송가액"], ["다라상사", "㈜가나전자", "대여금 청구 사건", "약 3백 (미화)"]])
    t = shown(rc.compare(good, report(bad), CO))[0]
    assert t.startswith(rc.UNKNOWN), t


def test_legal_text_elsewhere_blocks_none():
    """읽은 자리에는 소송이 없는데 다른 주석에 소송 글이 있으면 '없음'이라고 하지 않는다."""
    r = rc.compare(report(p("견질어음 없음")), report(p("견질어음 없음"), p("지급보증 내역"), notes_extra=p(
        "당기말 현재 기타충당부채는 소송충당부채(700,000천원) 및 복구충당부채(100천원)입니다.")), CO)
    assert shown(r)[0].startswith(rc.UNKNOWN), shown(r)


def test_big_old_suit_is_not_missed():
    """글이 그대로여도 금액이 처음 나온 기존 소송을 잡는다 (바뀐 글만 보면 놓치는 경우)."""
    r = rc.compare(report(p(OLD_SUIT)), report(p(OLD_SUIT, NEW_SUIT), XBRL_LEGAL, xbrl=True), CO)
    assert [s[:3] for s in r["항목"][("소송·우발부채", "본문")]["새 글"]] == ["(2)"]
    got = {c["입장"]: (c["비교"], c["금액"]) for c in r["소송"]["주석"]["사건"]}
    assert got == {"원고": ("기존, 금액 처음 나옴", ("BRL", 5000.0)), "피고": ("새로 나옴", ("CNY", 300.0))}, got
    assert rc.exposure(r) == {("부담", "BRL"): 5000.0, ("부담", "CNY"): 300.0}   # 관세 부과 무효 소송은 원고여도 부담
    assert rc.exposure(r, new_only=True) == {("부담", "CNY"): 300.0}


def test_foreign_amount_has_no_ratio():
    assert rc.ratio(("BRL", 5000.0), (1e9, "연결")) is None
    assert rc.ratio(("KRW", 5e7), (1e9, "연결")) == 5.0
    assert rc.ratio(None, (1e9, "연결")) is None and rc.ratio(("KRW", 1), None) is None


def test_fx_used_when_known():
    eq = (1e9, "연결")
    assert rc.ratio(("BRL", 1e6), eq, {"BRL": 250.0}) == 25.0
    assert rc.ratio(("IQD", 1e6), eq, {"BRL": 250.0}) is None      # 없는 통화는 확인 불가
    assert rc.ratio(("KRW", 1), (-5, "연결")) is None               # 자본잠식


def test_year_end_rate():
    """12월 31일 값이 없으면 그 전 마지막 고시일, 100단위 통화는 1단위로, 자료 없는 통화는 빼고, 다른 오류는 멈춘다."""
    import ecos
    import report_fx

    def call(service, parts, ttl):
        item = parts[-1]
        if item == report_fx.ITEMS["USD"][0]:
            return {"row": [{"TIME": "20991229", "DATA_VALUE": "1000"}, {"TIME": "20991230", "DATA_VALUE": "1100"}]}
        if item == report_fx.ITEMS["JPY"][0]:
            return {"row": [{"TIME": "20991231", "DATA_VALUE": "900"}]}
        raise ecos.EcosError("StatisticSearch: INFO-200 해당하는 데이터가 없습니다.")
    rates, dates = report_fx.year_end(2099, call)
    assert rates == {"USD": 1100.0, "JPY": 9.0} and dates["USD"] == "20991230"

    def broken(*a):
        raise ecos.EcosError("INFO-100 인증키 오류")
    try:
        report_fx.year_end(2099, broken)
    except ecos.EcosError:
        return
    raise AssertionError("인증 오류를 '자료 없음'으로 넘김")


def test_tax_suit_is_burden():
    def c(side, text, plaintiff="㈜가나전자", defendant="역삼세무서장"):
        return rc.burden({"입장": side, "원고": plaintiff, "피고": defendant, "내용": text})
    assert c("원고", "법인세 부과처분 취소") and c("원고", "과세처분 무효 확인")
    assert c("원고", "과징금 부과처분 취소", defendant="공정거래위원회")
    assert c("피고", "대여금", "다라상사", "㈜가나전자")
    assert not c("원고", "공사대금", defendant="마바조합")
    assert not c("원고", "선납 법인세 환급 지연")            # 이미 낸 세금을 돌려받는 소송
    assert not c(rc.UNKNOWN, "법인세 부과처분 취소")          # 회사가 원고인지 모르면 정하지 않음


def test_tax_case_moves_from_plaintiff_total():
    t = "당사가 원고로 계류중인 소송사건은 2건(소송가액: 200백만원)이며, 피고로 계류중인 소송사건은 1건(소송가액: 500백만원)입니다."
    body = p(t) + table([["원고", "피고", "소송의 내용", "소송가액"], ["㈜가나전자", "역삼세무서장", "법인세 부과처분 취소", "150"],
                         ["㈜가나전자", "마바조합", "공사대금", "50"]], unit="백만원")
    r = rc.compare(report(p(OLD_SUIT)), report(body), CO)
    assert rc.exposure(r) == {("부담", "KRW"): 650e6, ("원고", "KRW"): 50e6}, rc.exposure(r)


def test_vanished_liability():
    """작년에 금액이 적힌 부채 설명이 올해 없으면 표시. 금액만 바뀐 설명과 금액 없는 설명은 표시하지 않는다."""
    duty = "(*) 해외법인은 관세 370억원(전기말: 310억원)을 미지급비용으로 계상하고 있습니다."
    warranty = "제품 보증과 관련하여 예상되는 금액 {}백만원을 판매보증충당부채로 인식하고 있습니다."
    vague = "소송의 결과에 따라 예상되는 금액을 충당부채로 인식하고 있습니다."
    old = report(p(OLD_SUIT), notes_extra=p(duty, warranty.format(120), vague))
    got = rc.compare(old, report(p(OLD_SUIT), notes_extra=p(warranty.format(340))), CO)["사라진 부채 설명"]
    assert [(m, legal) for _, m, legal in got] == [([("KRW", 370e8)], True)], got
    same = rc.compare(old, report(p(OLD_SUIT), notes_extra=p(duty.replace("370", "390"), warranty.format(1))), CO)
    assert same["사라진 부채 설명"] == []


def test_name_from_report_when_company_renamed():
    xml = "<COMPANY-NAME AREGCIK='1'>(주)옛이름</COMPANY-NAME>"
    assert rc.company_name(xml) == "(주)옛이름"
    assert rc.side("다라상사", "옛이름㈜", ("새이름", "(주)옛이름")) == "피고"
    assert rc.side("다라상사", "옛이름㈜", ("새이름", "")) == rc.UNKNOWN


def test_missing_section_is_unknown():
    """못 찾은 항목은 '변화 없음'(새 글 0)이 아니라 확인 불가."""
    new = [b for b in report(p(OLD_SUIT)) if "우발부채 등에 관한" not in b["path"][-1]]
    r = rc.compare(report(p(OLD_SUIT)), new, CO)
    x = r["항목"][("소송·우발부채", "본문")]
    assert x["상태"] == rc.UNKNOWN and "새 글" not in x and "올해" in x["이유"], x
    assert r["소송"]["본문"] is None
    assert r["임원"] is None and r["특수관계자 기타채무"] is None


def test_none_said_vs_not_mentioned():
    said = report(p("가. 중요한 소송사건 해당사항 없음"))
    silent = report(p("견질어음은 제공하지 않습니다"))
    word = lambda b: rc.compare(said, b, CO)["소송"]["본문"]["말"]   # noqa: E731
    assert word(said) == "회사가 '없음'이라고 적음"
    assert word(silent) == "소송을 언급하지 않음"


def test_case_table_match():
    """제기일이 같으면 이름 표기가 달라도 같은 사건, 제기가 전 해인데 처음 적힌 사건은 메모."""
    head = ["소제기일", "원고", "피고", "소송의 내용", "소송가액"]
    old = p("소송 현황은 아래와 같습니다") + table([head, ["2022.01.05", "KIPIC", "가나전자(주)", "공사대금", "100"]], unit="백만원")
    new = p("소송 현황은 아래와 같습니다") + table([head, ["2022.01.05", "Kuwait Integrated Company", "㈜가나전자 외1", "공사대금", "110"],
                                             ["2024.03.02", "마바조합", "㈜가나전자", "하자보수", "50"],
                                             ["2025.07.01", "㈜가나전자", "사아개발", "대여금", "70"]], unit="백만원")
    c = rc.compare(report(old), report(new), CO, year=2025)["소송"]["본문"]["사건"]
    assert [(x["입장"], x["비교"], x.get("메모")) for x in c] == [
        ("피고", "기존, 금액 바뀜", None), ("피고", "새로 나옴", "제기는 그 전 해"), ("원고", "새로 나옴", None)], c
    assert c[0]["금액"] == ("KRW", 110e6)


def test_totals_not_added_to_cases():
    """'피고 3건(소송가액 …)' 합계가 있으면 사건 표와 더하지 않는다. 전기 금액은 쓰지 않는다."""
    t = "당사가 원고로 계류중인 소송사건은 1건(소송가액: 200백만원, 전기말: 9건, 900백만원)이며, 피고로 계류중인 소송사건은 3건(소송가액: 500백만원, 전기말: 2건, 400백만원)입니다."
    body = p(t) + table([["원고", "피고", "소송가액"], ["마바조합", "㈜가나전자", "300"]], unit="백만원")
    r = rc.compare(report(p(OLD_SUIT)), report(body), CO)
    assert rc.exposure(r) == {("원고", "KRW"): 200e6, ("부담", "KRW"): 500e6}


def test_numbered_list_after_count():
    t = ("당기말 현재 연결회사가 피소되어 계류 중인 소송사건은 2건입니다.① 산업안전 관련 법률 위반과 관련된 소송현재 1심 진행 중이고, 결과를 예측할 수 없습니다."
         "② 계약 위반에 따른 손해배상 청구 중재(청구금액 : USD 15,000,000)연결회사는 중재의 결과를 예측할 수 없습니다.")
    c, n = rc.cases(rc.section(report(p(t)), "우발부채 등"), CO)
    assert n == {"피고": 2}
    assert [(x["입장"], x["금액"]) for x in c] == [("피고", None), ("피고", ("USD", 15e6))], c


def test_related_payables_both_layouts():
    old = report(p(OLD_SUIT), related=p("(3) 채권ㆍ채무내역") + table([["회사명", "매입채무", "기타채무"], ["다라상사(유)", "-", "-"], ["㈜마바", "5", "7"], ["합계", "5", "7"]], unit="천원"))
    new = report(p(OLD_SUIT), XBRL_LEGAL, xbrl=True, related="<TABLE><TR><TD>당기</TD><TD>(단위 : 원)</TD></TR></TABLE>" + table(
        [["", ("전체 특수관계자", 2, 1), ("합계", 1, 2)], ["", "다라상사(유)", "(주)마바"], ["기타채무, 특수관계자", "2,600", "7,000", "9,600"]], head=2)
        + "<TABLE><TR><TD>전기</TD><TD>(단위 : 원)</TD></TR></TABLE>" + table([["", "다라상사(유)"], ["기타채무, 특수관계자", "999"]]))
    assert rc.related_payables(old) == {"다라상사": 0.0, "마바": 7000.0}
    assert rc.compare(old, new, CO)["특수관계자 기타채무"] == {"다라상사": (0.0, 2600.0)}


def test_booked_liability_found_outside_provision_note():
    b = report(p(OLD_SUIT), notes_extra=p("(*) 해외법인은 관세 370억원(전기말: 310억원)을 미지급비용으로 계상하고 있습니다."))
    assert rc.booked(b)[0][1] == [("KRW", 370e8)]


def test_executives():
    a = report(p(OLD_SUIT), execs=[["김하나", "1960.01", "상무", "미등기"], ["이두리", "1961년 02월", "이사", "사내이사"], ["박세찬", "1970.12", "상무", "미등기"]])
    b = report(p(OLD_SUIT), execs=[["김하나", "1960년 01월", "전무", "미등기"], ["최네모", "1965.05", "사외이사", "사외이사"], ["박세찬", "1971.01", "상무", "미등기"]])
    r = rc.compare(a, b, CO)["임원"]
    assert [x[0] for x in r["새 임원"]] == ["최네모"] and [x[0] for x in r["나간 임원"]] == ["이두리"]
    assert r["직위 변경"] == [("김하나", "상무", "전무")] and r["출생년월이 다른 같은 이름"] == ["박세찬"]


def test_spacing_and_numbers_do_not_make_new_text():
    a = ["회사는 2024년 말 현재 차입금 300억원의 이자율 위험에 노출되어 있습니다"]
    b = ["회사는 2025년말 현재 차입금 450억원의 이자율위험에 노출되어있습니다"]
    assert rc.unmatched(b, a) == [] and rc.similarity(a * 9, b * 9)["코사인"] > 0.999
    assert rc.similarity([], b) is None


def test_note_heading_inside_paragraph():
    b = rc.parse("<SECTION-1><TITLE>주석</TITLE><P><SPAN>희석주당순이익은 같습니다.</SPAN><SPAN>33. 특수관계자 거래 </SPAN></P></SECTION-1>")
    assert [x["text"] for x in b[1:]] == ["희석주당순이익은 같습니다.", "33. 특수관계자 거래"]


def test_unit_required():
    assert rc.money("1,234", None) is None and rc.money("1,234", "백만원") == ("KRW", 1234e6)
    assert rc.money("(5)", "원") == ("KRW", 5.0) and rc.money("-", None) == ("KRW", 0)


def test_latest_uses_only_filed_before():
    """정정 보고서는 접수된 뒤에만 쓴다."""
    rows = [{"rcept_dt": "20250318", "rcept_no": "1"}, {"rcept_dt": "20250813", "rcept_no": "2"}]
    keep, rc.filings = rc.filings, lambda c, y: rows
    try:
        assert rc.latest("x", 2024, "20250813")["rcept_no"] == "1"
        assert rc.latest("x", 2024, "20260318")["rcept_no"] == "2"
        assert rc.latest("x", 2024, "20250101") is None
    finally:
        rc.filings = keep


def test_fetch_pause_stop_and_no_key():
    KEY, waits, out = "TESTKEY-SHOULD-NOT-APPEAR", [], io.StringIO()

    def bad(url, params, timeout):
        raise RuntimeError(f"{url}?crtfc_key={params['crtfc_key']}")
    f = rc.Fetcher(KEY, get=bad, sleep=waits.append)
    with contextlib.redirect_stdout(out):
        try:
            f.get("list.json")
            raise AssertionError("멈추지 않음")
        except rc.FetchError as e:
            assert KEY not in str(e) and e.__cause__ is None
    assert f.count == 3 and waits == [1.0, 1.0] and KEY not in out.getvalue()


def test_strict_decoding():
    """머리말이 UTF-8이라고 해도 믿지 않는다. 둘 다 안 되면 깨진 채로 가지 않고 멈춘다."""
    text = '<?xml version="1.0" encoding="utf-8"?><P>우발부채</P>'
    assert rc.decode(text.encode("utf-8")) == text and rc.decode(text.encode("cp949")) == text
    try:
        rc.decode(b"\xff\xfe\x00", "x.xml")
    except ValueError as e:
        assert "x.xml" in str(e)
        return
    raise AssertionError("못 읽는 글자를 넘김")


def old_report(xi="", ii="", note="", equity_rows=(), short="1,000", unit="천원"):
    """옛 목차 (2021년 3월 접수분까지): 소송은 XI장, 위험 관리는 II장의 문단. 자본총계에 작은 제목이 없음."""
    filler = "".join(p(f"{i}. 주석제목{chr(44032 + i)}&cr;설명 문장") for i in range(1, 30))
    return rc.parse(
        sec(1, "II. 사업의 내용", p("1. 사업의 개요", "개요 글") + ii)
        + sec(1, "III. 재무에 관한 사항", sec(2, "1. 요약재무정보", table([["구분", "당기"], ["자본총계", short]], unit="백만원"))
              + sec(2, "2. 연결재무제표", table([["과목", "주석", "당기", "전기"], *equity_rows], unit=unit))
              + sec(2, "3. 연결재무제표 주석", filler + note) + sec(2, "4. 재무제표", "") + sec(2, "5. 재무제표 주석", ""))
        + sec(1, "XI. 그 밖에 투자자 보호를 위하여 필요한 사항", xi))


TALL = table([["구분", "내용"], ["소제기일", "2016. 1. 20."], ["소송 당사자", "원고 : 다라상사 피고 : ㈜가나전자 외 2명"],
              ["소송의 내용", "물품대금 청구"], ["소송가액", "1억 5,000만원 (약 USD 130,000)"], ["진행상황", "1심 진행중"]])
DONE = table([["구분", "내용"], ["소제기일", "2014. 1. 2."], ["소송 당사자", "원고(반소피고) : ㈜가나전자 피고(반소원고) : 마바조합"],
              ["소송의 내용", "공사대금"], ["소송가액", "- 본소 : EUR 200 - 반소 : EUR 800"], ["진행상황", "2심"], ["향후 소송일정", "소송 절차 종결"]])


def test_old_layout_vertical_table():
    """옛 목차의 소송 표(세로). 표 앞 제목을 다른 사건으로 세지 않고, 반소는 입장을 뒤집고, 끝난 소송은 합계에서 뺀다."""
    xi = p("1. 공시사항", "해당사항 없음", "2. 중요한 소송사건", "① 물품대금 청구소송 (서울중앙지방법원 2016가합1)") + TALL + p("② 공사대금 소송") + DONE \
        + p("3. 견질 또는 담보용 어음", "해당사항 없음")
    r = rc.compare(old_report(xi), old_report(xi), CO)
    got = [(c["입장"], c["금액"], c["끝남"], c["비교"]) for c in r["소송"]["본문"]["사건"]]
    assert got == [("피고", ("KRW", 150e6), False, "기존"), ("원고", ("EUR", 200.0), True, "기존"), ("피고", ("EUR", 800.0), True, "기존")], got
    assert rc.exposure(r) == {("부담", "KRW"): 150e6}
    assert not any("견질" in b.get("text", "") for b in rc.item_blocks(old_report(xi))["소송·우발부채"]["본문"])


def test_old_layout_equity_skips_note_column():
    """주석 번호 칸(29)을 자본총계로 읽지 않는다. 요약재무정보와도 자산−부채와도 안 맞으면 확인 불가. 자본잠식은 음수."""
    def eq(rows, **k):
        return rc.equity(old_report(equity_rows=rows, **k))
    assert eq([["자 본 총 계", "29", "1,000,000", "900,000"]]) == (1e9, "연결")
    assert eq([["자산총계", "", "500", "1"], ["부채총계", "", "800", "1"], ["Ⅲ.자본총계", "29", "(300)", "1"]], short="") == (-300e3, "연결")
    assert eq([["자본총계", "29", "777", "1"]]) is None


def test_old_note_headings():
    """줄바꿈 뒤 제목, 띄어 쓴 제목, 점 앞 띄어쓰기. 다음 주석이 섞이지 않아야 한다."""
    note = p("앞 주석의 끝 문장입니다.&cr;&cr;30 . 우 발 부 채와 약정사항&cr;(1) 손해배상 소송에 피소되었습니다.", "31 . 범주별 금융상품&cr;다른 주석 글", "32. 재무위험관리&cr;위험 글")
    text = " ".join(b.get("text", "") for b in rc.note(old_report(note=note), ("우발",)))
    assert "피소" in text and "앞 주석" not in text and "범주별" not in text, text
    assert "위험 글" in rc.note(old_report(note=note), ("재무위험관리",))[0]["text"]


def test_old_layout_risk_section():
    r = rc.item_blocks(old_report(ii=p("7 )시장위험과 위험관리&cr;환율 위험 글", "가. 외화위험", "8 )파생상품 거래 현황", "거래 글")))
    text = " ".join(b.get("text", "") for b in r["위험 관리"]["본문"])
    assert "외화위험" in text and "거래 글" not in text and "개요" not in text


def test_affiliate_name_boundary():
    """종속회사 '한국공항'이 '한국공항공사'에 걸리면 안 된다."""
    us = (CO, "한국공항(주)")
    assert rc.side("홍길동", "한국공항㈜", us) == "피고" and rc.side("㈜가나전자", "한국공항공사", us) == "원고"
    assert rc.side("다라", "주식회사 가나전자 아시아나", us) == "피고" and rc.side("다라", "가나전자의 자회사", us) == "피고"


def test_money_forms():
    m = rc.prose_money
    assert m("소송가액 1억 5,000만원") == [("KRW", 150e6)] and m("2,224,037 천원") == [("KRW", 2224037e3)]
    assert m("US$ 3백만") == [("USD", 3e6)] and m("미화 1,000달러") == [("USD", 1000.0)] and m("USD 26,000천") == [("USD", 26e6)]
    assert m("1건, 42백만원(전기말 2건, 43.5백만원)") == [("KRW", 42e6)]
    assert m("원고 797명") == [] and m("1,858,623 (백만원)") == [("KRW", 1858623e6)]


def test_both_sides_in_one_sentence():
    def got(s):
        return [(c["입장"], c["금액"]) for c in rc.prose_cases([s])]
    want = [("원고", ("KRW", 100e6)), ("피고", ("KRW", 200e6))]
    assert got("원고로 계류 중인 소송은 2건이며 소송가액은 100백만원이고, 피고로 계류 중인 소송은 3건이며 소송가액은 200백만원입니다") == want
    assert got("회사가 원고로 계류 중인 소송 2건과 피고로 계류 중인 소송 3건의 소송가액은 각각 100백만원과 200백만원입니다") == want


def test_count_table_and_party_column():
    t = table([["구분", "건수", "소송금액"], ["원고", "2", "100"], ["피고", "3", "200"], ["합계", "5", "300"]], unit="백만원")
    got = [(c["입장"], c["금액"]) for c in rc.cases(rc.parse(sec(1, "가", t)), CO)[0]]
    assert got == [("원고", ("KRW", 100e6)), ("피고", ("KRW", 200e6))], got
    t = table([["소송 당사자", "소송내용", "소송가액"], ["원고: 다라상사 피고: 당사", "대여금", "300"]], unit="천원")
    got = [(c["입장"], c["금액"]) for c in rc.cases(rc.parse(sec(1, "가", t)), CO)[0]]
    assert got == [("피고", ("KRW", 300e3))], got


def test_others_and_settled_suits_not_counted():
    one = lambda s: rc.prose_cases([s], None, (CO,))      # noqa: E731
    c = one("시민들로부터 인천광역시장을 피고로 지원금 환수를 요구하는 소송이 진행되어 대법원 판결이 있었습니다")[0]
    assert c["입장"] == "제3자" and not rc.live(c)
    c = one("미국에서 제기된 집단 소송에서 원고측과 USD 65,000천을 지급하고 소송을 종결하기로 합의하였습니다")[0]
    assert c["금액"] is None and not rc.live(c)
    assert one("해상계류장을 개장하여 영업 중으로 사업을 진행하고 있습니다") == []


def test_no_impact_is_not_no_suit():
    """'소송 결과가 미치는 영향은 없습니다'를 '소송 없음'으로 읽지 않는다."""
    b = [{"text": "소송의 최종 결과가 재무제표에 미치는 영향은 없습니다.", "path": ()}]
    assert rc.UNKNOWN in rc.legal_word(b, [])


def test_unit_does_not_leak_to_later_table():
    b = rc.parse(sec(1, "가", table([["가", "나"], ["1", "2"]], unit="백만원") + p("다른 이야기를 하는 문단입니다.") + table([["다", "라"], ["3", "4"]])))
    assert [x["unit"] for x in b if "table" in x and x["cells"][0] == "3"] == [None]


def test_title_moved_to_registration_column():
    old, new = {("김하나", "1960.01"): ("사외이사", "등기임원")}, {("김하나", "1960.01"): ("이사", "사외이사")}
    assert rc.exec_change(old, new)["직위 변경"] == []


def test_table_side_from_lead_sentence():
    """원고·피고 칸이 없거나 이름을 모르는 표는 바로 앞 글의 입장을 쓴다."""
    def got(lead, head, row):
        return [(c["입장"], c["금액"]) for c in rc.cases(rc.parse(sec(1, "가", p(lead) + table([head, row], unit="천원"))), CO)[0] if c["형식"] == "표"]
    lead = "당기말 현재 당사가 피고로 계류중인 소송은 다음과 같습니다."
    assert got(lead, ["계류법원", "사건내용", "소송금액"], ["서울지법", "손해배상", "500"]) == [("피고", ("KRW", 500e3))]
    assert got("소송 내역은 다음과 같습니다.", ["원고", "사건내용", "소송금액"], ["다라상사", "손해배상", "500"]) == [("피고", ("KRW", 500e3))]
    assert got("소송 내역은 다음과 같습니다.", ["계류법원", "사건내용", "소송금액"], ["서울지법", "손해배상", "500"]) == [(rc.UNKNOWN, ("KRW", 500e3))]
    both = "연결회사가 원고로 계류중인 소송은 2건이며, 피고로 계류중인 소송은 3건입니다. 현황은 아래와 같습니다."
    assert got(both, ["원고", "피고", "소송가액"], ["다라상사", "코리아신탁 외2", "500"]) == [(rc.UNKNOWN, ("KRW", 500e3))]
    assert got("판매 계약은 다음과 같습니다.", ["계약상대방", "계약내용", "계약금액"], ["다라상사", "제품 판매", "500"]) == []
    assert got("약정 내역은 다음과 같습니다.", ["금융기관", "약정내용", "한도금액"], ["하나은행", "일반대출", "500"]) == []


def test_old_section_stops_at_inline_heading():
    r = rc.item_blocks(old_report(p("2. 우발채무 등", "당사가 피고인 사건 총 1건(소송가액 100,000천원)이 계류 중입니다. 3. 제재현황 등 그 밖의 사항") + p("상관없는 글")))
    text = " ".join(b.get("text", "") for b in r["소송·우발부채"]["본문"])
    assert "100,000천원" in text and "제재" not in text and "상관없는" not in text


def test_becoming_ceo_is_a_change():
    """등기 칸으로 옮겨 적은 직위는 변경이 아니지만, 대표이사가 된 것은 변경이다."""
    r = rc.exec_change({("가", "1970.01"): ("사내이사", "등기임원"), ("나", "1960.01"): ("사외이사", "등기임원")},
                       {("가", "1970.01"): ("대표이사", "사내이사"), ("나", "1960.01"): ("이사", "사외이사")})
    assert r["직위 변경"] == [("가", "사내이사", "대표이사")]


SAME = ["당사는 원재료 가격과 환율의 변동에 따른 위험을 줄이기 위해 매달 위험관리위원회를 열어 대응 방안을 정하고 있습니다.",
        "제12기 매출은 2016년 12월 31일 기준 3,821백만원으로 전기보다 12.5% 늘었으며, 신제품 판매가 주된 원인입니다.",
        "차입금의 이자율이 1% 오르면 당기 순이익은 45백만원 줄어들 것으로 추정하고 있으며, 그 밖의 영향은 중요하지 않습니다."]
OTHER = ["우리 조합 어선들이 새벽 바다에서 잡은 고등어를 부산 어시장 경매에 넘기고 나면 얼음 창고가 텅 비게 된다.",
         "할머니께서 물려주신 낡은 재봉틀로 겨울 외투를 고쳐 입으며 골목 끝 빵집까지 걸어가는 아침이 참 좋았다.",
         "산꼭대기 천문대 망원경은 구름 낀 날이면 덮개를 씌워 두고, 맑은 밤에만 별자리 사진을 찍도록 정해 두었다."]


def score(a, b):
    s = rc.similarity(a, b)
    return None if s is None else 1 - s["코사인"]


def test_score_zero_when_same_and_near_one_when_different():
    assert abs(score(SAME, SAME)) < 1e-9 and abs(score(SAME, SAME[::-1])) < 1e-9
    assert score(SAME, OTHER) > 0.95
    half = score(SAME, SAME[:2] + OTHER[:1])      # 일부만 바뀌면 그 사이
    assert 0.1 < half < 0.7, half
    assert half < score(SAME, SAME[:1] + OTHER[:2]) < score(SAME, OTHER)


def test_score_ignores_numbers_dates_terms():
    now = [s.replace("제12기", "제13기").replace("2016년 12월 31일", "2017년 1월 2일").replace("3,821백만원", "12,004백만원")
           .replace("12.5%", "7%").replace("1%", "0.5%").replace("45백만원", "1,045백만원") for s in SAME]
    assert now != SAME and score(SAME, now) < 0.01
    assert rc.unmatched(now, SAME) == []


def test_score_unknown_when_missing_or_short():
    assert score(SAME, []) is None and score([], SAME) is None and score([], []) is None
    short = ["회사의 중요한 소송사건은 해당사항이 없습니다."]
    assert len(rc.mask(short[0])) < rc.MIN_SCORE and score(short, SAME) is None and score(short, short) is None
    item = lambda v: {"닮음": None if v is None else {"코사인": 1 - v}}      # noqa: E731
    res = lambda *v: {"항목": {**{(i, "본문"): item(x) for i, x in zip(rc.ITEMS, v)}, ("위험 관리", "주석"): item(1.0)}}      # noqa: E731
    a = rc.score_a(res(0.1, 0.2, 0.3, None))
    assert abs(a[0] - 0.2) < 1e-9 and a[1] == 3                # 주석은 넣지 않는다
    assert rc.score_a(res(0.1, 0.2, None, None)) is None       # 두 항목뿐이면 회사 점수도 확인 불가
    one_year = rc.compare(report(p(OLD_SUIT)), rc.parse(sec(1, "III. 재무에 관한 사항", p("내용"))), CO)
    assert rc.score_a(one_year) is None


def test_sentence_cut_elsewhere_is_not_new():
    """문장을 끊은 자리만 달라졌으면 새 글도 사라진 글도 아니다. 정말 새 글은 그대로 잡는다."""
    blocks = lambda *t: rc.parse(sec(1, "가", p(*t)))      # noqa: E731
    head, body = "라. 위험을 다루는 회사의 정책에 관한 사항", "당사는 환율이 오르내릴 때의 손실을 줄이려고 선도계약을 맺고 있습니다."
    new = "다만 올해부터는 구리 가격 변동에 대비한 스왑 계약도 새로 체결하였습니다."
    a, b = blocks(head, body), blocks(head + " " + body + " " + new)
    sa, sb = rc.sentences(a), rc.sentences(b)
    assert rc.unmatched(sa, sb, rc.shingles(b)) == []
    assert rc.unmatched(sb, sa, rc.shingles(a)) == [new.rstrip(".")]


def test_old_section_with_parenthesis_heading():
    """'(3). 시장위험과 위험관리'처럼 괄호 번호인 제목도 큰 제목으로 읽고, '나.' 같은 작은 제목에서 멈추지 않는다."""
    ii = p("(2) 매출에 관한 사항", "매출 설명입니다.", "(3). 시장위험과 위험관리", "가. 시장위험", "환율 위험입니다.", "나. 신용위험", "거래처 위험입니다.",
           "(5) 파생상품 거래 현황", "해당사항 없음")
    text = " ".join(b["text"] for b in rc.item_blocks(old_report(ii=ii))["위험 관리"]["본문"])
    assert "환율 위험" in text and "거래처 위험" in text and "파생상품" not in text and "매출" not in text
    # 큰 제목('3. …')이 있으면 다른 곳의 괄호 제목을 덧붙이지 않는다
    ii = p("2. 시장위험과 위험관리", "환율 위험입니다.", "3. 파생상품 거래 현황", "(1) 위험관리 목적의 계약", "해당사항 없음")
    text = " ".join(b["text"] for b in rc.item_blocks(old_report(ii=ii))["위험 관리"]["본문"])
    assert "환율 위험" in text and "해당사항" not in text


def risk_body(*lines):
    d = {}
    got = rc.item_blocks(old_report(ii=p(*lines)), d)["위험 관리"]["본문"]
    return " ".join(b["text"] for b in got or []), d.get(("위험 관리", "본문"))


def test_range_ends_at_other_item_even_if_number_jumps():
    # 작은 제목에서 시작해 번호가 크게 뛰어도, 다른 항목의 표준 이름이 나오면 끝난다. 바로 앞 윗제목은 같이 읽는다
    text, doubt = risk_body("가. 주요 시장위험", "1. 연결기준 위험관리", "환율 위험입니다.", "7. 파생상품 거래 현황", "없음", "9. 연구개발활동", "연구소입니다.")
    assert "주요 시장위험" in text and "환율" in text and "파생" not in text and "연구소" not in text and not doubt
    # 회사가 위험관리 안에 작은 제목으로 넣은 파생상품은 그대로 둔다
    text, doubt = risk_body("6. 시장위험과 위험관리", "환율 위험입니다.", "나. 파생상품 거래 현황", "선물환입니다.", "7. 경영상의 주요계약 등", "없음")
    assert "선물환" in text and "주요계약" not in text and not doubt


def test_range_ends_at_heading_inside_paragraph():
    text, _ = risk_body("6. 시장위험과 위험관리", "3. 위험은 재무팀에서 관리합니다. 7. 파생상품 및 풋백옵션 등 거래현황", "선물환입니다.", "8. 연구개발활동", "연구소")
    assert "재무팀" in text and "풋백" not in text and "선물환" not in text


def test_legal_range_stops_at_unrelated_items():
    b = old_report(xi=p("2. 우발채무 등", "(1) 소송사건", "가나다 소송입니다.", "(6) 공모자금의 사용내역", "사채 자금입니다.", "(9) 합병 등의 사후 정보", "합병입니다."))
    text = " ".join(x["text"] for x in rc.item_blocks(b)["소송·우발부채"]["본문"])
    assert "가나다" in text and "사채" not in text and "합병" not in text
    b = old_report(xi=p("다. 중요한 소송사건", "가나다 소송입니다.", "- 라. 견질 또는 담보용 어음ㆍ수표 현황", "어음입니다.", "아. 제재현황", "없음"))
    text = " ".join(x["text"] for x in rc.item_blocks(b)["소송·우발부채"]["본문"])
    assert "가나다" in text and "어음" not in text


def test_split_note_number_is_a_heading():
    assert rc.heading({"text": "4 7. 중단영업"})[0] == 47 and rc.heading({"text": "- 라. 견질 현황"})[:2] == (4, "가.")
    assert rc.heading({"text": "1 2 가지 방법"}) is None


def test_suspicious_range_is_unknown():
    # 끝나는 제목이 없으면 점수 대신 확인 불가
    text, doubt = risk_body("6. 시장위험과 위험관리", "환율 위험입니다.")
    assert text and doubt == ["끝나는 제목을 못 찾음"]
    good = p("6. 시장위험과 위험관리", "환율이 오르면 손실이 생길 수 있어 재무팀에서 매달 점검합니다. " * 6, "7. 경영상의 주요계약 등", "없음")
    bad = p("6. 시장위험과 위험관리", "환율이 오르면 손실이 생길 수 있어 재무팀에서 매달 점검합니다. " * 6)
    x = rc.compare(old_report(ii=good), old_report(ii=bad), "가", 2017, {})["항목"][("위험 관리", "본문")]
    assert x["상태"] == rc.UNKNOWN and "올해 끝나는 제목" in x["이유"], x
    assert rc.compare(old_report(ii=good), old_report(ii=good), "가", 2017, {})["항목"][("위험 관리", "본문")]["상태"] == "비교함"


def test_length_change_alone_is_kept():
    words = ["환율", "금리", "유가", "신용", "유동성", "주가", "원료", "거래처", "수출", "차입"]
    short = p("6. 시장위험과 위험관리", *[f"{w} 변동에 대비해 재무팀이 매달 {w} 손익을 점검합니다." for w in words[:7]], "7. 경영상의 주요계약 등", "없음")
    many = [f"{a}와 {b} 변동이 겹치면 {a} 손실이 커져 이사회가 {b} 한도를 따로 정합니다." for a in words for b in words if a != b]
    long = p("6. 시장위험과 위험관리", *many, "7. 경영상의 주요계약 등", "없음")
    key = ("위험 관리", "본문")
    x = rc.compare(old_report(ii=short), old_report(ii=long), "가", 2017, {})["항목"][key]
    assert x["상태"] == "비교함" and x["닮음"], x          # 길어졌다는 이유만으로 버리지 않는다
    odd = p("6. 시장위험과 위험관리", *many, "다. 신제품 연구개발활동", "연구소입니다.", "7. 경영상의 주요계약 등", "없음")
    x = rc.compare(old_report(ii=short), old_report(ii=odd), "가", 2017, {})["항목"][key]
    assert x["상태"] == rc.UNKNOWN and "다른 항목" in x["이유"], x


if __name__ == "__main__":
    tests = [(k, v) for k, v in list(globals().items()) if k.startswith("test_")]
    for name, fn in tests:
        fn()
        print("통과", name)
    print(f"{len(tests)}개 모두 통과")
