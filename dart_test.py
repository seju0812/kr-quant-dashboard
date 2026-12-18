"""2강 과제: OpenDART 단일회사 주요계정(fnlttSinglAcnt) API로
삼성전자 2024년 사업보고서 재무제표를 가져와 핵심 4개 계정을 출력한다."""

import os
import sys

import requests
from dotenv import load_dotenv

load_dotenv()
API_KEY = os.getenv("DART_API_KEY")
if not API_KEY:
    sys.exit("DART_API_KEY가 없습니다. 프로젝트 폴더의 .env 파일에 DART_API_KEY=발급받은키 를 넣어주세요.")

URL = "https://opendart.fss.or.kr/api/fnlttSinglAcnt.json"
params = {
    "crtfc_key": API_KEY,
    "corp_code": "00126380",
    "bsns_year": "2024",
    "reprt_code": "11011",
}

response = requests.get(URL, params=params, timeout=10)
response.raise_for_status()
data = response.json()

if data["status"] != "000":
    sys.exit(f"DART 오류 {data['status']}: {data['message']}")

# DART 응답의 account_nm과 글자가 정확히 같아야 한다 (당기순이익은 "(손실)"이 붙어 있음)
TARGETS = ["매출액", "영업이익", "당기순이익(손실)", "자본총계"]

print(f"삼성전자 2024년 사업보고서 (단위: 억원)")
print(f"{'계정':<8}{'연결(CFS)':>14}{'별도(OFS)':>14}")
for name in TARGETS:
    values = {}
    for row in data["list"]:
        if row["account_nm"] == name:
            amount = int(row["thstrm_amount"].replace(",", ""))
            values[row["fs_div"]] = amount // 100_000_000
    cfs = f"{values['CFS']:,}" if "CFS" in values else "-"
    ofs = f"{values['OFS']:,}" if "OFS" in values else "-"
    print(f"{name:<8}{cfs:>14}{ofs:>14}")
