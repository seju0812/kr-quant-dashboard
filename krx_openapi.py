"""KRX Open API (data-dbg.krx.co.kr) 받기: 그날 전종목 시가총액·상장주식수, 종목 목록·주식 종류.

pykrx도 backtest도 import하지 않는다 (pykrx는 import만 해도 data.krx.co.kr에 로그인할 수 있음).
주소·형식은 KRX Open API 개발 명세서(openapi.krx.co.kr '개발 명세서 다운로드', 2026-12-28 확인)대로:
  GET https://data-dbg.krx.co.kr/svc/apis/sto/{서비스}?basDd=YYYYMMDD, 요청 헤더 AUTH_KEY에 인증키, 응답 JSON {"OutBlock_1": [...]}
  stk_bydd_trd / ksq_bydd_trd        유가증권 / 코스닥 일별매매정보: ISU_CD(단축코드), ISU_NM, TDD_CLSPRC, MKTCAP, LIST_SHRS ...
  stk_isu_base_info / ksq_isu_base_info  유가증권 / 코스닥 종목기본정보: ISU_SRT_CD, ISU_ABBRV, KIND_STKCERT_TP_NM(주식종류) ...
  전 거래일 자료는 다음 날 08:00(KST)부터 나온다 (서비스 정의 쿼리의 조건).

- 인증키는 .env의 KRX_OPENAPI_KEY를 읽기만 하고 출력·기록하지 않는다. 오류 메시지에서도 지운다.
- 다시 시도하지 않는다. HTTP 오류·JSON 아님·OutBlock_1 없음·빈 목록이면 KrxOpenApiError로 멈춘다 (다른 출처로 돌아가지 않음).
- 받은 응답은 cache_dir/openapi_{서비스}_{날짜}.json.gz에 그대로 두고, 받은 시각을 cache_dir/received.csv에 적는다.
  같은 파일이 이미 있으면 다시 받지 않는다 (읽기 전용 폴더들도 차례로 본다).
"""
import csv
import datetime as dt
import gzip
import json
import os

BASE = "https://data-dbg.krx.co.kr/svc/apis/sto/"
SERVICES = {("KOSPI", "trade"): "stk_bydd_trd", ("KOSDAQ", "trade"): "ksq_bydd_trd",
            ("KOSPI", "base"): "stk_isu_base_info", ("KOSDAQ", "base"): "ksq_isu_base_info"}
KST = dt.timezone(dt.timedelta(hours=9))
TIMEOUT = 60
READY_HOUR = 8          # 전 거래일 자료가 나오는 시각 (KST)


class KrxOpenApiError(RuntimeError):
    """KRX Open API에서 받지 못함. 다른 출처로 대신하지 않고 멈춘다."""


def load_key(env_path=".env"):
    """KRX_OPENAPI_KEY 값만 읽는다 (출력하지 않음)."""
    key = os.environ.get("KRX_OPENAPI_KEY", "")
    if not key and os.path.exists(env_path):
        with open(env_path, encoding="utf-8") as f:
            for line in f:
                if line.strip().startswith("KRX_OPENAPI_KEY="):
                    key = line.split("=", 1)[1].strip().strip('"').strip("'")
    if not key:
        raise KrxOpenApiError(".env에 KRX_OPENAPI_KEY가 없습니다.")
    return key


def _clean(text, key):
    return str(text).replace(key, "***") if key else str(text)


def fetch(service, day, key, get=None):
    """한 번 요청해 OutBlock_1 행 목록. 실패하면 KrxOpenApiError (다시 시도 안 함)."""
    if get is None:
        import requests
        get = requests.get
    try:
        r = get(BASE + service, params={"basDd": day}, headers={"AUTH_KEY": key}, timeout=TIMEOUT)
    except Exception as e:   # 메시지에 키가 들어갈 수 있어 종류만
        raise KrxOpenApiError(f"{service} {day}: 연결 실패 ({type(e).__name__})") from None
    body = _clean(getattr(r, "text", ""), key)[:300]
    if r.status_code != 200:
        raise KrxOpenApiError(f"{service} {day}: HTTP {r.status_code} {body}")
    try:
        data = r.json()
    except Exception:
        raise KrxOpenApiError(f"{service} {day}: JSON이 아님 {body}") from None
    rows = data.get("OutBlock_1") if isinstance(data, dict) else None
    if not isinstance(rows, list):
        raise KrxOpenApiError(f"{service} {day}: OutBlock_1 없음 {body}")
    if not rows:
        raise KrxOpenApiError(f"{service} {day}: 빈 목록 (거래일이 아니거나 아직 08:00 전, 또는 승인 안 된 서비스)")
    return rows


def cached_rows(service, day, cache_dir, read_dirs=(), key=None, get=None, now=None, offline=False):
    name = f"openapi_{service}_{day}.json.gz"
    for d in [cache_dir, *read_dirs]:
        p = os.path.join(d, name)
        if os.path.exists(p):
            with gzip.open(p, "rt", encoding="utf-8") as f:
                return json.load(f)
    if offline:
        raise KrxOpenApiError(f"오프라인 실행인데 캐시에 없음: {name}")
    rows = fetch(service, day, key or load_key(), get=get)
    os.makedirs(cache_dir, exist_ok=True)
    path = os.path.join(cache_dir, name)
    with gzip.open(path + ".tmp", "wt", encoding="utf-8") as f:
        json.dump(rows, f, ensure_ascii=False)
    os.replace(path + ".tmp", path)
    log = os.path.join(cache_dir, "received.csv")
    new = not os.path.exists(log)
    with open(log, "a", newline="", encoding="utf-8-sig") as f:   # monthly_data.py·clean_data.py와 같은 형식
        w = csv.writer(f)
        if new:
            w.writerow(["파일", "받은 시각(KST)"])
        w.writerow([name, (now or dt.datetime.now(KST)).isoformat(timespec="seconds")])
    return rows


def num(s):
    s = str(s).replace(",", "").strip()
    return float(s) if s not in ("", "-") else None


def market_caps(day, market, cache_dir, read_dirs=(), **kw):
    """{단축코드: [종가, 시가총액, 상장주식수]} (backtest.market_caps와 같은 모양)."""
    rows = cached_rows(SERVICES[market, "trade"], day, cache_dir, read_dirs, **kw)
    out = {}
    for r in rows:
        if r.get("BAS_DD") not in (None, day):
            raise KrxOpenApiError(f"{market} {day}: 응답 기준일자 {r.get('BAS_DD')}가 요청과 다름")
        close, cap, shares = num(r["TDD_CLSPRC"]), num(r["MKTCAP"]), num(r["LIST_SHRS"])
        if None in (close, cap, shares):   # 건너뛰면 종목 목록이 조용히 줄어든다 → 멈춤
            raise KrxOpenApiError(f"{market} {day} {r.get('ISU_CD')}: 종가·시가총액·상장주식수 중 빈 값")
        out[r["ISU_CD"]] = [close, cap, shares]
    if not out:
        raise KrxOpenApiError(f"{market} {day}: 시가총액이 있는 종목이 없음")
    return out


def base_info(day, market, cache_dir, read_dirs=(), **kw):
    """{단축코드: {"이름": 약명, "주식종류": KIND_STKCERT_TP_NM, "증권구분": SECUGRP_NM, "소속부": SECT_TP_NM}}."""
    rows = cached_rows(SERVICES[market, "base"], day, cache_dir, read_dirs, **kw)
    return {r["ISU_SRT_CD"]: {"이름": r.get("ISU_ABBRV"), "주식종류": r.get("KIND_STKCERT_TP_NM"),
                              "증권구분": r.get("SECUGRP_NM"), "소속부": r.get("SECT_TP_NM")} for r in rows}


def listed_tickers(day, market, cache_dir, read_dirs=(), **kw):
    """{단축코드: 약명} (backtest.listed_tickers와 같은 모양)."""
    return {t: v["이름"] for t, v in base_info(day, market, cache_dir, read_dirs, **kw).items()}


def require_ready(day, now=None):
    """전 거래일 자료는 다음 날 08:00 뒤에 나온다. 그 전이면 받지 않고 멈춘다."""
    d = dt.date(int(day[:4]), int(day[4:6]), int(day[6:]))
    ready = dt.datetime.combine(d + dt.timedelta(days=1), dt.time(READY_HOUR), tzinfo=KST)
    if (now or dt.datetime.now(KST)) < ready:
        raise KrxOpenApiError(f"{day} 자료는 {ready:%Y-%m-%d %H:%M} KST 뒤에 받을 수 있습니다 (그 전에는 받지 않음).")
