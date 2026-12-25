"""만든 예시로만 하는 테스트 (LIVE_PLAN.md 8절): live_score.py의 KRX 종가 참고 채점, monthly_data.py의 받은 시각 기록.

  .venv/bin/python test_live_krx.py

실제 시세·예측 파일은 읽지 않는다 (임시 폴더에서 실행).
"""
import csv
import gzip
import json
import os
import sys
import tempfile

import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import live_score as ls  # noqa: E402

END, NEXT = "2099-01-30", "2099-02-27"


def frame():
    # 분위 1: A(정상), B(주식수 바뀜) / 분위 2: C(정지로 다음 월말에 못 팖), D(정답 없음), E(정상, KRX 값 없음 아님)
    return pd.DataFrame({
        "종목코드": ["A", "B", "C", "D", "E"],
        "next_ret": [0.10, 1.00, -0.20, float("nan"), 0.05],     # 네이버 값
        "exit_date": [NEXT, NEXT, "2099-04-30", "", NEXT],
        "cap_dec": [1, 1, 2, 2, 2],
        "A 보유": [1, 0, 1, 0, 0], "B 보유": [1, 1, 0, 0, 0],
        "월말": END, "연도": 2099,
    })


NOW = {"A": [1000, 0, 100], "B": [500, 0, 100], "C": [800, 0, 50], "D": [100, 0, 10], "E": [2000, 0, 30]}
NXT = {"A": [1200, 0, 100], "B": [600, 0, 50], "C": [700, 0, 50], "E": [2100, 0, 30]}


def test_krx_reference():
    q, n = ls.krx_reference(frame(), NOW, NXT, NEXT)
    r = dict(zip(q["종목코드"], q["next_ret"]))
    assert abs(r["A"] - 0.20) < 1e-12           # KRX 1000 → 1200
    assert r["B"] == 1.00                        # 주식수 100 → 50: 네이버 값 그대로
    assert r["C"] == -0.20                       # 다음 월말에 못 팖: 네이버 값 그대로
    assert pd.isna(r["D"])                       # 정답 없음은 그대로
    assert abs(r["E"] - 0.05) < 1e-12            # KRX 2000 → 2100
    assert n == {"KRX 종가 사용": 2, "주식수 바뀌어 네이버 사용": 1, "그 밖에 네이버 사용": 1}
    sm = dict(zip(q["종목코드"], q["size_mean"]))
    assert abs(sm["A"] - (0.20 + 1.00) / 2) < 1e-12 and abs(sm["C"] - (-0.20 + 0.05) / 2) < 1e-12
    orig = frame()
    assert orig["next_ret"].iloc[0] == 0.10      # 원본은 바뀌지 않음


def write_cache(d, day, closes):
    os.makedirs(d, exist_ok=True)
    for mkt, codes in (("KOSPI", ["A", "B", "C"]), ("KOSDAQ", ["D", "E"])):
        with gzip.open(os.path.join(d, f"marketcap_{mkt}_{day}.json.gz"), "wt", encoding="utf-8") as f:
            json.dump({c: closes[c] for c in codes if c in closes}, f)


def test_reference_metrics_and_missing():
    old = os.getcwd()
    with tempfile.TemporaryDirectory() as tmp:
        os.chdir(tmp)
        try:
            data = os.path.join("live_data", "2099-02")
            os.makedirs(data)
            p = frame()
            p["size_mean"] = p.groupby("cap_dec")["next_ret"].transform("mean")
            # 캐시 없음 → 자료 없음, 예외 없음
            json.dump({"last_trading_day": NEXT.replace("-", "")}, open(os.path.join(data, "info.json"), "w"))
            row = ls.reference_metrics(p, p, END, data)
            assert row == {ls.REF + "상태": "자료 없음 (받아 둔 KRX 캐시 없음, 다시 받지 않음)"}
            # 그달 캐시는 이전 달 폴더, 다음 달 캐시는 이번 폴더
            write_cache(os.path.join("live_data", "2099-01", "cache"), END.replace("-", ""), NOW)
            write_cache(os.path.join(data, "cache"), NEXT.replace("-", ""), NXT)
            row = ls.reference_metrics(p, p, END, data)
            assert row[ls.REF + "상태"] == "계산함"
            assert row[ls.REF + "KRX 종가 사용"] == 2 and row[ls.REF + "주식수 바뀌어 네이버 사용"] == 1
            # A 보유 = A, C: A 초과 = 0.20 − 0.60 = −0.40, C 초과 = −0.20 − (−0.075) = −0.125 → 평균 −0.2625
            assert abs(row[ls.REF + "A 같은 크기 대비 비용 전(%p)"] - (-26.25)) < 1e-9
            # 주 채점 값(네이버)은 따로: A 초과 = 0.10 − 0.55, C 초과 = −0.20 − (−0.075) → 평균 −0.2875
            main = ls.metrics(p, END)
            assert abs(main["A 같은 크기 대비 비용 전(%p)"] - (-28.75)) < 1e-9
        finally:
            os.chdir(old)


def test_received_logger():
    import importlib
    sys.argv = ["monthly_data.py"]
    md = importlib.import_module("monthly_data")
    with tempfile.TemporaryDirectory() as tmp:
        calls = []

        def fake_cached(name, fetch):   # bt.cached처럼: 없으면 fetch 후 저장
            path = os.path.join(tmp, name + ".json.gz")
            if os.path.exists(path):
                return "cached"
            calls.append(name)
            with gzip.open(path, "wt") as f:
                f.write("[1]")
            return fetch()
        w = md.received_logger(fake_cached, tmp)
        assert w("naverv_A_1_2", lambda: [1]) == [1]
        assert w("naverv_A_1_2", lambda: [2]) == "cached"     # 두 번째는 다시 받지 않고 기록도 안 늘어남
        assert w("marketcap_KOSPI_20990130", lambda: {"A": 1}) == {"A": 1}
        rows = list(csv.reader(open(os.path.join(tmp, md.RECEIVED_CSV), encoding="utf-8-sig")))
        assert rows[0] == ["파일", "받은 시각(KST)"]
        assert [r[0] for r in rows[1:]] == ["naverv_A_1_2.json.gz", "marketcap_KOSPI_20990130.json.gz"]
        assert all(r[1].endswith("+09:00") for r in rows[1:])
        assert calls == ["naverv_A_1_2", "marketcap_KOSPI_20990130"]



def test_clean_data_log_received():
    import clean_data as cd
    with tempfile.TemporaryDirectory() as tmp:
        for name in ("krxraw_A.json.gz", "krxraw_B.json.gz"):
            cd.log_received(os.path.join(tmp, name))
        rows = list(csv.reader(open(os.path.join(tmp, "received.csv"), encoding="utf-8-sig")))
        assert rows[0] == ["파일", "받은 시각(KST)"] and [r[0] for r in rows[1:]] == ["krxraw_A.json.gz", "krxraw_B.json.gz"]
        assert all(r[1].endswith("+09:00") for r in rows[1:])

if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("통과", name)
