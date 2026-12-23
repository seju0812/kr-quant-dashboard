"""screened.csv 47개 회사에 빨간불 3개 검사 (CHECK_PLAN.md 기준 그대로).

  빨간불 1 (현금): 최근 4분기 영업현금흐름 < 최근 4분기 당기순이익 × 0.5
  빨간불 2 (최근 이익): 2026년 3분기 영업이익이 전년 같은 분기보다 30% 이상 감소 또는 적자 전환
  빨간불 3 (빚): 2026-09-30 유동 차입금 > 현금및현금성자산 + 단기금융상품

판정: 빨간불 / 통과 / 비교 불가 / 확인 못 함. 자료가 없으면 추측하지 않고 "확인 못 함".
DART 응답은 ttm.py와 같은 dart_cache/에 저장해 다시 쓴다.
수익률 계산·매수 판단은 하지 않는다.

실행:
    .venv/bin/python quality_check.py                  # 47개 전체 → quality_check.csv
    .venv/bin/python quality_check.py --codes 019180   # 지정한 종목만, 계산에 쓴 줄까지 자세히 출력
"""

import argparse
import csv
import sys

import ttm
from ttm import DartError, DartLimitError

SCREENED_CSV = "screened.csv"
OUTPUT_CSV = "quality_check.csv"

THIS_YEAR = 2026   # 검사 기준: 2026년 3분기보고서
Q3 = "11014"
ANNUAL = "11011"

RED, PASS, NA, UNKNOWN = "빨간불", "통과", "비교 불가", "확인 못 함"
CASH_RATIO = 0.5
DROP_LIMIT = -0.30

# 재무상태표 구간을 끊는 합계 줄
SECTION_ENDS = {
    "ifrs-full_Assets", "ifrs-full_CurrentAssets", "ifrs-full_NoncurrentAssets",
    "ifrs-full_Liabilities", "ifrs-full_CurrentLiabilities", "ifrs-full_NoncurrentLiabilities",
    "ifrs-full_Equity", "ifrs-full_EquityAndLiabilities",
}
DEBT_WORDS = ("차입금", "사채", "유동성장기부채")
DEBT_EXCLUDE = ("리스", "이자", "파생")
SHORT_DEPOSIT_ID = "dart_ShortTermDepositsNotClassifiedAsCashEquivalents"
# 참고용(판정에 쓰지 않음): 같은 개념의 IFRS 표준 코드. CHECK_PLAN.md에 적지 않아 판정에는 넣지 않는다.
SHORT_DEPOSIT_IFRS_ID = "ifrs-full_ShorttermDepositsNotClassifiedAsCashEquivalents"


class Unknown(Exception):
    """필요한 자료가 없음 → 확인 못 함."""


def squash(text):
    """계정 이름 비교용: 공백 제거."""
    return "".join((text or "").split())


def amount(row, field):
    value = ttm.amount_of(row, field)
    if value is None:
        raise Unknown(f"'{row['account_nm']}' {field} 값 없음")
    return value


def report(corp_code, year, reprt_code):
    try:
        rows, fs_div = ttm.load_report(corp_code, year, reprt_code)
    except DartLimitError:
        raise
    except DartError:
        raise Unknown(f"{year}년 {ttm.REPORT_NAMES[reprt_code]} 없음") from None
    return rows, fs_div


def find(rows, sj_divs, account_id, names=(), startswith=()):
    """표준코드로 먼저, 없으면 이름(공백 제거)으로 찾은 첫 줄."""
    row = ttm.find_row(rows, sj_divs, lambda r: r["account_id"] == account_id)
    if row is None and names:
        wanted = {squash(n) for n in names}
        row = ttm.find_row(rows, sj_divs, lambda r: squash(r["account_nm"]) in wanted)
    if row is None and startswith:
        heads = tuple(squash(n) for n in startswith)
        row = ttm.find_row(rows, sj_divs, lambda r: squash(r["account_nm"]).startswith(heads))
    return row


def describe(row, field, value, year, reprt_code, fs_div):
    return (f"{year} {ttm.REPORT_NAMES[reprt_code]} {ttm.FS_NAMES[fs_div]} {row['sj_div']} "
            f"'{row['account_nm']}' [{row['account_id']}] {field}={value:,}")


# ---------------------------------------------------------------
# 빨간불 1 (현금)
# ---------------------------------------------------------------
def net_income(rows, field):
    row = find(rows, ttm.INCOME_STATEMENTS, "ifrs-full_ProfitLoss", names=("당기순이익", "당기순이익(손실)"))
    if row is None:
        raise Unknown("당기순이익 줄 없음")
    return row, amount(row, field)


def operating_cf(rows):
    row = find(rows, ("CF",), "ifrs-full_CashFlowsFromUsedInOperatingActivities",
               startswith=("영업활동현금흐름", "영업활동으로 인한 현금흐름"))
    if row is None:
        raise Unknown("영업활동현금흐름 줄 없음")
    field = "thstrm_add_amount" if ttm.amount_of(row, "thstrm_add_amount") is not None else "thstrm_amount"
    return row, field, amount(row, field)


def check_cash(corp_code):
    parts = [(THIS_YEAR, Q3, +1), (THIS_YEAR - 1, ANNUAL, +1), (THIS_YEAR - 1, Q3, -1)]
    ni_total = cf_total = 0
    used = []
    for year, code, sign in parts:
        rows, fs = report(corp_code, year, code)
        ni_field = "thstrm_add_amount" if code == Q3 else "thstrm_amount"
        ni_row, ni = net_income(rows, ni_field)
        cf_row, cf_field, cf = operating_cf(rows)
        ni_total += sign * ni
        cf_total += sign * cf
        used.append(("+" if sign > 0 else "−") + " " + describe(ni_row, ni_field, ni, year, code, fs))
        used.append(("+" if sign > 0 else "−") + " " + describe(cf_row, cf_field, cf, year, code, fs))
    if ni_total <= 0:
        verdict = NA
    elif cf_total < ni_total * CASH_RATIO:
        verdict = RED
    else:
        verdict = PASS
    return {"판정": verdict, "순이익": ni_total, "영업현금흐름": cf_total,
            "비율": cf_total / ni_total if ni_total > 0 else None, "근거": used}


# ---------------------------------------------------------------
# 빨간불 2 (최근 이익)
# ---------------------------------------------------------------
OP_NAMES = ("영업이익", "영업이익(손실)", "영업손실")


def operating_income_row(rows):
    row = find(rows, ttm.INCOME_STATEMENTS, "dart_OperatingIncomeLoss", names=OP_NAMES)
    if row is None:
        raise Unknown("영업이익 줄 없음")
    return row


def check_recent(corp_code):
    rows, fs = report(corp_code, THIS_YEAR, Q3)
    row = operating_income_row(rows)
    now = amount(row, "thstrm_amount")
    used = [describe(row, "thstrm_amount", now, THIS_YEAR, Q3, fs)]
    prev = ttm.amount_of(row, "frmtrm_q_amount")
    if prev is not None:
        used.append(describe(row, "frmtrm_q_amount", prev, THIS_YEAR, Q3, fs))
    else:
        rows_p, fs_p = report(corp_code, THIS_YEAR - 1, Q3)
        row_p = operating_income_row(rows_p)
        prev = amount(row_p, "thstrm_amount")
        used.append(describe(row_p, "thstrm_amount", prev, THIS_YEAR - 1, Q3, fs_p))
    change = None
    if prev <= 0:
        verdict = NA
    else:
        change = (now - prev) / prev
        verdict = RED if (now < 0 or change <= DROP_LIMIT) else PASS
    return {"판정": verdict, "이번 분기": now, "작년 같은 분기": prev, "증감률": change, "근거": used}


# ---------------------------------------------------------------
# 빨간불 3 (빚)
# ---------------------------------------------------------------
def section(bs_rows, start_id, start_name):
    """start 합계 줄 다음부터 다음 합계 줄 전까지. 시작 줄을 못 찾으면 None."""
    start = None
    for i, r in enumerate(bs_rows):
        if r["account_id"] == start_id:
            start = i
            break
    if start is None:
        for i, r in enumerate(bs_rows):
            if squash(r["account_nm"]) == squash(start_name):
                start = i
                break
    if start is None:
        return None
    out = []
    for r in bs_rows[start + 1:]:
        if r["account_id"] in SECTION_ENDS:
            break
        out.append(r)
    return out


def is_debt(row):
    name = squash(row["account_nm"])
    return any(w in name for w in DEBT_WORDS) and not any(w in name for w in DEBT_EXCLUDE)


def debt_rows(current_liabilities):
    picked, seen = [], set()
    for r in current_liabilities:
        if not is_debt(r):
            continue
        key = (r["account_id"], r["account_nm"], r.get("thstrm_amount"))
        if key in seen:
            continue  # 같은 줄이 두 번
        seen.add(key)
        picked.append((r, amount(r, "thstrm_amount")))
    # 한 줄의 금액이 뒤따르는 해당 줄들의 합과 같으면 합계 줄로 보고 뺀다
    kept = []
    for i, (r, v) in enumerate(picked):
        after = [a for _, a in picked[i + 1:]]
        if after and v != 0 and v == sum(after):
            continue
        kept.append((r, v))
    return kept


def check_debt(corp_code):
    rows, fs = report(corp_code, THIS_YEAR, Q3)
    bs = [r for r in rows if r["sj_div"] == "BS"]
    if not bs:
        raise Unknown("2026년 3분기 재무상태표 없음")
    liabilities = section(bs, "ifrs-full_CurrentLiabilities", "유동부채")
    assets = section(bs, "ifrs-full_CurrentAssets", "유동자산")
    if liabilities is None:
        raise Unknown("유동부채 구간 없음")
    if assets is None:
        raise Unknown("유동자산 구간 없음")

    debts = debt_rows(liabilities)
    debt = sum(v for _, v in debts)

    cash_row = (next((r for r in assets if r["account_id"] == "ifrs-full_CashAndCashEquivalents"), None)
                or next((r for r in assets if squash(r["account_nm"]) == "현금및현금성자산"), None))
    if cash_row is None:
        raise Unknown("현금및현금성자산 줄 없음")
    cash = amount(cash_row, "thstrm_amount")
    deposits = [r for r in assets
                if r["account_id"] == SHORT_DEPOSIT_ID or "단기금융상품" in squash(r["account_nm"])]
    deposit = sum(amount(r, "thstrm_amount") for r in deposits)

    verdict = RED if debt > cash + deposit else PASS

    # 참고(판정에 안 씀): 계획에 없는 IFRS 코드의 단기예금을 더하면 판정이 바뀌는가
    extra = [r for r in assets if r["account_id"] == SHORT_DEPOSIT_IFRS_ID and r not in deposits]
    extra_amount = sum(ttm.amount_of(r, "thstrm_amount") or 0 for r in extra)
    note = ""
    if extra:
        alt = RED if debt > cash + deposit + extra_amount else PASS
        note = (f"계획 밖 '{extra[0]['account_nm']}'[{SHORT_DEPOSIT_IFRS_ID}] {extra_amount:,}원 있음"
                + (f" → 더하면 {alt}" if alt != verdict else " (더해도 판정 같음)"))

    used = [describe(r, "thstrm_amount", v, THIS_YEAR, Q3, fs) for r, v in debts]
    used.append(describe(cash_row, "thstrm_amount", cash, THIS_YEAR, Q3, fs))
    used += [describe(r, "thstrm_amount", ttm.amount_of(r, "thstrm_amount"), THIS_YEAR, Q3, fs) for r in deposits]
    # 판정에 안 쓰는 참고값: 유동부채 구간의 리스부채, 키워드에 걸린 차입금 줄이 있었는지
    lease = sum(ttm.amount_of(r, "thstrm_amount") or 0 for r in liabilities
                if "리스" in squash(r["account_nm"]))
    return {"판정": verdict, "차입금": debt, "현금": cash, "단기금융상품": deposit,
            "참고": note, "근거": used, "리스": lease,
            "차입금 줄": "있음" if debts else "키워드 줄 없음(0원으로 계산)"}


# ---------------------------------------------------------------
def run(check, corp_code):
    try:
        return check(corp_code)
    except Unknown as e:
        return {"판정": UNKNOWN, "이유": str(e), "근거": []}


def eok(value):
    return "" if value is None else f"{value / 1e8:,.1f}"


def pct(value):
    return "" if value is None else f"{value * 100:.1f}"


OUTPUT_HEADER = [
    "순위", "종목코드", "회사명", "빨간불 수", "판정 못 한 검사 수",
    "현금 판정", "최근4분기 순이익(억)", "최근4분기 영업현금흐름(억)", "영업CF/순이익(%)",
    "최근이익 판정", "2026Q3 영업이익(억)", "2025Q3 영업이익(억)", "영업이익 증감률(%)",
    "빚 판정", "유동 차입금(억)", "현금및현금성자산(억)", "단기금융상품(억)", "빚 참고",
    "확인 못 함 이유",
    # 아래는 결과를 본 뒤 한 점검. 위 판정은 바꾸지 않는다.
    "차입금 줄", "유동 리스부채(억, 판정에 안 씀)", "사후 점검 빚 판정", "사후 점검",
]

# ---------------------------------------------------------------
# 사후 점검 (2026-12-23): 빚 검사 '통과' 17개에 빠진 차입금이 없는지 DART 원문 주석을 읽고 적은 것.
# CHECK_PLAN.md 기준과 위 판정은 바꾸지 않는다. 원문: dart_cache/documents/<접수번호>/
# 분류: 못 찾음 = 차입금이 있는데 키워드에 안 걸림 / 진짜 0원 = 원문상 유동 차입금 없음 /
#       놓친 것 없음 = 키워드 밖 금융부채 줄을 확인했지만 차입금 아님 / 의심 줄 없음 = 유동부채 줄 이름상 숨을 곳 없음
# ---------------------------------------------------------------
POST_CHECK = {
    "306200": ("빨간불로 바뀜", "못 찾음: '유동 차입부채' 2,975.8억(이름이 '차입금'이 아님). 원문 주석 17 = 단기 금융기관 차입금 1,860.0 + 유동성장기 0.4 + 유동성사채 1,099.4 + 유동 리스부채 16.1. 리스 빼고 2,959.7억 > 현금 2,029.4억 (원문 20261113001602)"),
    "071320": ("빨간불로 바뀜", "못 찾음: '유동금융부채' 12,137.4억. 원문 주석 9-1·9-2 = 단기차입금 3,926.6 + 유동성장기차입금 12.4 + 유동성사채 8,198.3 = 12,137.3억 > 현금 108.4억. 유동리스부채 83.5억은 별도 줄 (원문 20261112000015)"),
    "108320": ("통과 유지", "진짜 0원: '기타 유동 금융부채' 1.8억은 주석 9에서 파생상품 금융부채. 차입금·사채 잔액 없음 (원문 20261116001373)"),
    "058860": ("통과 유지", "진짜 0원: 원문에 차입금 주석·잔액 없음, 은행 대출약정 한도(하나 70억, 기업 70억)만 있음. '기타 유동 금융부채' 575.5억은 미지급금 등 기타금융부채와 종업원급여 관련 부채(주석 4) (원문 20261116002119)"),
    "006890": ("통과 유지", "진짜 0원: 차입금은 신한은행 시설자금 400억(만기 2028-03-25, 비유동)뿐(주석 16). 주석 31의 단기차입금 20억은 여신한도 (원문 20261116001754)"),
    "210540": ("통과 유지", "놓친 것 없음: '기타 유동 금융부채' 99.7억은 주석 5에서 차입금(40.1억, 반영됨)과 따로 분류된 항목. 전부 더해도 139.8 < 651.4 (원문 20261112000504)"),
    "102260": ("통과 유지", "놓친 것 없음: '기타금융부채' 2.4억은 주석 17 미지급배당금 등. 리스 68.3억까지 더해도 1,447.7 < 1,463.0 (원문 20261116001719)"),
    "010100": ("통과 유지", "놓친 것 없음: '기타 유동 금융부채' 0원. 리스 8.8억 더해도 1,314.2 < 1,369.1 (원문 20261116000484)"),
    "123700": ("통과 유지", "놓친 것 없음(참고): '유동성상환전환우선주부채' 8.8억은 차입금은 아니지만 투자자가 상환을 청구할 수 있는 금융부채(주석 17). 더해도 35.1 < 817.8 (원문 20261116000608)"),
    "021820": ("확인 못 함(기준 시점)", "6월 결산: DART '2026년 3분기보고서'가 2026-03-31 기준(제37기 3분기, 접수 20260515001647). 2026-09-30 실적은 '분기보고서 (2026.09)'(20261116001856, 다음 회계연도 1분기). 계획상 세 검사 모두 확인 못 함이어야 함. 원래 판정은 이 잘못된 시점으로 계산됨"),
    "016710": ("통과 유지", "의심 줄 없음: 차입금·사채 줄 모두 반영. 리스 12.8억 더해도 1,712.2 < 1,891.9"),
    "003650": ("통과 유지", "의심 줄 없음 (리스 2.2억 별도)"),
    "016800": ("통과 유지", "의심 줄 없음"),
    "264900": ("통과 유지", "의심 줄 없음 (리스 19.2억 별도)"),
    "000320": ("통과 유지", "의심 줄 없음 (리스 30.6억 별도)"),
    "000590": ("통과 유지", "의심 줄 없음 (리스 2.8억 별도)"),
    "001380": ("통과 유지", "의심 줄 없음 (리스 13.7억 별도)"),
}


def check_company(row):
    corp_code, _ = ttm.find_corp_code(row["종목코드"])
    cash = run(check_cash, corp_code)
    recent = run(check_recent, corp_code)
    debt = run(check_debt, corp_code)
    verdicts = [cash["판정"], recent["판정"], debt["판정"]]
    reasons = [f"{name}: {r['이유']}" for name, r in (("현금", cash), ("최근이익", recent), ("빚", debt))
               if r["판정"] == UNKNOWN]
    out = {
        "순위": row["순위"], "종목코드": row["종목코드"], "회사명": row["회사명"],
        "빨간불 수": verdicts.count(RED),
        "판정 못 한 검사 수": sum(v in (NA, UNKNOWN) for v in verdicts),
        "현금 판정": cash["판정"],
        "최근4분기 순이익(억)": eok(cash.get("순이익")),
        "최근4분기 영업현금흐름(억)": eok(cash.get("영업현금흐름")),
        "영업CF/순이익(%)": pct(cash.get("비율")),
        "최근이익 판정": recent["판정"],
        "2026Q3 영업이익(억)": eok(recent.get("이번 분기")),
        "2025Q3 영업이익(억)": eok(recent.get("작년 같은 분기")),
        "영업이익 증감률(%)": pct(recent.get("증감률")),
        "빚 판정": debt["판정"],
        "유동 차입금(억)": eok(debt.get("차입금")),
        "현금및현금성자산(억)": eok(debt.get("현금")),
        "단기금융상품(억)": eok(debt.get("단기금융상품")),
        "빚 참고": debt.get("참고", ""),
        "확인 못 함 이유": "; ".join(reasons),
        "차입금 줄": debt.get("차입금 줄", ""),
        "유동 리스부채(억, 판정에 안 씀)": eok(debt.get("리스")),
        "사후 점검 빚 판정": POST_CHECK.get(row["종목코드"], ("", ""))[0],
        "사후 점검": POST_CHECK.get(row["종목코드"], ("", ""))[1],
    }
    details = {"현금": cash["근거"], "최근이익": recent["근거"], "빚": debt["근거"]}
    return out, details


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--codes", help="쉼표로 구분한 종목코드 (자세히 출력, 파일 저장 안 함)")
    args = parser.parse_args()

    with open(SCREENED_CSV, newline="", encoding="utf-8-sig") as f:
        companies = list(csv.DictReader(f))
    if args.codes:
        wanted = set(args.codes.split(","))
        companies = [c for c in companies if c["종목코드"] in wanted]

    results = []
    for c in companies:
        try:
            out, details = check_company(c)
        except DartLimitError as e:
            print(f"DART 사용 불가로 멈춤: {e}", file=sys.stderr)
            break
        results.append(out)
        if args.codes:
            print(f"\n=== {out['순위']}. {out['회사명']} ({out['종목코드']}) ===")
            for k in OUTPUT_HEADER[3:]:
                print(f"  {k}: {out[k]}")
            for name, lines in details.items():
                print(f"  [{name} 근거]")
                for line in lines:
                    print(f"    {line}")
        else:
            print(f"{out['순위']:>2} {out['회사명']}: 현금 {out['현금 판정']}, "
                  f"최근이익 {out['최근이익 판정']}, 빚 {out['빚 판정']}")

    if not args.codes:
        with open(OUTPUT_CSV, "w", newline="", encoding="utf-8-sig") as f:
            writer = csv.DictWriter(f, fieldnames=OUTPUT_HEADER)
            writer.writeheader()
            writer.writerows(results)
        print(f"\n저장: {OUTPUT_CSV} ({len(results)}개)")


if __name__ == "__main__":
    main()
