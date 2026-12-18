"""ttm.py의 함수들을 KOSPI 전 종목에 돌려서 fundamentals.csv를 만든다.

실행:
    .venv/bin/python batch.py             # KOSPI 전체
    .venv/bin/python batch.py --limit 10  # 앞에서 10개 회사만 (테스트용)

만들어지는 파일:
    fundamentals.csv : 종목코드, 회사명, 시가총액, KRX PER, TTM PER, 3년 평균 ROE, 일회성 의심
    failed.csv       : 계산에 실패한 회사, 단계(시가총액/TTM PER/ROE), 이유
                       + 단계가 '주의(...)'인 줄: 값은 계산했지만 근사값(비지배 몫 포함)을 쓴 경우
    dart_cache/      : DART 응답 원본(JSON을 gzip 압축한 .json.gz). 다시 실행하면 여기서 읽어서 DART를 다시 부르지 않는다

회사 하나에서 한 단계가 실패해도 나머지 단계와 다음 회사는 계속 계산한다.
실패한 칸은 fundamentals.csv에서 빈칸이 되고, 이유는 failed.csv에 남는다.
"""

import argparse
import csv
import sys
import time

import ttm
from ttm import DartError, DartLimitError

FUNDAMENTALS_CSV = "fundamentals.csv"
FAILED_CSV = "failed.csv"
FUNDAMENTALS_HEADER = ["종목코드", "회사명", "시가총액(보통주+우선주)", "KRX PER", "TTM PER", "3년 평균 ROE(%)",
                       "일회성 의심"]

# 일회성 의심 기준 (여기 숫자만 바꾸면 기준이 바뀝니다)
PER_GAP_RATIO = 2   # TTM PER과 KRX PER 중 큰 쪽이 작은 쪽의 이 배수 이상이면 "크게 다름"
FAILED_HEADER = ["종목코드", "회사명", "단계", "이유"]


def kospi_companies(path):
    """kospi_날짜.csv에서 회사 목록 (보통주만). 우선주는 보통주의 시가총액에 합쳐지므로 따로 계산하지 않는다."""
    rows = ttm.read_kospi_rows(path)
    codes = {r["종목코드"] for r in rows}
    companies = []
    for r in rows:
        code, name = r["종목코드"], r["종목명"]
        common_code = code[:5] + "0"
        if code != common_code and "우" in name and common_code in codes:
            continue  # 우선주
        companies.append((code, name))
    return companies


def one_off_flags(krx_per_text, ttm_per, roe_avg, ttm_profit):
    """일회성 이익(또는 손실)이 의심되는 이유 목록. 표시만 하고 종목을 빼지는 않는다.

    ① TTM PER과 KRX PER이 PER_GAP_RATIO배 이상 차이: 최근 1년 실적이 직전 사업연도와 크게 다름
       (KRX PER = 직전 사업연도 확정실적 기준, TTM PER = 최근 4분기 기준)
    ② 3년 평균 ROE가 마이너스인데 TTM은 흑자: 계속 적자이던 회사가 갑자기 이익을 냄
    둘 다 '일회성'의 증거가 아니라 '실적이 크게 바뀌었으니 공시를 확인해 보라'는 표시다.
    """
    flags = []
    try:
        krx_per = float(krx_per_text) if krx_per_text not in ("", None) else None
    except ValueError:
        krx_per = None

    if krx_per and krx_per > 0 and ttm_per:
        ratio = ttm_per / krx_per
        if ratio >= PER_GAP_RATIO:
            flags.append(f"TTM PER이 KRX PER의 {ratio:.1f}배 (최근 이익 감소)")
        elif ratio <= 1 / PER_GAP_RATIO:
            flags.append(f"TTM PER이 KRX PER의 1/{1 / ratio:.1f} (최근 이익 증가)")

    if roe_avg is not None and roe_avg < 0 and ttm_profit is not None and ttm_profit > 0:
        flags.append(f"3년 평균 ROE {roe_avg:.2f}%인데 TTM 흑자")

    return "; ".join(flags)


def run_company(code, name, failures):
    """회사 하나 계산. 단계마다 따로 try해서, 실패한 단계만 빈칸으로 두고 이유를 failures에 쌓는다."""
    row = {h: "" for h in FUNDAMENTALS_HEADER}
    row["종목코드"], row["회사명"] = code, name

    def fail(step, error):
        failures.append({"종목코드": code, "회사명": name, "단계": step, "이유": str(error)})

    # 1) 시가총액·KRX PER (kospi_날짜.csv)
    cap = None
    try:
        cap = ttm.load_market_cap(code)
        row["시가총액(보통주+우선주)"] = cap["market_cap"]
        row["KRX PER"] = cap["krx_per"]
        if cap["missing"]:
            fail("시가총액", "우선주 시가총액이 비어 합계에서 뺌: " + ", ".join(cap["missing"]))
    except DartLimitError:
        raise
    except DartError as e:
        fail("시가총액", e)

    # 2) TTM PER (DART)
    ttm_profit = roe_avg = None
    try:
        t = ttm.ttm_net_income(code)
        ttm_profit = t["ttm"]
        row["회사명"] = t["corp_name"]  # DART 회사명 (KRX 약칭 대신 정식 이름)
        for note in ttm.approx_notes(t["this_q3"], t["last_annual"], t["last_q3"]):
            fail("주의(TTM)", note)
        if cap is None:
            pass  # 시가총액이 없으면 PER도 못 구한다 (이유는 위에서 이미 기록)
        elif t["ttm"] <= 0:
            fail("TTM PER", f"TTM 지배주주 순이익이 0 이하 ({t['ttm']:,}원)라 PER 계산 안 함")
        else:
            row["TTM PER"] = round(cap["market_cap"] / t["ttm"], 2)
    except DartLimitError:
        raise
    except DartError as e:
        fail("TTM PER", e)

    # 3) 3년 평균 ROE (DART)
    try:
        r = ttm.roe_history(code)
        roe_avg = r["average"]
        row["3년 평균 ROE(%)"] = round(roe_avg, 2)
        for note in ttm.approx_notes(*(y["profit"] for y in r["years"])):
            fail("주의(ROE)", note)
    except DartLimitError:
        raise
    except DartError as e:
        fail("ROE", e)

    # 4) 일회성 의심 표시 (계산된 값만으로 판단. 값이 없으면 그 기준은 건너뜀)
    row["일회성 의심"] = one_off_flags(row["KRX PER"], row["TTM PER"] or None, roe_avg, ttm_profit)

    return row


def save_csv(path, header, rows):
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=header)
        writer.writeheader()
        writer.writerows(rows)


def format_seconds(seconds):
    minutes, seconds = divmod(int(seconds), 60)
    return f"{minutes}분 {seconds:02d}초" if minutes else f"{seconds}초"


def main():
    parser = argparse.ArgumentParser(description="KOSPI 전 종목 TTM PER·ROE 계산")
    parser.add_argument("--limit", type=int, help="앞에서 이 개수만큼만 계산 (테스트용)")
    parser.add_argument("--codes", help="이 종목코드들만 계산 (쉼표로 구분, 테스트용)")
    args = parser.parse_args()

    # 출력이 화면이 아니라 파일로 갈 때도 한 줄 쓸 때마다 바로 내보낸다 (진행률을 바로 볼 수 있게)
    sys.stdout.reconfigure(line_buffering=True)

    try:
        ttm.get_api_key()  # 키가 없으면 회사마다 실패하기 전에 바로 멈춘다
        kospi_path = ttm.latest_kospi_csv()
    except DartLimitError as e:
        raise SystemExit(str(e))

    ttm.corp_code_map()  # corp_codes.csv를 미리 한 번 읽어 둔다 (7일 지났으면 여기서 새로 받음)

    companies = kospi_companies(kospi_path)
    if args.codes:
        wanted = set(args.codes.split(","))
        companies = [c for c in companies if c[0] in wanted]
    if args.limit:
        companies = companies[:args.limit]
    total = len(companies)
    print(f"{kospi_path} 기준 {total}개 회사 계산 시작 (DART 캐시: {ttm.CACHE_DIR}/)\n")

    results, failures = [], []
    start = time.time()
    stopped = None
    try:
        for i, (code, name) in enumerate(companies, start=1):
            before = len(failures)
            row = run_company(code, name, failures)
            results.append(row)
            new = failures[before:]
            n_fail = sum(1 for f in new if not f["단계"].startswith("주의"))
            n_warn = len(new) - n_fail

            elapsed = time.time() - start
            remaining = elapsed / i * (total - i)
            status = "OK" if not n_fail else f"실패 {n_fail}건"
            if n_warn:
                status += f" 주의 {n_warn}건"
            if row["일회성 의심"]:
                status += " ⚑"
            print(f"[{i}/{total} {i / total:4.0%}] {code} {row['회사명']:<12} "
                  f"TTM PER {str(row['TTM PER']):>7}  ROE {str(row['3년 평균 ROE(%)']):>6}  "
                  f"{status}  (경과 {format_seconds(elapsed)}, 남은 시간 약 {format_seconds(remaining)})")
    except DartLimitError as e:
        stopped = f"DART를 더 쓸 수 없어 멈췄습니다: {e}"
    except KeyboardInterrupt:
        stopped = "사용자가 중단했습니다 (Ctrl+C)"
    finally:
        # 중간에 멈춰도 지금까지 결과는 저장한다. 다시 실행하면 캐시 덕분에 이어서 빠르게 진행된다.
        save_csv(FUNDAMENTALS_CSV, FUNDAMENTALS_HEADER, results)
        save_csv(FAILED_CSV, FAILED_HEADER, failures)

    real_failures = [f for f in failures if not f["단계"].startswith("주의")]
    failed_companies = len({f["종목코드"] for f in real_failures})
    warned = len(failures) - len(real_failures)
    flagged = sum(1 for r in results if r["일회성 의심"])
    print(f"\n{len(results)}/{total}개 회사 처리, 걸린 시간 {format_seconds(time.time() - start)}")
    print(f"저장: {FUNDAMENTALS_CSV} ({len(results)}줄, 일회성 의심 ⚑ {flagged}개), "
          f"{FAILED_CSV} (실패 {len(real_failures)}건·{failed_companies}개 회사, 주의 {warned}건)")
    if stopped:
        print(stopped)


if __name__ == "__main__":
    main()
