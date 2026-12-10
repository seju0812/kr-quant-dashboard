# kr-fundamental-dashboard

코스피 전 종목의 PER·PBR·EPS·BPS·종가·시가총액·ROE 를 수집하고, 저PBR·고ROE 종목을 골라내는 스크립트입니다.

## 실행 방법

```bash
export KRX_ID="내아이디"      # data.krx.co.kr 계정
export KRX_PW="내비밀번호"
.venv/bin/python collect.py
```

## 만들어지는 파일

| 파일 | 내용 |
|---|---|
| `kospi_날짜.csv` / `.xlsx` | 코스피 전 종목 |
| `screen_날짜.csv` / `.xlsx` | ROE 15% 이상 + PBR 0 초과 1 이하 종목 (ROE 높은 순) |

- ROE(%) = EPS ÷ BPS × 100
- pandas 로 읽을 때는 `dtype={"종목코드": str}` 를 넣어야 앞자리 0 이 유지됩니다.

## 메모

- PER/PBR/EPS/BPS는 KRX 기준이라 직전 사업연도 확정실적 기준임. TTM 아님.
