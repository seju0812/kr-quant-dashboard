"""fundamentals.csv(batch.py 결과)와 kospi_날짜.csv(PBR)를 합쳐 저PBR·고ROE 종목을 고른다.

순서:
  1) 종목코드로 두 파일을 합친다
  2) 금융업(은행·보험·증권·카드·금융지주 등)은 따로 빼서 financials.csv에 저장
  3) TTM PER이 빈칸인 회사(적자 또는 계산 실패)는 제외
  4) PBR·3년 평균 ROE 값이 없는 회사도 제외 (순위를 매길 수 없음)
  5) 남은 회사 중 PBR 하위 PBR_RATIO 안에서, 3년 평균 ROE 상위 ROE_RATIO를 고른다
  6) ROE 높은 순으로 screened.csv에 저장

실행:
    .venv/bin/python screen.py
"""

import csv
import math

import ttm
from ttm import DartError

# ---------------------------------------------------------------
# 조건 값 (여기 숫자만 바꾸면 기준이 바뀝니다)
# ---------------------------------------------------------------
PBR_RATIO = 0.3   # PBR 낮은 쪽에서 이 비율만큼 남긴다 (0.3 = 하위 30%)
ROE_RATIO = 0.3   # 그 안에서 3년 평균 ROE 높은 쪽 이 비율만큼 고른다 (0.3 = 상위 30%)
TOP_N = 20        # 화면에 보여줄 개수

FUNDAMENTALS_CSV = "fundamentals.csv"
SCREENED_CSV = "screened.csv"
FINANCIALS_CSV = "financials.csv"

OUTPUT_HEADER = ["순위", "종목코드", "회사명", "업종코드", "PBR", "TTM PER", "KRX PER",
                 "3년 평균 ROE(%)", "시가총액(보통주+우선주)", "일회성 의심"]

# 한국표준산업분류(KSIC) 64 금융업, 65 보험 및 연금업, 66 금융 및 보험 관련 서비스업
FINANCIAL_PREFIXES = ("64", "65", "66")


def to_float(text):
    try:
        return float(text)
    except (TypeError, ValueError):
        return None


def has_current_assets(corp_code):
    """최근 사업보고서 재무상태표에 '유동자산'이 있는지. 보고서를 못 구하면 None.

    일반 회사는 자산을 유동/비유동으로 나누지만, 은행·증권 같은 금융회사는 나누지 않는다.
    """
    try:
        year = ttm.latest_year_with(corp_code, "11011")
        rows, _ = ttm.load_report(corp_code, year, "11011")
    except DartError:
        return None
    return any(r["sj_div"] == "BS" and r["account_id"] == "ifrs-full_CurrentAssets" for r in rows)


def classify_financial(corp_code, induty_code):
    """(금융업인지 True/False, 판단 이유).

    DART 업종 코드가 64·65·66으로 시작하면 금융업.
    단, '649'로 시작하는 코드(지주회사 등)는 KB금융 같은 금융지주와 LG·SK 같은 일반 지주회사가
    같은 코드를 써서, 재무상태표에 유동자산 구분이 있으면 일반 지주회사로 본다.
    """
    if not induty_code.startswith(FINANCIAL_PREFIXES):
        return False, ""
    if induty_code.startswith("649"):
        current = has_current_assets(corp_code)
        if current is True:
            return False, "지주회사 코드지만 유동자산 구분이 있어 일반 지주회사로 봄"
        if current is None:
            return False, "지주회사 코드, 재무제표가 없어 판단 불가 → 비금융으로 둠"
        return True, "지주회사 코드 + 유동자산 구분 없음 → 금융지주"
    return True, "업종 코드 64~66"


def cutoff_index(count, ratio):
    """count개 중 ratio 비율이면 몇 개인지 (최소 1개, 올림)."""
    return max(1, math.ceil(count * ratio))


def take_lowest(rows, key, ratio):
    """key 값이 낮은 쪽 ratio 비율. 경계값과 같은 값은 모두 포함한다."""
    ordered = sorted(rows, key=lambda r: r[key])
    limit = ordered[cutoff_index(len(ordered), ratio) - 1][key]
    return [r for r in ordered if r[key] <= limit], limit


def take_highest(rows, key, ratio):
    """key 값이 높은 쪽 ratio 비율. 경계값과 같은 값은 모두 포함한다."""
    ordered = sorted(rows, key=lambda r: r[key], reverse=True)
    limit = ordered[cutoff_index(len(ordered), ratio) - 1][key]
    return [r for r in ordered if r[key] >= limit], limit


def save_csv(path, header, rows):
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=header, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def main():
    kospi_path = ttm.latest_kospi_csv()
    pbr_by_code = {r["종목코드"]: r["PBR"] for r in ttm.read_kospi_rows(kospi_path)}

    with open(FUNDAMENTALS_CSV, newline="", encoding="utf-8-sig") as f:
        companies = list(csv.DictReader(f))
    print(f"{FUNDAMENTALS_CSV} {len(companies)}개 + {kospi_path}(PBR) 합치기")

    # 1) 합치기 + 숫자로 바꾸기 + 업종 붙이기
    for c in companies:
        c["PBR"] = to_float(pbr_by_code.get(c["종목코드"]))
        c["TTM PER"] = to_float(c["TTM PER"])
        c["3년 평균 ROE(%)"] = to_float(c["3년 평균 ROE(%)"])
        corp_code, _ = ttm.find_corp_code(c["종목코드"])
        c["업종코드"] = ttm.company_info(corp_code).get("induty_code", "")
        c["금융"], c["금융 판단"] = classify_financial(corp_code, c["업종코드"])

    # 2) 금융업 따로 빼기
    financials = [c for c in companies if c["금융"]]
    others = [c for c in companies if not c["금융"]]
    save_csv(FINANCIALS_CSV, OUTPUT_HEADER[1:] + ["금융 판단"],
             sorted(financials, key=lambda c: c["종목코드"]))
    print(f"  금융업 제외: {len(financials)}개 → {FINANCIALS_CSV}에 따로 저장")

    # 3) 적자(TTM PER 빈칸) 제외
    profitable = [c for c in others if c["TTM PER"] is not None]
    print(f"  TTM PER 빈칸(적자·계산 실패) 제외: {len(others) - len(profitable)}개")

    # 4) PBR·ROE 값이 없으면 순위를 못 매기므로 제외
    usable = [c for c in profitable
              if c["PBR"] is not None and c["PBR"] > 0 and c["3년 평균 ROE(%)"] is not None]
    print(f"  PBR 또는 3년 평균 ROE 없음 제외: {len(profitable) - len(usable)}개")
    print(f"  → 대상 {len(usable)}개")

    # 5) PBR 하위 → 그 안에서 ROE 상위
    low_pbr, pbr_limit = take_lowest(usable, "PBR", PBR_RATIO)
    print(f"  PBR 하위 {PBR_RATIO:.0%}: {len(low_pbr)}개 (PBR {pbr_limit} 이하)")
    picked, roe_limit = take_highest(low_pbr, "3년 평균 ROE(%)", ROE_RATIO)
    print(f"  그 안에서 3년 평균 ROE 상위 {ROE_RATIO:.0%}: {len(picked)}개 (ROE {roe_limit}% 이상)")

    # 6) 저장 (take_highest가 이미 ROE 높은 순으로 정렬해 돌려줌)
    for rank, c in enumerate(picked, start=1):
        c["순위"] = rank
    save_csv(SCREENED_CSV, OUTPUT_HEADER, picked)
    flagged = sum(1 for c in picked if c["일회성 의심"])
    print(f"\n저장: {SCREENED_CSV} ({len(picked)}개, 일회성 의심 {flagged}개)")


if __name__ == "__main__":
    main()
