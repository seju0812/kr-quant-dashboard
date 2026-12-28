"""profit_data.py 테스트. 인터넷·DART를 쓰지 않는다.  실행: python test_profit_data.py"""
import json
import os
import tempfile

import profit_data as p
import report_change as rc


def row(sj, name, won, prev=1):
    return {"sj_div": sj, "account_nm": name, "account_id": "", "thstrm_amount": "" if won is None else str(won), "frmtrm_amount": str(prev), "rcept_no": "1"}


def base(*more, assets=1000 * 10**8, debt=400 * 10**8, eq=600 * 10**8):
    return [row("BS", "유동자산", 1), row("BS", "자산총계", assets), row("BS", "부채총계", debt), row("BS", "자본총계", eq), *more]


E8 = 10**8


def test_gross_profit_used():
    m = p.measure(base(row("IS", "Ⅲ. 매출총이익(손실)", 300 * E8), row("IS", "매출액", 900 * E8), row("IS", "매출원가", 600 * E8)))
    assert m["상태"] == "찾음" and m["총이익"] == 300 * E8 and m["자산"] == 1000 * E8 and m["방법"] == "매출총이익"


def test_sales_minus_cost_when_no_gross():
    m = p.measure(base(row("CIS", "수익(매출액)", 900 * E8), row("CIS", "매출원가", 600 * E8)))
    assert m["총이익"] == 300 * E8 and m["방법"] == "매출액-매출원가"
    assert p.measure(base(row("CIS", "수익(매출액)", 900 * E8), row("CIS", "매출원가", -600 * E8)))["총이익"] == 300 * E8


def test_no_cost_is_unknown_not_zero():
    for more in ([row("IS", "영업수익", 900 * E8), row("IS", "영업비용", 600 * E8)], [row("IS", "매출액", 900 * E8), row("IS", "매출원가", None)],
                 [row("IS", "영업수익", 900 * E8), row("IS", "금융원가", 5 * E8)]):
        m = p.measure(base(*more))
        assert m["상태"] == p.UNKNOWN and m["이유"] == p.NO_COGS and "총이익" not in m, m
    assert p.measure([])["이유"] == p.NO_API


def test_mistagged_gross_id_is_ignored():
    r = row("CIS", "영업수익", 900 * E8)
    r["account_id"] = "ifrs-full_GrossProfit"
    assert p.measure(base(r))["상태"] == p.UNKNOWN


def test_inconsistent_numbers_are_unknown():
    assert p.measure(base(row("IS", "매출총이익", 200 * E8), row("IS", "매출액", 900 * E8), row("IS", "매출원가", 600 * E8)))["상태"] == p.UNKNOWN
    assert p.measure(base(row("IS", "매출총이익", 200 * E8), assets=5 * E8))["상태"] == p.UNKNOWN
    assert p.measure(base(row("IS", "매출총이익", 200 * E8), row("IS", "매출총이익", 100 * E8)))["상태"] == p.UNKNOWN


def test_gross_loss_sign():
    m = p.measure(base(row("IS", "매출총손실", 100 * E8), row("IS", "매출액", 500 * E8), row("IS", "매출원가", 600 * E8)))
    assert m["총이익"] == -100 * E8


def table(*rows):
    return "<TABLE><TBODY>" + "".join("<TR>" + "".join(f"<TD>{c}</TD>" for c in r) + "</TR>" for r in rows) + "</TBODY></TABLE>"


def fs(title, k, unit="백만원", head=("과목", "주석", "제 11 기", "제 10 기")):
    """총이익 300×k억, 자산 1000×k억짜리 재무제표 한 벌. 주석 번호 칸이 끼어 있고 전기 숫자는 다르다."""
    n = lambda v: f"{v * k:,}"
    return f"<SECTION-2><TITLE>{title}</TITLE><P>(단위 : {unit})</P>" + table(
        head, ("자 산 총 계", "", n(100000), "7,777"), ("부채총계", "", n(40000), "7,000"), ("자본총계", "", n(60000), "777")) + table(
        head, ("Ⅰ. 매출액", "4,5", n(90000), "9,999"), ("Ⅱ. 매출원가", "4", n(60000), "8,888"), ("Ⅲ. 매출총이익", "", n(30000), "1,111")) + "</SECTION-2>"


NONE = "<SECTION-2><TITLE>2. 연결재무제표</TITLE><P>해당사항 없음</P></SECTION-2>"


def parsed(*parts):
    return rc.parse("<SECTION-1><TITLE>III. 재무에 관한 사항</TITLE>" + "".join(parts) + "</SECTION-1>")


def test_document_current_year_and_unit():
    m, kind = p.read_document(parsed(fs("2. 연결재무제표", 1), fs("4. 재무제표", 2)))
    assert (m["상태"], m["총이익"], m["자산"], kind) == ("찾음", 300 * E8, 1000 * E8, "연결"), m
    m, _ = p.read_document(parsed(fs("2-1. 연결 재무상태표", 1, head=("", "주석", "제 10 기", "제 11 기"))))
    assert m["총이익"] == 1111 * 10**6 and m["자산"] == 7777 * 10**6      # 칸 순서가 아니라 기수로 고른다


def test_document_not_sure_is_unknown():
    assert p.read_document(parsed(fs("2. 연결재무제표", 1, unit="천달러")))[0]["상태"] == p.UNKNOWN
    assert p.read_document(parsed(fs("2. 연결재무제표", 1, head=("과목", "", "", ""))))[0]["상태"] == p.UNKNOWN
    assert p.read_document(parsed(fs("2. 연결재무제표", 10**6)))[0]["상태"] == p.UNKNOWN      # 단위가 틀린 보고서
    # 연결이 있는데 못 읽으면 별도로 바꾸지 않는다
    m, kind = p.read_document(parsed(fs("2. 연결재무제표", 1, unit="천달러"), fs("4. 재무제표", 2)))
    assert m["상태"] == p.UNKNOWN and kind == "연결"


def test_corrected_numbers_read_from_first_report():
    rows = base(row("IS", "매출총이익", 299 * E8))
    both = parsed(fs("2. 연결재무제표", 1), fs("4. 재무제표", 2))
    assert p.score(rows, "CFS", "2", "2")[0]["총이익"] == 299 * E8                  # API가 처음 낸 보고서
    assert p.score(rows, "CFS", "9", "2", both)[0]["총이익"] == 300 * E8            # 정정본이면 원문의 숫자
    assert p.score(rows, "CFS", "9", "2")[0]["상태"] == p.UNKNOWN                   # 원문이 없음
    assert p.score(rows, "CFS", "9", None, both)[0]["상태"] == p.UNKNOWN            # 처음 낸 보고서를 모름


def test_separate_only_api_uses_consolidated_document():
    rows = base(row("IS", "매출총이익", 299 * E8))
    both = parsed(fs("2. 연결재무제표", 1), fs("4. 재무제표", 2))
    for api_no in ("2", "9"):
        m, kind, _ = p.score(rows, "OFS", api_no, "2", both)
        assert kind == "연결" and m["총이익"] == 300 * E8
    m, kind, source = p.score(rows, "OFS", "2", "2", parsed(NONE, fs("4. 재무제표", 2)))
    assert kind == "별도" and source == "API" and m["총이익"] == 299 * E8


def test_first_filing_skips_corrections_and_extensions():
    items = [{"report_nm": "사업보고서제출기한연장신고서 (2020.12)", "rcept_no": "1"}, {"report_nm": "[기재정정]사업보고서 (2020.12)", "rcept_no": "3"},
             {"report_nm": "사업보고서 (2020.12)", "rcept_no": "2"}, {"report_nm": "사업보고서 (2020.06)", "rcept_no": "0"}]
    assert p.first_filing(items, 2020)["rcept_no"] == "2" and p.first_filing(items, 2019) is None


def test_first_filing_attachment_versions():
    add = {"report_nm": "[첨부추가]사업보고서 (2016.12)", "rcept_no": "20170331000002", "rcept_dt": "20170331"}
    fix = {"report_nm": "[기재정정]사업보고서 (2016.12)", "rcept_no": "20170526000001", "rcept_dt": "20170526"}
    assert p.first_filing([fix, add], 2016)["rcept_dt"] == "20170331"
    assert p.first_filing([fix], 2016) is None                                    # 처음 숫자를 알 수 없음
    assert p.first_filing([{**fix, "rcept_no": "20170330000001"}, add], 2016) is None   # 정정 뒤에 첨부만 추가한 것


def test_financial_by_balance_sheet():
    assert not p.is_financial(base()) and p.is_financial([row("BS", "현금및예치금", 1), row("BS", "자산총계", 2)])


def test_excluded_uses_that_year():
    bank = [row("BS", "현금및예치금", 1), row("BS", "자산총계", 2)]
    assert p.excluded("105560", "KB금융", "649", "금융기타", bank) == "금융업"      # 2023년부터의 일괄 파일
    assert p.excluded("105560", "KB금융", "649", "", bank) == "금융업"
    assert p.excluded("105560", "주식회사 KB금융지주", "", "", bank) == "금융업"      # 그 전: 일괄 파일에 없어 원문으로
    assert p.excluded("086790", "하나금융지주", "649", "", base()) == "금융업"       # 유동자산 줄이 있어도
    assert p.excluded("039490", "키움증권", "661", "", base()) == "금융업"
    assert p.excluded("003550", "LG", "649", "", base()) == ""                    # 일반 지주회사
    assert p.excluded("009150", "삼성전기", "262", "", bank) == ""                 # 업종을 알면 유동자산 줄은 보지 않음
    assert p.excluded("900110", "이스트아시아홀딩스", "649", "", base()) == "외국 회사"
    assert p.excluded("226340", "에이치엠씨아이비제3호기업인수목적주식회사", "", "", base()) == "스팩"
    assert p.excluded("369370", "블리츠웨이", "591", "", base()) == ""              # 이름 속의 '리츠'
    assert p.excluded("138040", "메리츠금융지주", "649", "", base()) == "금융업"
    assert p.excluded("330590", "롯데리츠", "681", "", base()) == p.excluded("088260", "이리츠코크렙", "681") == "리츠·투자회사"
    assert p.excluded("005935", "삼성전자우", "264", "", base()) == "우선주"


def test_bulk_heads():
    old = ["업종", "항목명", "", "당기", "", "", "전기", "전전기", ""]
    new = ["업종", "항목명", "당기", "전기", "전전기", ""]
    assert p.current_range(old, False) == (2, 4) and p.current_range(new, False) == (2, 3) and p.current_range(new, True) == (2, 3)
    try:
        p.current_range(["항목명", "전기", "당기"], True)
        raise AssertionError("다른 머리글을 받아들임")
    except ValueError:
        pass


def test_near_years():
    assert p.near_years(range(2015, 2026)) == [2016, 2023]
    assert p.near_years([2018, 2019, 2020]) == [2018, 2020] and p.near_years([2020, 2021, 2022, 2023]) == [2020, 2023]
    assert p.near_years([2016]) is None


def test_request_limit():
    with tempfile.TemporaryDirectory() as d:
        old, p.CACHE = p.CACHE, d
        try:
            with open(os.path.join(d, "requests2.txt"), "w") as w:
                w.write(str(p.LIMIT))
            try:
                p.counted_get("http://localhost")
                raise AssertionError("멈추지 않음")
            except SystemExit:
                pass
        finally:
            p.CACHE = old


if __name__ == "__main__":
    tests = [(k, v) for k, v in list(globals().items()) if k.startswith("test_")]
    for name, fn in tests:
        fn()
        print("통과", name)
    print(f"{len(tests)}개 모두 통과")
