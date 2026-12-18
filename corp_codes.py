"""OpenDART 회사 명부(corpCode.xml)에서 상장사만 골라 corp_codes.csv로 저장한다.
corp_codes.csv가 이미 있고 만든 지 7일이 안 됐으면 다시 받지 않고 그 파일을 읽는다."""

import csv
import io
import os
import sys
import time
import zipfile
import xml.etree.ElementTree as ET

import requests
from dotenv import load_dotenv

CSV_PATH = "corp_codes.csv"
MAX_AGE_DAYS = 7
URL = "https://opendart.fss.or.kr/api/corpCode.xml"


def is_fresh(path, max_age_days):
    """파일이 있고, 마지막으로 만든(수정한) 지 max_age_days일이 안 됐으면 True."""
    if not os.path.exists(path):
        return False
    age_seconds = time.time() - os.path.getmtime(path)
    return age_seconds < max_age_days * 24 * 60 * 60


def download_corp_codes(api_key):
    """corpCode.xml API를 호출해 zip 안의 XML을 읽고, 상장사 목록을 돌려준다."""
    response = requests.get(URL, params={"crtfc_key": api_key}, timeout=30)
    response.raise_for_status()

    # 정상이면 zip 파일이 오고, 키가 틀리는 등 오류면 zip 대신 오류 메시지가 온다.
    # zip 파일은 항상 "PK" 두 글자로 시작한다.
    if not response.content.startswith(b"PK"):
        sys.exit(f"DART 오류 응답: {response.text[:300]}")

    with zipfile.ZipFile(io.BytesIO(response.content)) as zf:
        xml_bytes = zf.read("CORPCODE.xml")

    root = ET.fromstring(xml_bytes)

    companies = []
    for item in root.iter("list"):
        stock_code = item.findtext("stock_code", "").strip()
        if not stock_code:
            continue
        companies.append({
            "corp_code": item.findtext("corp_code", "").strip(),
            "corp_name": item.findtext("corp_name", "").strip(),
            "stock_code": stock_code,
        })
    return companies


def save_csv(companies, path):
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=["corp_code", "corp_name", "stock_code"])
        writer.writeheader()
        writer.writerows(companies)


def read_csv(path):
    with open(path, newline="", encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


def load_corp_codes():
    """다른 스크립트에서도 불러 쓸 수 있는 함수: 상장사 목록(딕셔너리 리스트)을 돌려준다."""
    if is_fresh(CSV_PATH, MAX_AGE_DAYS):
        print(f"{CSV_PATH}이(가) {MAX_AGE_DAYS}일 이내에 만들어져서 그대로 읽습니다.")
        return read_csv(CSV_PATH)

    load_dotenv()
    api_key = os.getenv("DART_API_KEY")
    if not api_key:
        sys.exit("DART_API_KEY가 없습니다. .env 파일을 확인해주세요.")

    print("OpenDART에서 회사 명부를 내려받는 중...")
    companies = download_corp_codes(api_key)
    save_csv(companies, CSV_PATH)
    print(f"{CSV_PATH}에 저장했습니다.")
    return companies


if __name__ == "__main__":
    companies = load_corp_codes()
    print(f"상장사 {len(companies):,}개")
    for c in companies[:5]:
        print(c)
    samsung = [c for c in companies if c["stock_code"] == "005930"]
    print("삼성전자:", samsung)
