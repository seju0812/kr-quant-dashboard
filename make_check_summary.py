"""47개 빨간불 검사의 공개용 요약(public_data/check_summary.csv)을 만든다. 앱의 "싼 주식, 진짜일까 함정일까" 탭이 읽는다.

  .venv/bin/python make_check_summary.py

- 입력: quality_check.csv (로컬에만 있음, git 제외). 새 자료를 받지 않는다 (DART·KRX 접속 없음).
- 출력: 개수만 (빨간불 개수별, 검사별 판정별 회사 수, 원래 판정과 사후 점검 후)과 자료 기준일.
  회사 이름·종목코드·계산값·시세(주가·시가총액·PBR·PER)는 넣지 않는다.
- 이미 파일이 있으면 덮어쓰지 않고, 새로 센 값과 같은지만 알려 준다.
"""
import os
import sys

import pandas as pd

import check_view as cv

SOURCE = "quality_check.csv"
OUT = os.path.join("public_data", "check_summary.csv")
FORBIDDEN = ("회사명", "종목코드", "주가", "시가총액", "PBR", "PER", "종가")


def main():
    q = pd.read_csv(SOURCE, dtype={"종목코드": str}, encoding="utf-8-sig")
    s = cv.summary(q)
    assert not any(any(w in c for w in FORBIDDEN) for c in s.columns)
    assert not s.astype(str).apply(lambda col: col.isin(q["회사명"]) | col.isin(q["종목코드"])).any().any()
    if os.path.exists(OUT):
        old = pd.read_csv(OUT, encoding="utf-8-sig")
        same = old.astype(str).equals(s.astype(str))
        print(f"{OUT}가 이미 있어 덮어쓰지 않음. 새로 센 값과 {'같음' if same else '다름'}")
        sys.exit(0 if same else 1)
    s.to_csv(OUT, index=False, encoding="utf-8-sig")
    print(f"저장: {OUT} ({len(s)}줄)")


if __name__ == "__main__":
    main()
