"""기말 환율: 한국은행 ECOS 731Y001(주요국 통화의 대원화환율, 일별)에서 12월 31일 또는 그 전 마지막 고시일의 값.

  .venv/bin/python report_fx.py 2025      # 받아서 화면에 표시 (통화마다 요청 한 번, 받은 값은 ecos_cache/에 저장)

없는 통화(예: 이라크 디나르, 나이지리아 나이라)는 목록에 없다 → 쓰는 쪽에서 '확인 불가'.
"""
import sys

import ecos

TABLE = "731Y001"
# 통화: (항목 코드, 고시 단위). 2026-12-28 StatisticItemList에서 이름을 확인함
ITEMS = {
    "USD": ("0000001", 1), "CNY": ("0000053", 1), "JPY": ("0000002", 100), "EUR": ("0000003", 1), "GBP": ("0000012", 1),
    "CAD": ("0000013", 1), "HKD": ("0000015", 1), "SGD": ("0000024", 1), "THB": ("0000028", 1), "PHP": ("0000034", 1),
    "VND": ("0000035", 100), "INR": ("0000037", 1), "MXN": ("0000040", 1), "BRL": ("0000041", 1), "HUF": ("0000044", 1),
    "PLN": ("0000045", 1), "QAR": ("0000047", 1), "KWD": ("0000021", 1),
}
TTL = 3650 * 24 * 60 * 60     # 지난 날짜의 환율은 바뀌지 않으므로 다시 받지 않는다


def year_end(year, call=None):
    """{통화: 1단위의 원화}, {통화: 고시일}. 12월 15~31일 안에 값이 없는 통화는 넣지 않는다."""
    call = call or ecos.call_ecos
    rates, dates = {}, {}
    for cur, (item, unit) in ITEMS.items():
        try:
            data = call("StatisticSearch", ["1", "100", TABLE, "D", f"{year}1215", f"{year}1231", item], TTL)
        except ecos.EcosError as e:
            if "INFO-200" in str(e):     # 해당하는 데이터 없음. 다른 오류는 숨기지 않고 멈춘다
                continue
            raise
        rows = [r for r in data.get("row", []) if r.get("DATA_VALUE") and f"{year}1215" <= r["TIME"] <= f"{year}1231"]
        if rows:
            last = max(rows, key=lambda r: r["TIME"])
            rates[cur], dates[cur] = float(last["DATA_VALUE"]) / unit, last["TIME"]
    return rates, dates


if __name__ == "__main__":
    r, d = year_end(int(sys.argv[1]))
    for c in r:
        print(c, d[c], f"{r[c]:,.4f}원")
