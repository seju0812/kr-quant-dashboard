"""만든 예시로만 하는 테스트 (LIVE_PLAN.md 9절): KRX Open API 경로, pykrx로 돌아가지 않기, --fetch-vanished 조회 실패 구분.

  .venv/bin/python test_live_openapi.py

실제 KRX·네이버에 요청하지 않는다 (가짜 응답, 임시 폴더).
"""
import csv
import datetime as dt
import gzip
import json
import os
import subprocess
import sys
import tempfile

import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import krx_openapi as ko  # noqa: E402

ko.PACER = None   # 테스트: 실제 요청 횟수 파일에 세지 않고 기다리지 않음 (Pacer는 따로 시험)

KEY = "TESTKEY-SHOULD-NOT-APPEAR"
DAY = "20991230"
ROW = {"BAS_DD": DAY, "ISU_CD": "000001", "ISU_NM": "가", "MKT_NM": "KOSPI", "SECT_TP_NM": "", "TDD_CLSPRC": "1,000",
       "MKTCAP": "5000000", "LIST_SHRS": "5000"}


class Resp:
    def __init__(self, status, body):
        self.status_code, self._body = status, body
        self.text = body if isinstance(body, str) else json.dumps(body)

    def json(self):
        if isinstance(self._body, str):
            raise ValueError("not json")
        return self._body


def fake_get(resp, calls):
    def get(url, params=None, headers=None, timeout=None):
        calls.append((url, params, headers))
        if isinstance(resp, Exception):
            raise resp
        return resp
    return get


def raises(exc, fn, *a, **kw):
    try:
        fn(*a, **kw)
    except exc as e:
        return e
    raise AssertionError(f"{exc.__name__}가 나지 않음")


def test_fetch_format_and_no_retry():
    """명세서대로: GET {BASE}{서비스}?basDd=, 헤더 AUTH_KEY, 응답 OutBlock_1. 실패하면 한 번만 부르고 멈춤, 키는 메시지에 없음."""
    calls = []
    rows = ko.fetch("stk_bydd_trd", DAY, KEY, get=fake_get(Resp(200, {"OutBlock_1": [ROW]}), calls))
    assert rows == [ROW]
    url, params, headers = calls[0]
    assert url == "https://data-dbg.krx.co.kr/svc/apis/sto/stk_bydd_trd" and params == {"basDd": DAY} and headers == {"AUTH_KEY": KEY}
    for resp, word in ((Resp(401, f"Unauthorized key={KEY}"), "HTTP 401"), (Resp(200, "<html>승인 대기</html>"), "JSON이 아님"),
                       (Resp(200, {"respMsg": "x"}), "OutBlock_1 없음"), (Resp(200, {"OutBlock_1": []}), "빈 목록"),
                       (ConnectionError(f"https://x?{KEY}"), "연결 실패")):
        calls = []
        e = raises(ko.KrxOpenApiError, ko.fetch, "stk_bydd_trd", DAY, KEY, get=fake_get(resp, calls))
        assert word in str(e) and KEY not in str(e), str(e)
        assert len(calls) == 1          # 다시 시도하지 않음


def test_cached_rows_and_received_log():
    with tempfile.TemporaryDirectory() as tmp:
        calls = []
        now = dt.datetime(2099, 12, 31, 8, 30, tzinfo=ko.KST)
        get = fake_get(Resp(200, {"OutBlock_1": [ROW]}), calls)
        assert ko.cached_rows("stk_bydd_trd", DAY, tmp, key=KEY, get=get, now=now) == [ROW]
        assert ko.cached_rows("stk_bydd_trd", DAY, tmp, key=KEY, get=get, now=now) == [ROW]
        assert len(calls) == 1          # 캐시가 있으면 다시 받지 않음
        rows = list(csv.reader(open(os.path.join(tmp, "received.csv"), encoding="utf-8-sig")))
        assert rows == [["파일", "받은 시각(KST)"], [f"openapi_stk_bydd_trd_{DAY}.json.gz", "2099-12-31T08:30:00+09:00"]]
        raises(ko.KrxOpenApiError, ko.cached_rows, "ksq_bydd_trd", DAY, tmp, key=KEY, get=get, offline=True)
        assert len(calls) == 1


def test_market_caps_shape_and_blank_stops():
    with tempfile.TemporaryDirectory() as tmp:
        get = fake_get(Resp(200, {"OutBlock_1": [ROW, dict(ROW, ISU_CD="000002", MKTCAP="0")]}), [])
        assert ko.market_caps(DAY, "KOSPI", tmp, key=KEY, get=get) == {"000001": [1000.0, 5000000.0, 5000.0],
                                                                       "000002": [1000.0, 0.0, 5000.0]}
    with tempfile.TemporaryDirectory() as tmp:     # 빈 값을 건너뛰면 목록이 조용히 줄어듦 → 멈춤
        get = fake_get(Resp(200, {"OutBlock_1": [ROW, dict(ROW, ISU_CD="000003", MKTCAP="-")]}), [])
        raises(ko.KrxOpenApiError, ko.market_caps, DAY, "KOSPI", tmp, key=KEY, get=get)
    with tempfile.TemporaryDirectory() as tmp:     # 응답 날짜가 요청과 다르면 멈춤
        get = fake_get(Resp(200, {"OutBlock_1": [dict(ROW, BAS_DD="20991229")]}), [])
        raises(ko.KrxOpenApiError, ko.market_caps, DAY, "KOSPI", tmp, key=KEY, get=get)


def test_require_ready_next_day_0800():
    raises(ko.KrxOpenApiError, ko.require_ready, "20261230", now=dt.datetime(2026, 12, 31, 7, 59, tzinfo=ko.KST))
    ko.require_ready("20261230", now=dt.datetime(2026, 12, 31, 8, 0, tzinfo=ko.KST))


def test_new_path_does_not_import_pykrx():
    """실시간 경로의 모듈을 import해도 pykrx가 들어오지 않는다 (pykrx는 import만 해도 로그인할 수 있음)."""
    code = ("import sys; sys.argv=['x']; import monthly_data, clean_data, live_predict, live_score, krx_openapi; "
            "assert 'pykrx' not in sys.modules, 'pykrx imported'; print('ok')")
    r = subprocess.run([sys.executable, "-c", code], cwd=HERE, capture_output=True, text=True,
                       env={**os.environ, "KRX_ID": "", "KRX_PW": ""})
    assert r.returncode == 0 and r.stdout.strip().endswith("ok"), r.stderr[-500:]


def test_live_caps_stop_without_pykrx_fallback():
    """실시간: Open API가 실패하면 멈추고, pykrx는 부르지도 import하지도 않는다."""
    import importlib
    sys.argv = ["monthly_data.py"]
    md = importlib.import_module("monthly_data")
    bt = md.bt
    saved = (md.LIVE, md.MARKET, bt.KRX_CACHE, bt.CACHE_READ_DIRS, bt.OFFLINE, bt.BLOCK_PYKRX, ko.fetch, ko.load_key)
    with tempfile.TemporaryDirectory() as tmp:
        try:
            md.LIVE, md.MARKET, bt.KRX_CACHE, bt.CACHE_READ_DIRS, bt.OFFLINE, bt.BLOCK_PYKRX = True, "KOSPI", tmp, [], False, True
            ko.load_key = lambda *a: KEY

            def bad(*a, **kw):
                raise ko.KrxOpenApiError("HTTP 403 승인 안 됨")
            ko.fetch = bad
            raises(ko.KrxOpenApiError, md.krx_caps, "20261130")
            assert not os.path.exists(os.path.join(tmp, "marketcap_KOSPI_20261130.json.gz"))
            e = raises(bt.KrxError, getattr, bt.stock, "get_market_cap")
            assert "pykrx" in str(e)
            past = "20200102"   # 08:00 조건을 지난 날짜
            ko.fetch = lambda service, day, key, get=None: [dict(ROW, BAS_DD=past)] if "bydd" in service else \
                [{"ISU_SRT_CD": "000001", "ISU_ABBRV": "가", "KIND_STKCERT_TP_NM": "보통주", "SECUGRP_NM": "주권", "SECT_TP_NM": ""}]
            assert md.krx_caps(past) == {"000001": [1000.0, 5000000.0, 5000.0]}          # 예전과 같은 이름·형식으로 캐시
            assert os.path.exists(os.path.join(tmp, f"marketcap_KOSPI_{past}.json.gz"))
            assert os.path.exists(os.path.join(tmp, f"openapi_stk_bydd_trd_{past}.json.gz"))
            assert md.krx_names(past) == {"000001": "가"}
            raises(ko.KrxOpenApiError, md.krx_caps, "20991230")    # 다음 날 08:00 전 날짜는 받지 않음
        finally:
            md.LIVE, md.MARKET, bt.KRX_CACHE, bt.CACHE_READ_DIRS, bt.OFFLINE, bt.BLOCK_PYKRX, ko.fetch, ko.load_key = saved
    assert "pykrx" not in sys.modules


def _vanished_setup(tmp, cd):
    cd.DATA_DIR, cd.WRITE_CACHE, cd.CACHE_DIRS = tmp, os.path.join(tmp, "cache"), [os.path.join(tmp, "cache")]
    pd.DataFrame({"종목코드": ["000010", "000020"], "월말": ["2099-01-30", "2099-01-30"]}).to_csv(
        os.path.join(tmp, cd.OUT_VANISHED_TODO), index=False, encoding="utf-8-sig")


def test_fetch_vanished_failure_is_not_no_data():
    """조회 실패는 저장하지 않고 멈춘다 (예전: '자료 없음'으로 저장 → −100%). 조회 성공·자료 없음만 []로 저장."""
    import clean_data as cd
    saved = (cd.DATA_DIR, cd.WRITE_CACHE, cd.CACHE_DIRS)
    with tempfile.TemporaryDirectory() as tmp:
        try:
            _vanished_setup(tmp, cd)

            def query(code, start, end):
                if code == "000010":
                    raise ConnectionError("KRX 로그인 실패")
                return [], "ISIN KR7000020000"          # 조회는 됐는데 자료 없음 (정리매매 없음)
            raises(cd.VanishedFetchError, cd.fetch_vanished, query)
            assert cd.load_krx_raw("000010", "2099-01-30") is None       # 실패: 저장 안 함
            assert cd.load_krx_raw("000020", "2099-01-30") is None       # 실패하면 바로 멈춰 다음 종목은 묻지 않음
            # 다시 실행 (이어받기): 000010 성공, 000020은 조회 성공·자료 없음
            seen = []

            def query2(code, start, end):
                seen.append(code)
                if code == "000020":
                    return [], "ISIN KR7000020000"
                return [["20990130", 100.0, 0], ["20990205", 50.0, 10]], "ISIN KR7000010000"
            cd.fetch_vanished(query2)
            assert seen == ["000010", "000020"] and cd.load_krx_raw("000010", "2099-01-30")[-1] == ["20990205", 50.0, 10]
            assert cd.load_krx_raw("000020", "2099-01-30") == []         # 진짜 자료 없음
            path, _, _ = cd.krx_raw_path("000020", "2099-01-30")
            assert "자료 없음" in json.load(gzip.open(path, "rt"))["note"]
            seen.clear()
            cd.fetch_vanished(query2)
            assert seen == []                                            # 저장한 종목은 다시 묻지 않음
        finally:
            cd.DATA_DIR, cd.WRITE_CACHE, cd.CACHE_DIRS = saved


def test_old_failure_cache_stops_clean_and_score():
    """예전 방식으로 '조회 실패'가 저장된 캐시가 있으면 clean_data도 live_score도 −100%로 계산하지 않고 멈춘다."""
    import clean_data as cd
    import live_score as ls
    saved = (cd.DATA_DIR, cd.WRITE_CACHE, cd.CACHE_DIRS)
    with tempfile.TemporaryDirectory() as tmp:
        try:
            _vanished_setup(tmp, cd)
            path, _, _ = cd.krx_raw_path("000010", "2099-01-30")
            os.makedirs(os.path.dirname(path))
            with gzip.open(path, "wt", encoding="utf-8") as f:
                json.dump({"rows": [], "note": "조회 실패 ConnectionError: x"}, f)
            raises(cd.VanishedFetchError, cd.load_krx_raw, "000010", "2099-01-30")
            assert ls.vanished_fetch_failures(tmp) == [path]
            raises(SystemExit, ls.require_no_fetch_failures, tmp)
            os.remove(path)
            with gzip.open(path, "wt", encoding="utf-8") as f:     # 조회 성공·자료 없음은 채점 가능
                json.dump({"rows": [], "note": "ISIN X (조회 성공, 자료 없음)"}, f)
            assert cd.load_krx_raw("000010", "2099-01-30") == [] and ls.vanished_fetch_failures(tmp) == []
        finally:
            cd.DATA_DIR, cd.WRITE_CACHE, cd.CACHE_DIRS = saved


def test_pacer_gap_and_daily_limit():
    t = [0.0]
    slept = []

    def sleep(x):
        slept.append(x)
        t[0] += x
    with tempfile.TemporaryDirectory() as tmp:
        f = os.path.join(tmp, "calls.json")
        p = ko.Pacer(count_file=f, gap=1.0, limit=3, clock=lambda: t[0], sleep=sleep, today="2099-01-02")
        p.wait()
        t[0] += 0.3
        p.wait()
        assert abs(slept[0] - 0.7) < 1e-9                 # 요청 사이 1초
        p.wait()
        raises(ko.KrxOpenApiError, p.wait)               # 하루 상한
        assert json.load(open(f)) == {"2099-01-02": 3}
        q = ko.Pacer(count_file=f, limit=3, today="2099-01-02")   # 다시 실행해도 파일의 합계로 멈춤
        raises(ko.KrxOpenApiError, q.wait)


# 날짜별 전 종목 응답 (가짜): 2020-01-01(수)은 휴장일, 01-02·01-03 거래일, 01-04·05 주말
DAYS = {"20200101": ([], []), "20200102": ([dict(ROW, BAS_DD="20200102", ISU_CD="000010", TDD_CLSPRC="500", ACC_TRDVOL="0")],
                                           [dict(ROW, BAS_DD="20200102", ISU_CD="000020", TDD_CLSPRC="9", ACC_TRDVOL="77")]),
        "20200103": ([dict(ROW, BAS_DD="20200103", ISU_CD="000010", TDD_CLSPRC="-", ACC_TRDVOL="0")],
                     [dict(ROW, BAS_DD="20200103", ISU_CD="000030", TDD_CLSPRC="1", ACC_TRDVOL="1")]),
        "20200106": ([dict(ROW, BAS_DD="20200106", ISU_CD="000099")], [dict(ROW, BAS_DD="20200106", ISU_CD="000098")])}
CAL = ["20200102", "20200103", "20200106"]


def day_get(calls, fail_on=None, days=DAYS):
    def get(url, params=None, headers=None, timeout=None):
        day = params["basDd"]
        calls.append((url.rsplit("/", 1)[1], day))
        if fail_on and day == fail_on:
            raise ConnectionError("down")
        kospi, kosdaq = days[day]
        return Resp(200, {"OutBlock_1": kospi if "stk_" in url else kosdaq})
    return get


def test_raw_series_holiday_absent_shared_and_resume():
    with tempfile.TemporaryDirectory() as tmp:
        calls = []
        # 01-03에서 연결 실패 → 멈춤, 받은 날짜(01-01, 01-02)는 캐시에 남음
        e = raises(ko.KrxOpenApiError, ko.raw_series, "000010", "20200101", "20201231", tmp, trading_days=CAL,
                   key=KEY, get=day_get(calls, fail_on="20200103"))
        assert "연결 실패" in str(e)
        assert [d for _, d in calls] == ["20200101", "20200101", "20200102", "20200102", "20200103"]   # 주말은 묻지 않음
        calls.clear()
        rows, note = ko.raw_series("000010", "20200101", "20201231", tmp, trading_days=CAL, key=KEY, get=day_get(calls))
        assert [d for _, d in calls] == ["20200103", "20200103", "20200106", "20200106"]                 # 이어받기
        assert rows == [["20200102", 500.0, 0]]          # 01-03은 종가 '-'라 넣지 않음 (pykrx와 같은 규칙), 01-06은 종목 없음
        assert "거래일 3, 휴장일 1, 그 종목 없는 거래일 1" in note, note
        calls.clear()
        rows, note = ko.raw_series("000020", "20200101", "20201231", tmp, trading_days=CAL, key=KEY, get=day_get(calls))
        assert calls == [] and rows == [["20200102", 9.0, 77]]        # 같은 날짜 응답을 다른 종목이 같이 씀 (요청 0)
        assert json.load(gzip.open(os.path.join(tmp, "openapi_stk_bydd_trd_20200101.json.gz"), "rt")) == []   # 휴장일 저장


def test_raw_series_mismatch_stops():
    with tempfile.TemporaryDirectory() as tmp:     # 달력상 거래일인데 빈 응답 → 조회 실패로 보고 멈춤, 저장 안 함
        days = dict(DAYS, **{"20200102": ([], [])})
        e = raises(ko.KrxOpenApiError, ko.raw_series, "000010", "20200102", "20200102", tmp, trading_days=CAL,
                   key=KEY, get=day_get([], days=days))
        assert "거래일인데 빈 응답" in str(e) and not os.listdir(tmp)
    with tempfile.TemporaryDirectory() as tmp:     # 달력상 휴장일인데 자료 있음 → 멈춤
        days = dict(DAYS, **{"20200101": ([dict(ROW, BAS_DD="20200101")], [dict(ROW, BAS_DD="20200101", ISU_CD="000002")])})
        e = raises(ko.KrxOpenApiError, ko.raw_series, "000010", "20200101", "20200102", tmp, trading_days=CAL,
                   key=KEY, get=day_get([], days=days))
        assert "휴장일인데" in str(e)
    with tempfile.TemporaryDirectory() as tmp:     # 달력 없이: 한 시장만 빈 응답 → 멈춤
        days = dict(DAYS, **{"20200102": (DAYS["20200102"][0], [])})
        e = raises(ko.KrxOpenApiError, ko.raw_series, "000010", "20200102", "20200102", tmp, key=KEY, get=day_get([], days=days))
        assert "한 시장만" in str(e)


def test_live_fetch_vanished_uses_openapi_not_pykrx():
    """실시간 폴더의 --fetch-vanished는 Open API 일별매매정보로 krxraw_를 만든다 (pykrx 없음). 형식 [날짜, 원래 종가, 거래량]."""
    import clean_data as cd
    saved = (cd.DATA_DIR, cd.WRITE_CACHE, cd.CACHE_DIRS, cd.END_DAY, ko.fetch_raw, ko.load_key)
    with tempfile.TemporaryDirectory() as tmp:
        try:
            cd.DATA_DIR, cd.WRITE_CACHE, cd.CACHE_DIRS, cd.END_DAY = tmp, os.path.join(tmp, "cache"), [os.path.join(tmp, "cache")], "20200131"
            os.makedirs(cd.WRITE_CACHE)
            with gzip.open(os.path.join(cd.WRITE_CACHE, f"naverv_005930_{cd.HISTORY_START}_20200131.json.gz"), "wt") as f:
                json.dump([[d, 1.0, 1] for d in ["20191231"] + CAL], f)              # 거래일 달력
            pd.DataFrame({"종목코드": ["000010", "000020"], "월말": ["2019-12-31", "2019-12-31"]}).to_csv(
                os.path.join(tmp, cd.OUT_VANISHED_TODO), index=False, encoding="utf-8-sig")
            days = dict(DAYS, **{"20191231": ([dict(ROW, BAS_DD="20191231", ISU_CD="000010", TDD_CLSPRC="600", ACC_TRDVOL="0")], [])})
            days["20191231"] = (days["20191231"][0], [dict(ROW, BAS_DD="20191231", ISU_CD="000020", TDD_CLSPRC="8", ACC_TRDVOL="5")])
            calls = []
            ko.load_key = lambda *a: KEY
            ko.fetch_raw = lambda service, day, key, get=None, pacer=None: \
                (calls.append((service, day)), days[day][0 if service.startswith("stk") else 1])[1]
            cd.fetch_vanished()
            assert cd.load_krx_raw("000010", "2019-12-31") == [["20191231", 600.0, 0], ["20200102", 500.0, 0]]
            assert cd.load_krx_raw("000020", "2019-12-31") == [["20191231", 8.0, 5], ["20200102", 9.0, 77]]
            path, _, _ = cd.krx_raw_path("000010", "2019-12-31")
            assert json.load(gzip.open(path, "rt"))["note"].startswith("KRX Open API 일별매매정보 20191231~20200106")
            # 월말(12-31, 정리매매 비율의 기준 가격)부터 달력의 마지막 거래일(01-06)까지의 평일. 01-01은 휴장일이지만 물어서 확인하고,
            # 01-04·05는 주말이라 묻지 않는다. 날짜·시장마다 정확히 한 번: 두 번째 종목(000020)은 저장된 응답을 같이 쓴다.
            asked = ["20191231", "20200101", "20200102", "20200103", "20200106"]
            assert sorted(calls) == sorted((s, d) for d in asked for s in ("stk_bydd_trd", "ksq_bydd_trd")), calls
            calls.clear()
            cd.fetch_vanished()                          # 다시 실행: 저장된 것을 쓰고 요청하지 않음
            assert calls == []
            assert "pykrx" not in sys.modules
        finally:
            cd.DATA_DIR, cd.WRITE_CACHE, cd.CACHE_DIRS, cd.END_DAY, ko.fetch_raw, ko.load_key = saved


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("통과", name)
