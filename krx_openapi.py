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
  같은 파일이 이미 있으면 다시 받지 않는다 (읽기 전용 폴더들도 차례로 본다). 휴장일의 빈 응답은 []로 저장한다.
- 요청은 하나씩, 요청 사이 1초, 하루(KST) 2,000번 이하 (live_data/openapi_calls.json에 날짜별 합계). 넘으면 멈춘다.
- raw_series: 날짜별 전 종목 응답(일별매매정보)으로 한 종목의 [날짜, 원래 종가, 거래량]을 만든다 (clean_data.py --fetch-vanished,
  2026-12-28부터 실시간 경로). 같은 날짜 응답은 여러 종목이 같이 쓴다. 구분:
    휴장일   : 거래일 달력(네이버 삼성전자)에 없는 평일 + 두 시장 모두 빈 응답 → [] 저장, 행 없음
    조회 실패: HTTP 오류·JSON 아님·연결 실패, 또는 달력상 거래일인데 빈 응답, 휴장일인데 자료 있음 → 멈춤 (저장한 날짜는 이어받기)
    종목 없음: 그날 응답은 있는데 그 종목만 없음 (상장 전·상장폐지 뒤) → 그날 행 없음, 개수를 메모에 적음
"""
import time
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
GAP, DAY_LIMIT = 1.0, 2_000
COUNT_FILE = os.path.join("live_data", "openapi_calls.json")


class Pacer:
    """요청 사이 GAP초, 오늘(KST) 합계를 count_file에 적고 limit에 닿으면 멈춤."""

    def __init__(self, count_file=COUNT_FILE, gap=GAP, limit=DAY_LIMIT, clock=time.monotonic, sleep=time.sleep, today=None):
        self.count_file, self.gap, self.limit, self.clock, self.sleep = count_file, gap, limit, clock, sleep
        self.today = today or dt.datetime.now(KST).strftime("%Y-%m-%d")
        self.last = None
        self.calls = 0

    def _counts(self):
        if os.path.exists(self.count_file):
            with open(self.count_file, encoding="utf-8") as f:
                return json.load(f)
        return {}

    def wait(self):
        counts = self._counts()
        if counts.get(self.today, 0) >= self.limit:
            raise KrxOpenApiError(f"오늘 KRX Open API 요청 {counts[self.today]}번: 하루 상한 {self.limit}번. 멈춤 (내일 이어받기)")
        if self.last is not None:
            w = self.gap - (self.clock() - self.last)
            if w > 0:
                self.sleep(w)
        counts[self.today] = counts.get(self.today, 0) + 1
        os.makedirs(os.path.dirname(self.count_file) or ".", exist_ok=True)
        with open(self.count_file + ".tmp", "w", encoding="utf-8") as f:
            json.dump(counts, f)
        os.replace(self.count_file + ".tmp", self.count_file)
        self.last = self.clock()
        self.calls += 1


PACER = Pacer()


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
    """한 번 요청해 OutBlock_1 행 목록. 실패하거나 빈 목록이면 KrxOpenApiError (다시 시도 안 함)."""
    rows = fetch_raw(service, day, key, get)
    if not rows:
        raise KrxOpenApiError(f"{service} {day}: 빈 목록 (거래일이 아니거나 아직 08:00 전, 또는 승인 안 된 서비스)")
    return rows


def fetch_raw(service, day, key, get=None, pacer=None):
    """한 번 요청해 OutBlock_1 행 목록 (빈 목록 []도 그대로). HTTP·JSON·연결 실패면 KrxOpenApiError."""
    if get is None:
        import requests
        get = requests.get
    pacer = PACER if pacer is None else pacer
    if pacer:
        pacer.wait()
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
    return rows


def read_cache(service, day, dirs):
    name = f"openapi_{service}_{day}.json.gz"
    for d in dirs:
        p = os.path.join(d, name)
        if os.path.exists(p):
            with gzip.open(p, "rt", encoding="utf-8") as f:
                return json.load(f)
    return None


def cached_rows(service, day, cache_dir, read_dirs=(), key=None, get=None, now=None, offline=False):
    hit = read_cache(service, day, [cache_dir, *read_dirs])
    if hit is not None:
        if not hit:
            raise KrxOpenApiError(f"{service} {day}: 휴장일로 저장된 날짜 (자료 없음)")
        return hit
    if offline:
        raise KrxOpenApiError(f"오프라인 실행인데 캐시에 없음: openapi_{service}_{day}.json.gz")
    rows = fetch(service, day, key or load_key(), get=get)
    save_rows(service, day, rows, cache_dir, now)
    return rows


def save_rows(service, day, rows, cache_dir, now=None):
    name = f"openapi_{service}_{day}.json.gz"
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


# ---------- 한 종목의 원래 종가 (clean_data.py --fetch-vanished, 실시간) ----------

def day_rows(market, day, trading, cache_dir, read_dirs=(), key=None, get=None):
    """(구분, 행). 구분: '거래일' 또는 '휴장일'. trading: 달력상 거래일인가 (None이면 달력 없음: 두 시장 모두 빈 응답일 때만 휴장일).
    빈 응답과 달력이 맞지 않으면 멈춘다 (조회 실패로 봄)."""
    service = SERVICES[market, "trade"]
    rows = read_cache(service, day, [cache_dir, *read_dirs])
    if rows is None:
        require_ready(day)
        rows = fetch_raw(service, day, key or load_key(), get=get)
        if rows and any(r.get("BAS_DD") not in (None, day) for r in rows):
            raise KrxOpenApiError(f"{service} {day}: 응답 기준일자가 요청과 다름")
        if not rows and trading:
            raise KrxOpenApiError(f"{service} {day}: 달력상 거래일인데 빈 응답 → 조회 실패로 보고 멈춤")
        save_rows(service, day, rows, cache_dir)
    if rows and trading is False:
        raise KrxOpenApiError(f"{service} {day}: 달력상 휴장일인데 자료가 있음 → 멈춤")
    return ("거래일" if rows else "휴장일"), rows


def weekdays(start, last):
    d = dt.date(int(start[:4]), int(start[4:6]), int(start[6:]))
    e = dt.date(int(last[:4]), int(last[4:6]), int(last[6:]))
    out = []
    while d <= e:
        if d.weekday() < 5:     # 토·일은 KRX가 열지 않아 묻지 않는다
            out.append(d.strftime("%Y%m%d"))
        d += dt.timedelta(days=1)
    return out


def raw_series(code, start, end, cache_dir, read_dirs=(), trading_days=None, last=None, markets=("KOSPI", "KOSDAQ"), **kw):
    """한 종목의 [[날짜, 원래 종가, 거래량], ...] (start ~ end, 단 last 또는 달력의 마지막 거래일까지)와 메모.
    pykrx 개별종목시세(원래 종가)와 같은 형식: 종가가 빈 날은 넣지 않는다. 실패하면 KrxOpenApiError (받은 날짜는 캐시에 남아 이어받음)."""
    if trading_days is not None:
        cap = max(d for d in trading_days if d <= end)
        last = min(last, cap) if last else cap
    last = min(end, last) if last else end
    days = set(trading_days) if trading_days is not None else None
    out, n_trade, holidays, absent = [], 0, [], 0
    for day in weekdays(start, last):
        trading = None if days is None else day in days
        kinds, found = set(), None
        for m in markets:
            kind, rows = day_rows(m, day, trading, cache_dir, read_dirs, **kw)
            kinds.add(kind)
            for r in rows:
                if r["ISU_CD"] == code:
                    found = r
        if kinds == {"휴장일"}:
            holidays.append(day)
            continue
        if "휴장일" in kinds:
            raise KrxOpenApiError(f"{day}: 한 시장만 빈 응답 → 조회 실패로 보고 멈춤")
        n_trade += 1
        if found is None:
            absent += 1
            continue
        close = str(found["TDD_CLSPRC"]).replace(",", "")
        if close.replace("-", ""):
            out.append([day, float(close), int(str(found["ACC_TRDVOL"]).replace(",", ""))])
    note = (f"KRX Open API 일별매매정보 {start}~{last}: 거래일 {n_trade}, 휴장일 {len(holidays)}, 그 종목 없는 거래일 {absent}")
    return out, note

