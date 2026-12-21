"""백테스트 선별 종목 해부: 누가 벌었고 누가 잃었나 (backtest_picks_all.csv, 동일 비중 결과만 사용).

  .venv/bin/python autopsy.py

새로 데이터를 받지 않는다. 읽는 파일:
  - backtest_picks_all.csv  : backtest.py --years 로 만든 연도별 선별 종목과 1년 수익률(비용 후)
  - backtest_yearly.csv     : 연도별 전략 평균 (상장폐지를 마지막 거래가로 쳤을 때와 비교용)

만드는 파일:
  - autopsy_top_bottom.csv : 10년 전체 선별 종목 중 수익률 상위 10개·하위 10개
  - autopsy_sector.csv     : 업종(KSIC 중분류, 지주회사 64992는 따로)별 선별 횟수·평균 수익률
  - autopsy_repeat.csv     : 2년 이상 연속 선별된 회사와 그 회사의 평균 수익률 (가치함정 후보 표시)
  - autopsy_delisted.csv   : 보유 중 상장폐지(−100%로 계산)된 종목

업종: 업종코드는 DART 회사 개황의 한국표준산업분류(KSIC) 코드다. 회사마다 3~5자리로 깊이가 달라서
      앞 2자리 중분류로 묶는다. 단 64992(비금융 지주회사)는 선별이 많고 성격이 달라 따로 둔다.
"""
import csv
import statistics
import sys

PICKS_CSV = "backtest_picks_all.csv"
YEARLY_CSV = "backtest_yearly.csv"
TOP_N = 10
HOLDING_CODE = "64992"
TRAP_MIN_STREAK = 2   # 이 해 수 이상 연속 선별되고
TRAP_MAX_MEAN = 0.0   # 선별된 해 평균 수익률이 이 값(%) 이하면 '가치함정 후보'

# 한국표준산업분류(10차) 중분류 이름
KSIC_DIVISIONS = {
    "01": "농업", "02": "임업", "03": "어업", "05": "석탄·원유·천연가스 광업", "06": "금속 광업",
    "07": "비금속광물 광업", "08": "광업 지원 서비스업", "10": "식료품", "11": "음료", "12": "담배",
    "13": "섬유제품(의복 제외)", "14": "의복·액세서리·모피", "15": "가죽·가방·신발", "16": "목재·나무제품",
    "17": "펄프·종이", "18": "인쇄·기록매체 복제", "19": "코크스·석유정제품", "20": "화학물질·화학제품",
    "21": "의약품", "22": "고무·플라스틱제품", "23": "비금속 광물제품", "24": "1차 금속",
    "25": "금속가공제품", "26": "전자부품·컴퓨터·통신장비", "27": "의료·정밀·광학기기",
    "28": "전기장비", "29": "기타 기계·장비", "30": "자동차·트레일러", "31": "기타 운송장비",
    "32": "가구", "33": "기타 제품", "35": "전기·가스·증기 공급업", "36": "수도업",
    "37": "하수·폐수 처리업", "38": "폐기물 처리·원료 재생업", "39": "환경 정화·복원업",
    "41": "종합 건설업", "42": "전문직별 공사업", "45": "자동차·부품 판매업", "46": "도매·상품 중개업",
    "47": "소매업", "49": "육상 운송업", "50": "수상 운송업", "51": "항공 운송업",
    "52": "창고·운송관련 서비스업", "55": "숙박업", "56": "음식점·주점업", "58": "출판업",
    "59": "영상·오디오 제작·배급업", "60": "방송업", "61": "우편·통신업",
    "62": "컴퓨터 프로그래밍·시스템 통합", "63": "정보서비스업", "64": "금융업", "65": "보험·연금업",
    "66": "금융·보험 관련 서비스업", "68": "부동산업", "70": "연구개발업", "71": "전문 서비스업",
    "72": "건축기술·엔지니어링 서비스업", "73": "기타 전문·과학·기술 서비스업",
    "74": "사업시설 관리·조경 서비스업", "75": "사업 지원 서비스업", "76": "임대업(부동산 제외)",
    "85": "교육 서비스업", "86": "보건업", "90": "창작·예술·여가 서비스업",
    "91": "스포츠·오락 서비스업", "95": "개인·소비용품 수리업", "96": "기타 개인 서비스업",
}


def sector(code):
    """업종코드 → (묶음 코드, 이름)."""
    if code == HOLDING_CODE:
        return HOLDING_CODE, "지주회사(비금융)"
    div = code[:2]
    return div, KSIC_DIVISIONS.get(div, f"중분류 {div}")


def read_csv(path):
    try:
        with open(path, encoding="utf-8-sig") as f:
            return list(csv.DictReader(f))
    except FileNotFoundError:
        sys.exit(f"{path}이(가) 없습니다. 먼저 backtest.py --years 2016-2025 를 실행하세요.")


def save_csv(path, rows):
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def load_picks():
    picks = read_csv(PICKS_CSV)
    for p in picks:
        p["ret"] = float(p["수익률(비용 후 %)"])
        p["year"] = int(p["기준일"][:4])
        p["sector_code"], p["sector_name"] = sector(p["업종코드"])
        p["delisted"] = p["상태"].startswith("상장폐지")
    return picks


def r2(x):
    return round(x, 2)


# ---------------------------------------------------------------
# 1. 상위·하위
# ---------------------------------------------------------------

def top_bottom(picks):
    ranked = sorted(picks, key=lambda p: p["ret"], reverse=True)
    rows = []
    for group, chosen in (("상위", ranked[:TOP_N]), ("하위", ranked[-TOP_N:][::-1])):
        for rank, p in enumerate(chosen, 1):
            rows.append({
                "구분": group, "순위": rank, "기준일": p["기준일"], "종목코드": p["종목코드"], "회사명": p["회사명"],
                "업종코드": p["업종코드"], "업종": p["sector_name"], "PBR": p["PBR"],
                "3년 평균 ROE(%)": p["3년 평균 ROE(%)"], "수익률(비용 후 %)": p["수익률(비용 후 %)"], "상태": p["상태"],
            })
    return rows


# ---------------------------------------------------------------
# 2. 업종별
# ---------------------------------------------------------------

def by_sector(picks):
    groups = {}
    for p in picks:
        groups.setdefault((p["sector_code"], p["sector_name"]), []).append(p)
    overall = statistics.mean(p["ret"] for p in picks)
    rows = []
    for (code, name), ps in groups.items():
        rets = [p["ret"] for p in ps]
        rows.append({
            "업종 묶음": code, "업종": name, "선별 횟수": len(ps),
            "선별 비율(%)": r2(len(ps) / len(picks) * 100),
            "회사 수": len({p["종목코드"] for p in ps}), "선별된 해 수": len({p["year"] for p in ps}),
            "평균 수익률(%)": r2(statistics.mean(rets)), "중앙값(%)": r2(statistics.median(rets)),
            "전체 평균 대비(%p)": r2(statistics.mean(rets) - overall),
            "상승 비율(%)": r2(sum(r > 0 for r in rets) / len(rets) * 100),
            "수익률 합(%p)": r2(sum(rets)),  # 동일 비중이라 합이 곧 포트폴리오 전체 손익에 대한 기여
            "최고": f"{max(ps, key=lambda p: p['ret'])['회사명']} {max(rets):.1f}%",
            "최저": f"{min(ps, key=lambda p: p['ret'])['회사명']} {min(rets):.1f}%",
            "상장폐지": sum(p["delisted"] for p in ps),
        })
    rows.sort(key=lambda r: (-r["선별 횟수"], r["평균 수익률(%)"]))
    return rows


# ---------------------------------------------------------------
# 3. 여러 해 연속 선별
# ---------------------------------------------------------------

def streaks(years):
    """정렬된 연도 목록 → 연속 구간 [(시작, 끝), ...]."""
    runs = []
    for y in years:
        if runs and y == runs[-1][1] + 1:
            runs[-1][1] = y
        else:
            runs.append([y, y])
    return runs


def compound(rets):
    total = 1.0
    for r in rets:
        total *= 1 + r / 100
    return (total - 1) * 100


def repeats(picks):
    by_code = {}
    for p in picks:
        by_code.setdefault(p["종목코드"], []).append(p)
    rows = []
    for code, ps in by_code.items():
        ps.sort(key=lambda p: p["year"])
        runs = streaks([p["year"] for p in ps])
        longest = max(e - s + 1 for s, e in runs)
        if longest < 2:
            continue
        rets = [p["ret"] for p in ps]
        mean = statistics.mean(rets)
        rows.append({
            "종목코드": code, "회사명": ps[-1]["회사명"], "업종": ps[-1]["sector_name"],
            "선별 횟수": len(ps), "최장 연속(년)": longest,
            "연속 구간": ", ".join(f"{s}" if s == e else f"{s}~{e}" for s, e in runs if e > s),
            "선별된 해": " ".join(str(p["year"]) for p in ps),
            "평균 수익률(%)": r2(mean),
            "선별된 해 복리 누적(%)": r2(compound(rets)),
            "상승한 해": sum(r > 0 for r in rets),
            "PBR 처음→마지막": f"{ps[0]['PBR']}→{ps[-1]['PBR']}",
            "ROE 처음→마지막(%)": f"{ps[0]['3년 평균 ROE(%)']}→{ps[-1]['3년 평균 ROE(%)']}",
            "연도별 수익률(%)": " / ".join(f"{p['year']}:{p['ret']:+.1f}" for p in ps),
            "가치함정 후보": "예" if longest >= TRAP_MIN_STREAK and mean <= TRAP_MAX_MEAN else "",
        })
    rows.sort(key=lambda r: (-r["최장 연속(년)"], -r["선별 횟수"], r["평균 수익률(%)"]))
    return rows


# ---------------------------------------------------------------
# 4. 상장폐지
# ---------------------------------------------------------------

def delisted(picks, yearly):
    by_date = {y["기준일"]: y for y in yearly}
    rows = []
    for p in picks:
        if not p["delisted"]:
            continue
        y = by_date.get(p["기준일"], {})
        rows.append({
            "기준일": p["기준일"], "종목코드": p["종목코드"], "회사명": p["회사명"], "업종": p["sector_name"],
            "PBR": p["PBR"], "3년 평균 ROE(%)": p["3년 평균 ROE(%)"], "매수가": p["매수가"],
            "상태": p["상태"], "수익률(비용 후 %)": p["수익률(비용 후 %)"],
            "그해 전략(−100% 처리 %)": y.get("전략(비용 후 %)", ""),
            "그해 전략(상폐=마지막가 %)": y.get("전략(상폐=마지막가 %)", ""),
        })
    return rows


# ---------------------------------------------------------------
# 출력
# ---------------------------------------------------------------

def show(title, rows, cols):
    print(f"\n{title}")
    if not rows:
        print("  (없음)")
        return
    widths = {c: max(len(str(c)), *(len(str(r[c])) for r in rows)) for c in cols}
    print("  " + "  ".join(str(c).ljust(widths[c]) for c in cols))
    for r in rows:
        print("  " + "  ".join(str(r[c]).ljust(widths[c]) for c in cols))


def main():
    sys.stdout.reconfigure(line_buffering=True)
    picks = load_picks()
    yearly = read_csv(YEARLY_CSV)
    years = sorted({p["year"] for p in picks})
    print(f"{PICKS_CSV}: {years[0]}~{years[-1]} 기준일 {len(years)}개, 선별 {len(picks)}건, "
          f"회사 {len({p['종목코드'] for p in picks})}곳, 평균 수익률 {statistics.mean(p['ret'] for p in picks):.2f}%")

    outputs = {
        "autopsy_top_bottom.csv": top_bottom(picks),
        "autopsy_sector.csv": by_sector(picks),
        "autopsy_repeat.csv": repeats(picks),
        "autopsy_delisted.csv": delisted(picks, yearly),
    }
    show(f"1. 수익률 상위·하위 {TOP_N}개", outputs["autopsy_top_bottom.csv"],
         ["구분", "순위", "기준일", "회사명", "업종", "PBR", "3년 평균 ROE(%)", "수익률(비용 후 %)"])
    show("2. 업종별 (선별 많은 순)", outputs["autopsy_sector.csv"],
         ["업종", "선별 횟수", "회사 수", "평균 수익률(%)", "중앙값(%)", "상승 비율(%)", "수익률 합(%p)", "상장폐지"])
    show(f"3. {TRAP_MIN_STREAK}년 이상 연속 선별", outputs["autopsy_repeat.csv"],
         ["회사명", "업종", "선별 횟수", "최장 연속(년)", "평균 수익률(%)", "선별된 해 복리 누적(%)", "가치함정 후보"])
    show("4. 상장폐지 (−100%로 계산)", outputs["autopsy_delisted.csv"],
         ["기준일", "회사명", "상태", "그해 전략(−100% 처리 %)", "그해 전략(상폐=마지막가 %)"])

    for path, rows in outputs.items():
        if rows:
            save_csv(path, rows)
    print("\n저장: " + ", ".join(f"{p} ({len(r)}행)" for p, r in outputs.items() if r))


if __name__ == "__main__":
    main()
