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
    assert rc.unmatched(b, a) == [] and rc.similarity(a, b)["코사인"] > 0.999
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


if __name__ == "__main__":
    tests = [(k, v) for k, v in list(globals().items()) if k.startswith("test_")]
    for name, fn in tests:
        fn()
        print("통과", name)
    print(f"{len(tests)}개 모두 통과")
