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


def doc(gross, assets):
    return [{"path": (), "cells": ["Ⅲ. 매출총이익", gross, "1,111"]}, {"path": (), "cells": ["자 산 총 계", "", assets, "2,222"]}]


def test_corrected_numbers_need_first_report():
    rows = base(row("IS", "매출총이익", 300 * E8))
    assert p.score(rows, "2", "2")["상태"] == "찾음"                       # 처음 낸 보고서의 숫자
    assert p.score(rows, "9", "2")["상태"] == p.UNKNOWN                    # 정정본인데 확인할 원문이 없음
    assert p.score(rows, "9", "2", doc("30,000", "100,000"))["상태"] == "찾음"     # 백만원 표에 같은 숫자
    bad = p.score(rows, "9", "2", doc("29,000", "100,000"))
    assert bad["상태"] == p.UNKNOWN and "총이익" in bad["설명"]
    assert p.score(rows, "9", None, doc("30,000", "100,000"))["상태"] == p.UNKNOWN


def test_document_uses_current_year_only():
    assert not p.in_document(doc("29,000", "100,000"), "총이익", 1111 * 10**6)
    assert p.in_document(doc("(30,000)", "100,000"), "총이익", 300 * E8)


def test_first_filing_skips_corrections_and_extensions():
    items = [{"report_nm": "사업보고서제출기한연장신고서 (2020.12)", "rcept_no": "1"}, {"report_nm": "[기재정정]사업보고서 (2020.12)", "rcept_no": "3"},
             {"report_nm": "사업보고서 (2020.12)", "rcept_no": "2"}, {"report_nm": "사업보고서 (2020.06)", "rcept_no": "0"}]
    assert p.first_filing(items, 2020)["rcept_no"] == "2" and p.first_filing(items, 2019) is None


def test_financial_by_balance_sheet():
    assert not p.is_financial(base()) and p.is_financial([row("BS", "현금및예치금", 1), row("BS", "자산총계", 2)])


def test_near_years():
    assert p.near_years(range(2015, 2026)) == [2016, 2023]
    assert p.near_years([2018, 2019, 2020]) == [2018, 2020] and p.near_years([2020, 2021, 2022, 2023]) == [2020, 2023]
    assert p.near_years([2016]) is None


def test_request_limit():
    with tempfile.TemporaryDirectory() as d:
        old, p.CACHE = p.CACHE, d
        try:
            with open(os.path.join(d, "requests.txt"), "w") as w:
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
