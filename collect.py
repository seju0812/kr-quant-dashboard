# collect.py
# 코스피(KOSPI) 전 종목의 PER, PBR, EPS, BPS, 종가, 시가총액, ROE 를 모아서 저장하고,
# 그중 "ROE 15% 이상 + PBR 0 초과 1 이하" 종목만 따로 골라 저장하는 프로그램입니다.
#
# [실행 전 준비]
# KRX(한국거래소) 정보데이터시스템은 이제 로그인이 필요합니다.
# data.krx.co.kr 에서 회원가입한 뒤, 터미널에서 아래 두 줄을 먼저 입력하세요.
#   export KRX_ID="내아이디"
#   export KRX_PW="내비밀번호"
# 그 다음 실행:
#   .venv/bin/python collect.py
#
# [만들어지는 파일]  (날짜는 데이터 기준일, 예: 20261209)
#   kospi_날짜.csv / kospi_날짜.xlsx   : 코스피 전 종목
#   screen_날짜.csv / screen_날짜.xlsx : 조건에 맞는 종목만 (ROE 높은 순)
#                                       + "일회성 의심", "소형주", "업종명" 표시 컬럼 (표시만 하고 제외하지는 않음)
#
# ※ PER/PBR/EPS/BPS 는 KRX 기준이라 직전 사업연도 확정실적 기준입니다. TTM 아님. (README.md 참고)

import os                           # 환경 변수(KRX_ID, KRX_PW)를 읽기 위해 가져옵니다
import csv                          # CSV 파일을 쓰기 위해 가져옵니다
import datetime                     # 오늘 날짜를 구하고, 하루씩 빼기 위해 가져옵니다
from openpyxl import Workbook       # 엑셀(.xlsx) 파일을 만들기 위해 가져옵니다
from pykrx import stock             # pykrx 의 주식 데이터 기능을 가져옵니다


# ---------------------------------------------------------------
# 조건 값 (여기 숫자만 바꾸면 조건이 바뀝니다)
# ---------------------------------------------------------------
MIN_ROE = 15        # ROE 가 이 값(%) 이상인 종목만 뽑습니다
MAX_PBR = 1         # PBR 이 이 값 이하인 종목만 뽑습니다 (0 보다 커야 하는 조건은 아래에서 따로 확인)

# 표시용 기준 (screen 결과에 표시만 하고, 종목을 빼지는 않습니다)
ONE_OFF_PER = 3                 # PER 이 이 값 미만이면 "일회성 의심" 표시 (일회성 이익으로 PER 이 비정상적으로 낮을 수 있음)
SMALL_CAP = 100_000_000_000     # 시가총액이 이 값(원) 미만이면 "소형주" 표시 (1000억 원 = 100,000,000,000 원)

# 파일의 제목 줄 (CSV 와 엑셀에 똑같이 씁니다)
HEADER = ["날짜", "종목코드", "종목명", "종가", "시가총액", "PER", "PBR", "EPS", "BPS", "ROE(%)"]
SCREEN_HEADER = HEADER + ["일회성 의심", "소형주", "업종명"]  # screen 파일에만 붙는 표시 컬럼 3개
CODE_COLUMN = 2     # 종목코드가 몇 번째 칸인지 (엑셀에서 텍스트 서식을 줄 때 사용, 1부터 셉니다)
ROE_INDEX = 9       # 한 줄(리스트) 안에서 ROE 가 몇 번째 자리인지 (0부터 셉니다)


# ---------------------------------------------------------------
# 함수 만들기: 같은 일을 두 번(전체 / 스크리닝) 하므로 함수로 묶어 둡니다
# ---------------------------------------------------------------
def save_csv(file_name, header, rows):
    """header(제목 줄)와 rows(리스트의 리스트)를 CSV 파일로 저장합니다."""
    f = open(file_name, "w", newline="", encoding="utf-8-sig")  # 파일을 쓰기 모드로 엽니다 (utf-8-sig: 엑셀 한글 깨짐 방지)
    writer = csv.writer(f)                                      # CSV 쓰기 도구를 만듭니다
    writer.writerow(header)                                     # 첫 줄(제목 줄)을 씁니다
    for row in rows:                                            # 각 줄마다 반복하며
        writer.writerow(row)                                    # 파일에 한 줄씩 씁니다
    f.close()                                                   # 다 썼으면 파일을 닫습니다
    print("저장 완료:", file_name, "(", len(rows), "종목 )")       # 끝났다는 메시지를 출력합니다


def save_excel(file_name, header, rows):
    """header 와 rows 를 엑셀(.xlsx) 파일로 저장합니다. 종목코드 칸은 텍스트 서식이라 앞자리 0 이 유지됩니다."""
    wb = Workbook()                     # 새 엑셀 파일(통합 문서)을 만듭니다
    ws = wb.active                      # 첫 번째 시트를 가져옵니다
    ws.title = "KOSPI"                  # 시트 이름을 KOSPI 로 바꿉니다
    ws.append(header)                   # 첫 줄(제목 줄)을 씁니다
    for row in rows:                    # 각 줄마다 반복하며
        ws.append(row)                  # 시트에 한 줄씩 씁니다
    for r in range(2, ws.max_row + 1):              # 2번째 줄(제목 다음)부터 마지막 줄까지 반복하며
        cell = ws.cell(row=r, column=CODE_COLUMN)   # 종목코드 칸을 가져와서
        cell.number_format = "@"                    # 셀 서식을 "텍스트(@)"로 지정합니다 → 005930 이 5930 으로 바뀌지 않습니다
    wb.save(file_name)                  # 엑셀 파일을 저장합니다
    print("저장 완료:", file_name)        # 끝났다는 메시지를 출력합니다


def get_roe(row):
    """정렬할 때 사용: 한 줄에서 ROE 값을 꺼내 줍니다."""
    return row[ROE_INDEX]               # ROE 자리에 있는 값을 돌려줍니다


# ---------------------------------------------------------------
# 1단계: 로그인 정보가 있는지 확인하기
# ---------------------------------------------------------------
krx_id = os.getenv("KRX_ID")    # 환경 변수에서 KRX 아이디를 읽습니다 (없으면 None)
krx_pw = os.getenv("KRX_PW")    # 환경 변수에서 KRX 비밀번호를 읽습니다 (없으면 None)

if krx_id is None or krx_pw is None:                     # 둘 중 하나라도 비어 있으면
    print("KRX_ID / KRX_PW 환경 변수를 먼저 설정해 주세요.")  # 안내 문구를 출력하고
    exit()                                               # 프로그램을 끝냅니다


# ---------------------------------------------------------------
# 2단계: 데이터가 있는 가장 최근 거래일 찾기
# (주말·공휴일에는 데이터가 없으므로, 오늘부터 하루씩 거슬러 올라갑니다)
# ---------------------------------------------------------------
today = datetime.date.today()   # 오늘 날짜를 구합니다
found_date = None               # 찾은 날짜를 담을 변수 (아직 못 찾았으므로 None)
fund = None                     # PER/PBR/EPS/BPS 표를 담을 변수

for i in range(10):                                   # 최대 10일 전까지 확인합니다
    day = today - datetime.timedelta(days=i)          # 오늘에서 i일 뺀 날짜를 구합니다
    day_text = day.strftime("%Y%m%d")                 # "20261210" 같은 글자 형태로 바꿉니다
    print(day_text, "날짜 확인 중...")                   # 지금 어떤 날짜를 보는지 출력합니다

    table = stock.get_market_fundamental(day_text, market="KOSPI")  # 그 날짜의 코스피 전 종목 PER/PBR/EPS/BPS 표를 가져옵니다

    if len(table) > 0:          # 표에 내용이 한 줄이라도 있으면 (= 거래일이면)
        found_date = day_text   # 그 날짜를 기억하고
        fund = table            # 그 표도 기억한 뒤
        break                   # 반복문을 빠져나옵니다

if found_date is None:                          # 10일 동안 한 번도 못 찾았다면
    print("최근 10일 안에 데이터를 찾지 못했습니다.")  # 안내 문구를 출력하고
    exit()                                      # 프로그램을 끝냅니다

print(found_date, "기준 데이터를 찾았습니다. 종목 수:", len(fund))  # 찾은 날짜와 종목 수를 출력합니다

# 같은 날짜의 종가·시가총액 표도 가져옵니다 (PER 표와는 다른 곳에 있어서 한 번 더 불러옵니다)
cap = stock.get_market_cap_by_ticker(found_date, market="KOSPI")  # 컬럼: 종가, 시가총액, 거래량, 거래대금, 상장주식수

# 같은 날짜의 업종 분류 표도 가져옵니다 (컬럼: 종목명, 업종명, 종가, 대비, 등락률, 시가총액)
# 업종 정보는 "있으면 좋은" 정보라서, 가져오다 실패해도 프로그램이 멈추지 않게 try 로 감쌉니다
try:                                                                    # 아래 줄을 시도해 보고
    sector = stock.get_market_sector_classifications(found_date, "KOSPI")  # 업종 분류 표를 가져옵니다
except Exception:                                                       # 에러가 나면
    sector = None                                                       # 업종 표가 없다고 기록합니다

if sector is None or len(sector) == 0:                     # 업종 표를 못 가져왔으면
    print("업종 정보를 가져오지 못해 업종명 칸은 빈칸으로 둡니다.")  # 안내만 하고 계속 진행합니다
    sector = None                                          # 아래에서 "없음"으로 판단할 수 있게 None 으로 맞춥니다


# ---------------------------------------------------------------
# 3단계: 한 종목씩 돌면서 값 꺼내기 + ROE 계산하기
# ---------------------------------------------------------------
all_rows = []                       # 전체 종목 결과를 담을 빈 리스트
screen_rows = []                    # 조건에 맞는 종목만 담을 빈 리스트
total = len(fund.index)             # 전체 종목 수 (진행 상황 표시에 사용)
count = 0                           # 지금까지 처리한 종목 수

for ticker in fund.index:           # 표의 각 줄(종목코드)마다 반복합니다
    count = count + 1               # 처리한 개수를 1 늘립니다

    code = str(ticker)              # 종목코드를 확실하게 문자열로 바꿉니다
    code = code.zfill(6)            # 6자리가 안 되면 앞에 0을 채웁니다 (예: "5930" → "005930")

    name = stock.get_market_ticker_name(code)   # 종목코드로 종목 이름을 찾습니다 (예: 005930 → 삼성전자)

    # PER 표에서 값 꺼내기 (float(), int() 로 감싸서 평범한 파이썬 숫자로 바꿉니다)
    per = float(fund.loc[ticker, "PER"])        # 주가수익비율
    pbr = float(fund.loc[ticker, "PBR"])        # 주가순자산비율
    eps = int(fund.loc[ticker, "EPS"])          # 주당순이익 (원)
    bps = int(fund.loc[ticker, "BPS"])          # 주당순자산 (원)

    # 시가총액 표에서 값 꺼내기 (혹시 이 종목이 시가총액 표에 없으면 빈칸으로 둡니다)
    if ticker in cap.index:                          # 시가총액 표에 이 종목이 있으면
        close = int(cap.loc[ticker, "종가"])          # 종가 (원)
        market_cap = int(cap.loc[ticker, "시가총액"])  # 시가총액 (원)
    else:                                            # 없으면
        close = ""                                   # 종가를 빈칸으로
        market_cap = ""                              # 시가총액도 빈칸으로

    # ROE 계산하기: ROE(%) = EPS ÷ BPS × 100
    # (KRX 는 값이 없을 때 0 을 넣어 주기 때문에, 0 이면 계산하지 않고 빈칸으로 둡니다)
    if bps > 0 and eps != 0:                # BPS 가 양수이고 EPS 가 0 이 아니면
        roe = eps / bps * 100               # ROE 를 계산합니다
        roe = round(roe, 2)                 # 소수점 둘째 자리까지 반올림합니다
    else:                                   # BPS 가 0 이하(자본잠식 등)이거나 EPS 가 없으면
        roe = ""                            # 계산할 수 없으므로 빈칸으로 둡니다

    # 저장할 때 0 은 "값 없음"이라는 뜻이므로 빈칸으로 바꿉니다
    if per == 0:                # PER 이 0 이면 (적자 기업이거나 값이 없는 경우)
        per_text = ""           # 빈칸으로 저장합니다
    else:                       # 0 이 아니면
        per_text = per          # 원래 값을 그대로 씁니다

    if pbr == 0:                # PBR 이 0 이면 (값이 없는 경우)
        pbr_text = ""           # 빈칸으로 저장합니다
    else:                       # 0 이 아니면
        pbr_text = pbr          # 원래 값을 그대로 씁니다

    if eps == 0:                # EPS 가 0 이면 (값이 없는 경우)
        eps_text = ""           # 빈칸으로 저장합니다
    else:                       # 0 이 아니면 (음수 = 적자도 그대로 저장)
        eps_text = eps          # 원래 값을 그대로 씁니다

    if bps == 0:                # BPS 가 0 이면 (값이 없는 경우)
        bps_text = ""           # 빈칸으로 저장합니다
    else:                       # 0 이 아니면
        bps_text = bps          # 원래 값을 그대로 씁니다

    # 한 줄 만들기 (순서는 맨 위 HEADER 와 똑같아야 합니다)
    one_row = [found_date, code, name, close, market_cap, per_text, pbr_text, eps_text, bps_text, roe]
    all_rows.append(one_row)    # 전체 결과 리스트에 추가합니다

    # 스크리닝 조건 확인: ROE 15% 이상 + PBR 0 초과 1 이하
    if roe != "":                                       # ROE 가 계산된 종목 중에서
        if roe >= MIN_ROE and pbr > 0 and pbr <= MAX_PBR:  # 세 조건을 모두 만족하면

            # ① PER 이 3 미만이면 "일회성 의심" 표시 (PER 0 은 값 없음이므로 제외)
            if per > 0 and per < ONE_OFF_PER:           # PER 이 0 보다 크고 3 보다 작으면
                one_off = "일회성 의심"                    # 표시 글자를 넣습니다
            else:                                       # 아니면
                one_off = ""                            # 빈칸으로 둡니다

            # ② 시가총액 1000억 미만이면 "소형주" 표시
            if market_cap != "" and market_cap < SMALL_CAP:  # 시가총액 값이 있고 1000억 원보다 작으면
                small = "소형주"                              # 표시 글자를 넣습니다
            else:                                           # 아니면
                small = ""                                  # 빈칸으로 둡니다

            # ③ 업종명 찾기
            if sector is not None and ticker in sector.index:   # 업종 표가 있고 그 안에 이 종목이 있으면
                sector_name = sector.loc[ticker, "업종명"]       # 업종명을 꺼냅니다 (예: 전기·전자)
            else:                                               # 없으면
                sector_name = ""                                # 빈칸으로 둡니다

            screen_row = one_row + [one_off, small, sector_name]  # 기존 한 줄 뒤에 표시 컬럼 3개를 이어 붙입니다
            screen_rows.append(screen_row)                      # 스크리닝 결과 리스트에 추가합니다

    if count % 100 == 0:                         # 100개마다 한 번씩
        print(count, "/", total, "종목 처리 완료")   # 진행 상황을 출력합니다


# ---------------------------------------------------------------
# 4단계: 스크리닝 결과를 ROE 높은 순으로 정렬하기
# ---------------------------------------------------------------
# key=get_roe : 각 줄의 ROE 값을 기준으로 정렬하라는 뜻
# reverse=True : 큰 값이 위로 오게(내림차순) 하라는 뜻
screen_rows.sort(key=get_roe, reverse=True)


# ---------------------------------------------------------------
# 5단계: 파일로 저장하기 (CSV 와 엑셀 둘 다)
# ---------------------------------------------------------------
save_csv("kospi_" + found_date + ".csv", HEADER, all_rows)        # 전체 종목 → CSV
save_excel("kospi_" + found_date + ".xlsx", HEADER, all_rows)     # 전체 종목 → 엑셀

save_csv("screen_" + found_date + ".csv", SCREEN_HEADER, screen_rows)     # 조건 통과 종목 → CSV (표시 컬럼 포함)
save_excel("screen_" + found_date + ".xlsx", SCREEN_HEADER, screen_rows)  # 조건 통과 종목 → 엑셀 (표시 컬럼 포함)

print("조건(ROE", MIN_ROE, "% 이상, PBR 0 초과", MAX_PBR, "이하)을 통과한 종목:", len(screen_rows), "개")  # 결과 요약
