"""profit_full.py 테스트. 인터넷·DART를 쓰지 않는다.  실행: python test_profit_full.py"""
import datetime as dt
import gzip
import io
import json
import os
import tempfile
import zipfile

import profit_data as p
import profit_full as f
import report_change as rc


class Fake:
    def __init__(self, body):
        self.body = body

    def get(self, name, **kw):
        return self.body


def fails(fn, *errors):
    try:
        fn()
    except errors:
        return True
    raise AssertionError("오류가 나야 함")


def test_list_errors_are_not_saved():
    ok = {"status": "000", "total_page": 1, "list": [{"report_nm": "사업보고서 (2016.12)"}]}
    assert json.loads(gzip.decompress(f.get_list(Fake(json.dumps(ok).encode()), "1")))["list"]
    assert f.get_list(Fake(b'{"status": "013"}'), "1")                                   # DART가 없다고 답함
    fails(lambda: f.get_list(Fake(b'{"status": "800"}'), "1"), rc.FetchError)              # 점검 중
    fails(lambda: f.get_list(Fake(b'{"status": "020"}'), "1"), f.Stop)                     # 한도 초과
    fails(lambda: f.get_list(Fake(b"<html>"), "1"), ValueError)
    fails(lambda: f.get_list(Fake(json.dumps({**ok, "total_page": 2}).encode()), "1"), rc.FetchError)


def test_doc_errors_are_not_missing():
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        z.writestr("7.xml", "원문")
    assert gzip.decompress(f.get_doc(Fake(b.getvalue()), "7")[0]).decode() == "원문"
    c = io.BytesIO()
    with zipfile.ZipFile(c, "w") as z:
        z.writestr("/7_00760.xml", "감사보고서")
        z.writestr("/7.xml", "원문")
    assert gzip.decompress(f.get_doc(Fake(c.getvalue()), "7")[0]).decode() == "원문"
    fails(lambda: f.get_doc(Fake(c.getvalue()), "8"), rc.FetchError)
    assert f.get_doc(Fake(b"<result><status>014</status></result>"), "7") == (None, "014")
    fails(lambda: f.get_doc(Fake(b"<result><status>900</status></result>"), "7"), rc.FetchError)
    fails(lambda: f.get_doc(Fake(b"<html>error</html>"), "7"), rc.FetchError)
    fails(lambda: f.get_doc(Fake(b"<result><status>020</status></result>"), "7"), f.Stop)
    fails(lambda: f.get_doc(Fake(b.getvalue()[:40]), "7"), zipfile.BadZipFile)             # 받다가 끊긴 파일


def test_queue_stops_after_repeated_failures():
    seen = []

    def work(x):
        seen.append(x[0])
        if x[0] in bad:
            raise rc.FetchError("실패")
    bad = {2, 4, 5}
    assert f.run_queue([(i,) for i in range(1, 8)], work, "시험") == 3 and len(seen) == 7
    bad = {2, 3, 4}
    seen.clear()
    fails(lambda: f.run_queue([(i,) for i in range(1, 8)], work, "시험"), f.Stop)
    assert seen == [1, 2, 3, 4]


def test_day_limit():
    with tempfile.TemporaryDirectory() as d:
        old, f.COUNT = f.COUNT, os.path.join(d, "n.json")
        try:
            with open(f.COUNT, "w") as w:
                json.dump({dt.datetime.now(f.KST).strftime("%Y-%m-%d"): f.DAY_LIMIT}, w)
            fails(lambda: f.counted_get("http://localhost"), SystemExit)
        finally:
            f.COUNT = old


FIRST = {"report_nm": "사업보고서 (2016.12)", "rcept_no": "20170331000001", "rcept_dt": "20170331", "corp_name": "가"}
FIX = {"report_nm": "[기재정정]사업보고서 (2016.12)", "rcept_no": "20170526000001", "rcept_dt": "20170526", "corp_name": "가"}


def test_need_doc():
    c = {"연도": 2016, "제외": "", "fs": "CFS"}
    assert f.need_doc(c, [FIRST]) is None and f.need_doc(c, [FIRST, FIX]) is FIRST
    assert f.need_doc({**c, "fs": "OFS"}, [FIRST]) is FIRST and f.need_doc({**c, "fs": ""}, [FIRST]) is FIRST
    assert f.need_doc({**c, "제외": "스팩"}, [FIRST, FIX]) is None and f.need_doc(c, [FIX]) is None
    assert not f.corrected([{**FIX, "report_nm": "[기재정정]사업보고서 (2015.12)"}], 2016)


def test_document_info():
    xml = ("<DOCUMENT><COMPANY-NAME AREGCIK=\"1\">주식회사 은행</COMPANY-NAME><SECTION-1><TITLE>III. 재무에 관한 사항</TITLE><SECTION-2>"
           "<TITLE>4. 재무제표</TITLE><TABLE><TR><TD>현금및예치금</TD><TD>1,000</TD></TR><TR><TD>자산총계</TD><TD>2,000</TD></TR></TABLE></SECTION-2></SECTION-1></DOCUMENT>")
    name, rows = f.document_info(xml, rc.parse(xml))
    assert name == "주식회사 은행" and p.is_financial(rows)
    assert f.document_info("<DOCUMENT></DOCUMENT>", [])[1] == []


def test_lost_by_correction():
    r = {"제외": "", "정정": "정정", "상태": p.UNKNOWN, "이유": p.OTHER}
    assert f.lost_by_correction(r) and not f.lost_by_correction({**r, "이유": p.NO_COGS}) and not f.lost_by_correction({**r, "정정": ""})


def test_broken_document_is_unknown():
    cell = {"연도": 2016, "종목코드": "000000", "시장": "KOSPI", "이름": "가", "제외": "", "fs": "CFS", "rows": [{"sj_div": "BS"}]}
    old = f.read_list, f.doc_path
    with tempfile.TemporaryDirectory() as d:
        path = os.path.join(d, "a.xml.gz")
        with gzip.open(path, "wb") as w:
            w.write("<DOCUMENT>가".encode("cp949") + b"\x80 \xff</DOCUMENT>")
        f.read_list, f.doc_path = lambda c: [FIRST, FIX], lambda *a: path
        try:
            r = f.build_cell(cell)
        finally:
            f.read_list, f.doc_path = old
    assert r["상태"] == p.UNKNOWN and "깨짐" in r["설명"] and r["점수"] == ""


def test_vehicle():
    assert f.vehicle("하이골드오션8호국제선박투자회사") == "선박투자회사" and f.vehicle("케이프이에스제4호기업인수목적") == "스팩"
    assert f.vehicle("에이위탁관리부동산투자회사") == "리츠·투자회사"
    assert not any(f.vehicle(n) for n in ("블리츠웨이", "인프라웨어", "두산인프라코어", "롯데지주", "엠벤처투자", "한국토지신탁", "한국자원투자개발", "아인스팩씨엔에스"))


def test_still_spac():
    def pl(*v):
        return [{"sj_div": "IS", "account_nm": n, "thstrm_amount": a} for n, a in v]
    none, some = pl(("영업수익", "0"), ("이자수익", "5")), pl(("Ⅰ. 수익(매출액)", "100"))
    assert f.no_sales(none) and not f.no_sales(some) and not f.no_sales([])
    after = "<P>가기업인수목적 주식회사와 2017년 1월 12일 합병등기를 완료</P>"
    assert f.still_spac(after, 2016, none) and not f.still_spac(after, 2016, some) and not f.still_spac(after, 2017, none)
    assert f.still_spac("<P>기업인수목적</P><TD>합병등기일</TD><TD>2017-01-12</TD>", 2016, none)
    assert not f.still_spac("<P>2017년 1월 12일 합병등기</P>", 2016, none) and not f.still_spac(None, 2016, none)


if __name__ == "__main__":
    tests = [(k, v) for k, v in list(globals().items()) if k.startswith("test_")]
    for name, fn in tests:
        fn()
        print("통과", name)
    print(f"{len(tests)}개 모두 통과")
