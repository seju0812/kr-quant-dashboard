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
            assert cd.load_krx_raw("000010", "2099-01-30") is None       # 실패: 저장 안 함 → 다음 실행에서 다시 todo
            assert cd.load_krx_raw("000020", "2099-01-30") == []         # 진짜 자료 없음
            path, _, _ = cd.krx_raw_path("000020", "2099-01-30")
            assert "자료 없음" in json.load(gzip.open(path, "rt"))["note"]
            # 다시 실행: 실패했던 것만 다시 조회, 이번엔 성공
            seen = []

            def query2(code, start, end):
                seen.append(code)
                return [["20990130", 100.0, 0], ["20990205", 50.0, 10]], "ISIN KR7000010000"
            cd.fetch_vanished(query2)
            assert seen == ["000010"] and cd.load_krx_raw("000010", "2099-01-30")[-1] == ["20990205", 50.0, 10]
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


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("통과", name)
