"""월별 실시간 예측의 공개 확인과 채점 (LIVE_PLAN.md). 새 예측은 만들지 않는다.

  .venv/bin/python live_score.py --check-push 2026-12                       # push 직후: GitHub push 시각 확인 → live/published.csv
  .venv/bin/python live_score.py --month 2026-12 --data live_data/2027-01   # 한 달 뒤 채점 → live/results.csv 한 줄
  .venv/bin/python live_score.py --resolve --data live_data/2027-03         # 정답 없던 종목이 풀렸는지 → 보정 기록

기록 파일 (모두 한 줄씩 추가만 한다. 기존 줄은 고치거나 지우지 않는다):
  live/published.csv          : 예측 달, 예측 파일을 추가한 커밋, GitHub에 push된 시각, 마감, 늦음 여부
  live/results.csv            : 그달 채점 (한 달에 한 줄. 이미 있으면 멈춤)
  live/pending.csv            : 채점 때 정답이 없던 종목 (다음 월말까지 거래정지 등)
  live/pending_resolved.csv   : 그중 나중에 정답이 생긴 종목 (매도일만, 종목별 수익률은 적지 않음)
  live/results_corrections.csv: 정답이 새로 생긴 달을 그 시점 데이터로 다시 계산한 보정 결과 (results.csv 줄은 그대로)

공개 시각: 커밋 시각이 아니라 GitHub에 push된 시각.
  GitHub REST API 'List repository activities'(GET /repos/{owner}/{repo}/activity, 공개 저장소는 로그인 없이 됨)의
  push 기록(시각, before, after) 중 예측 파일을 처음 추가한 커밋이 after에는 들어 있고 before에는 없는 가장 이른 push.
  사람이 확인: https://github.com/seju0812/kr-quant-dashboard/activity (또는 위 API를 curl로).
  이 기록이 얼마나 오래 남는지 문서에 없어서, push 직후 --check-push로 live/published.csv에 남긴다.
  마감: 월말 다음 평일 09:00 KST (공휴일은 따지지 않아 실제보다 이를 수 있음 → '늦음' 쪽으로 보수적).

계산 (robustness_dm.py 확인 1번과 같은 정의, portfolio·net 함수 그대로):
  - 같은 크기: 예측 파일의 전 종목을 그 월말 시가총액으로 10분위. 산 종목마다 같은 분위 종목들의 다음 달 수익률 평균을 빼고 평균.
  - 정답(next_ret): --data 폴더의 monthly_clean_all.csv(clean_data.py 규칙)의 그 월말 행. 없으면 '정답 없음' → pending.csv.
  - 정답 없음이 풀리는 경우: 나중 데이터로 만든 monthly_clean_all.csv에 그 행이 정답과 함께 생기면(거래 재개 뒤 첫 거래 월말
    종가에 팔거나, 그 전에 상장폐지되면 마지막 거래일 종가 등, clean_data.py 규칙 그대로) 해결로 본다. 보유 기간에 못 믿는 달이
    끼는 등 clean_data.py 규칙상 정답을 만들 수 없는 종목은 계속 대기로 남는다.
  - 회전: 전달 예측 파일의 보유와 비교한 (매수 비율 + 매도 비율). 첫 달은 전부 매수.

참고: KRX 종가 기준 (LIVE_PLAN.md 8절, 2026-12-26 첫 예측 전에 추가. 판정에는 쓰지 않음):
  - 주 채점은 위 그대로 네이버 가격(next_ret). 같은 줄에 '참고(KRX 종가)' 열을 항상 같이 적는다.
  - 산 종목·비교 종목 모두 다음 달 수익률을 KRX 월말 종가(그날 전종목 시가총액 캐시의 종가)로 바꿔 같은 계산을 한다.
  - 네이버 값을 그대로 쓰는 경우: 두 월말 사이 상장주식수가 바뀐 종목(분할·병합·증자 등, 개수 기록),
    그 밖에 KRX 값이 없거나 0인 종목·다음 월말에 팔지 않은 종목(exit_date가 다음 월말이 아님: 정지·상장폐지 등, 개수 기록).
  - KRX 자료는 받아 둔 캐시(live_data/*/cache, krx_cache)만 읽고 다시 받지 않는다. 없으면 '자료 없음'으로 적고 주 채점은 그대로.
"""
import argparse
import datetime as dt
import glob
import gzip
import json
import os
import subprocess
import urllib.request

import pandas as pd

import robustness_dm as rdm
from live_predict import FILES, FIRST_MONTH, KST, LIVE_DIR, caps, prev_month
from model_xgb import month_decile

REPO = "seju0812/kr-quant-dashboard"
ACTIVITY_URL = f"https://api.github.com/repos/{REPO}/activity"
PUBLISHED_CSV = os.path.join(LIVE_DIR, "published.csv")
RESULTS_CSV = os.path.join(LIVE_DIR, "results.csv")
PENDING_CSV = os.path.join(LIVE_DIR, "pending.csv")
RESOLVED_CSV = os.path.join(LIVE_DIR, "pending_resolved.csv")
CORRECTIONS_CSV = os.path.join(LIVE_DIR, "results_corrections.csv")
ZERO = "0" * 40
REF = "참고(KRX 종가) "


def append(path, rows):
    pd.DataFrame(rows).to_csv(path, mode="a", header=not os.path.exists(path), index=False, encoding="utf-8-sig")


def read(path):
    return pd.read_csv(path, dtype={"종목코드": str, "예측 달": str}, encoding="utf-8-sig") if os.path.exists(path) else None


def pred_path(month):
    return os.path.join(LIVE_DIR, f"예측_{month}.csv")


def adding_commit(path):
    out = subprocess.run(["git", "log", "--diff-filter=A", "--format=%H", "--", path], capture_output=True, text=True).stdout.split()
    return out[-1] if out else None


def is_ancestor(a, b):
    return b != ZERO and subprocess.run(["git", "merge-base", "--is-ancestor", a, b], capture_output=True).returncode == 0


def deadline(month_end):
    """월말 다음 평일 09:00 KST (공휴일은 따지지 않음)."""
    d = dt.date.fromisoformat(month_end) + dt.timedelta(days=1)
    while d.weekday() >= 5:
        d += dt.timedelta(days=1)
    return dt.datetime.combine(d, dt.time(9, 0), tzinfo=KST)


def github_pushes():
    """main 브랜치 push 기록 [(시각, before, after)] (최근 것부터, 최대 300개)."""
    out = []
    for page in (1, 2, 3):
        req = urllib.request.Request(f"{ACTIVITY_URL}?per_page=100&page={page}", headers={"Accept": "application/vnd.github+json",
                                                                                        "User-Agent": "live-score"})
        rows = json.load(urllib.request.urlopen(req, timeout=30))
        out += [(dt.datetime.fromisoformat(r["timestamp"].replace("Z", "+00:00")), r["before"], r["after"]) for r in rows
                if r.get("ref") == "refs/heads/main" and r.get("activity_type") in ("push", "branch_creation")]
        if len(rows) < 100:
            break
    return out


def check_push(month):
    """예측 파일을 추가한 커밋이 GitHub main에 처음 들어간 push 시각 → published.csv."""
    done = read(PUBLISHED_CSV)
    if done is not None and (done["예측 달"] == month).any():
        raise SystemExit(f"{PUBLISHED_CSV}에 {month}가 이미 있습니다.")
    commit = adding_commit(pred_path(month))
    if commit is None:
        raise SystemExit(f"{pred_path(month)}가 커밋되지 않았습니다.")
    subprocess.run(["git", "fetch", "-q", "origin"], check=True)
    hits = [(t, b, a) for t, b, a in github_pushes() if is_ancestor(commit, a) and not is_ancestor(commit, b)]
    if not hits:
        raise SystemExit(f"GitHub push 기록에서 커밋 {commit[:7]}를 찾지 못했습니다. push했는지, {ACTIVITY_URL} 를 확인하세요.")
    pushed = min(hits)[0].astimezone(KST)
    log = pd.read_csv(os.path.join(LIVE_DIR, "log.csv"), encoding="utf-8-sig")
    end = log.loc[log["월말"].str[:7] == month, "월말"].iloc[0]
    due = deadline(end)
    row = {"예측 달": month, "월말": end, "커밋": commit[:12], "push 시각(KST)": pushed.isoformat(timespec="seconds"),
           "공개 마감(KST)": due.isoformat(timespec="seconds"), "늦음": "늦음" if pushed > due else "",
           "확인 시각(KST)": dt.datetime.now(KST).isoformat(timespec="seconds"), "출처": ACTIVITY_URL}
    append(PUBLISHED_CSV, [row])
    print(pd.Series(row).to_string())


def month_frame(month, data):
    """예측 파일 + 정답 + 같은 크기 기준. (그달 행, 전달 보유 포함 행, 월말)."""
    clean = pd.read_csv(os.path.join(data, FILES["clean"]), dtype={"종목코드": str}, encoding="utf-8-sig",
                        usecols=["월말", "종목코드", "next_ret", "exit_date"])
    ends = sorted(m for m in clean["월말"].unique() if m[:7] == month)
    assert len(ends) == 1, f"{month} 월말 정답이 {data}의 monthly_clean_all.csv에 없음 (다음 월말 데이터로 만든 폴더인지 확인)"
    end = ends[0]
    p = pd.read_csv(pred_path(month), dtype={"종목코드": str}, encoding="utf-8-sig").assign(월말=end)
    p = p.merge(clean[clean["월말"] == end], on=["월말", "종목코드"], how="left", validate="one_to_one")
    p = p.merge(caps(data), on=["월말", "종목코드"], how="left", validate="one_to_one")
    assert p["시가총액"].notna().all(), "예측 종목 중 시가총액 없는 종목"
    p["cap_dec"] = month_decile(p, "시가총액")
    p["size_mean"] = p.groupby("cap_dec")["next_ret"].transform("mean")
    p["연도"] = int(end[:4])
    frames = [p]
    if month > FIRST_MONTH:   # 회전 계산용 전달 보유 (정답·비교 기준은 쓰지 않음, 정렬상 앞에 오는 표시값)
        prev = pd.read_csv(pred_path(prev_month(month)), dtype={"종목코드": str}, encoding="utf-8-sig")
        frames.insert(0, prev.assign(월말="0000-00-00", next_ret=float("nan"), size_mean=float("nan"), 연도=0))
    return p, pd.concat(frames, ignore_index=True), end


def metrics(both, end):
    row = {}
    for name, col in (("A", "A 보유"), ("B", "B 보유")):
        r = rdm.portfolio(both, lambda g, c=col: g[g[c] == 1], lambda g, sel: sel["size_mean"]).loc[end]
        row[f"{name} 종목 수"] = int(r["종목 수"])
        row[f"{name} 정답 없음"] = int(both.loc[(both["월말"] == end) & (both[col] == 1), "next_ret"].isna().sum())
        row[f"{name} 같은 크기 대비 비용 전(%p)"] = round(r["초과"] * 100, 4)
        row[f"{name} 회전(매수+매도)"] = round(r["회전"], 4)
        row[f"{name} 같은 크기 대비 비용 후(%p, 각 {rdm.BASE_COST:.1%})"] = round(rdm.net(r, rdm.BASE_COST) * 100, 4)
    return row


def krx_closes(day, data):
    """그날 KOSPI+KOSDAQ {종목코드: [종가, 시가총액, 상장주식수]} (받아 둔 캐시만). 한 시장이라도 없으면 None."""
    dirs = [os.path.join(data, "cache")] + sorted(glob.glob(os.path.join("live_data", "*", "cache")), reverse=True) + ["krx_cache"]
    out = {}
    for mkt in ("KOSPI", "KOSDAQ"):
        path = next((p for p in (os.path.join(d, f"marketcap_{mkt}_{day}.json.gz") for d in dirs) if os.path.exists(p)), None)
        if path is None:
            return None
        with gzip.open(path, "rt", encoding="utf-8") as f:
            for code, v in json.load(f).items():
                out.setdefault(code, v)
    return out


def krx_reference(p, now, nxt, next_end):
    """p(그달 행: 종목코드, next_ret, exit_date, cap_dec)의 next_ret을 KRX 월말 종가 수익률로 바꾼 복사본과 개수.
    상장주식수가 바뀐 종목, KRX 값이 없거나 다음 월말에 팔지 않은 종목은 네이버 값 그대로."""
    q = p.copy()
    n = {"KRX 종가 사용": 0, "주식수 바뀌어 네이버 사용": 0, "그 밖에 네이버 사용": 0}
    for ix, code, ret, exit_date in zip(q.index, q["종목코드"], q["next_ret"], q["exit_date"]):
        if pd.isna(ret):
            continue   # 정답 없음은 그대로 (pending)
        a, b = now.get(code), nxt.get(code)
        if exit_date != next_end or not a or not b or not a[0] or not b[0]:
            n["그 밖에 네이버 사용"] += 1
        elif a[2] != b[2]:
            n["주식수 바뀌어 네이버 사용"] += 1
        else:
            q.at[ix, "next_ret"] = b[0] / a[0] - 1
            n["KRX 종가 사용"] += 1
    q["size_mean"] = q.groupby("cap_dec")["next_ret"].transform("mean")
    return q, n


def reference_metrics(p, both, end, data):
    """참고: KRX 종가 기준 같은 계산 (판정에 쓰지 않음). 다음 월말은 --data 폴더 info.json의 마지막 거래일."""
    info_path = os.path.join(data, "info.json")
    nxt_day = json.load(open(info_path, encoding="utf-8")).get("last_trading_day") if os.path.exists(info_path) else None
    now = krx_closes(end.replace("-", ""), data)
    nxt = krx_closes(nxt_day, data) if nxt_day else None
    if now is None or nxt is None:
        return {REF + "상태": "자료 없음 (받아 둔 KRX 캐시 없음, 다시 받지 않음)"}
    q, n = krx_reference(p, now, nxt, f"{nxt_day[:4]}-{nxt_day[4:6]}-{nxt_day[6:]}")
    both_q = pd.concat([both[both["월말"] != end], q], ignore_index=True)
    row = {REF + "상태": "계산함", **{REF + k: v for k, v in n.items()}}
    row.update({REF + k: v for k, v in metrics(both_q, end).items() if "정답 없음" not in k and "종목 수" not in k})
    return row


def vanished_fetch_failures(data):
    """KRX 원래 종가 캐시(krxraw_*) 중 '조회 실패'로 저장된 것. 실패를 자료 없음(−100%)으로 채점하지 않으려고 본다
    (예전 clean_data.py --fetch-vanished는 조회 실패도 빈 결과로 저장했음, 2026-12-28 수정)."""
    dirs = [os.path.join(data, "cache")] + sorted(glob.glob(os.path.join("live_data", "*", "cache"))) + ["krx_cache"]
    bad = []
    for d in dict.fromkeys(dirs):
        for path in glob.glob(os.path.join(d, "krxraw_*.json.gz")):
            with gzip.open(path, "rt", encoding="utf-8") as f:
                if str(json.load(f).get("note", "")).startswith("조회 실패"):
                    bad.append(path)
    return bad


def require_no_fetch_failures(data):
    bad = vanished_fetch_failures(data)
    if bad:
        raise SystemExit(f"KRX 원래 종가 '조회 실패' 캐시 {len(bad)}개 {bad[:3]}: 자료 없음(−100%)과 구분할 수 없어 채점하지 않습니다.")


def score(month, data):
    require_no_fetch_failures(data)
    if not os.path.exists(pred_path(month)):
        raise SystemExit(f"{pred_path(month)}가 없습니다.")
    done = read(RESULTS_CSV)
    if done is not None and (done["예측 달"] == month).any():
        raise SystemExit(f"{RESULTS_CSV}에 {month} 줄이 이미 있습니다. 기존 줄은 고치지 않습니다.")
    pub = read(PUBLISHED_CSV)
    pub = None if pub is None else pub[pub["예측 달"] == month]
    if pub is None or pub.empty:
        raise SystemExit(f"{month}의 GitHub push 시각이 {PUBLISHED_CSV}에 없습니다. 먼저 --check-push {month}")
    p, both, end = month_frame(month, data)
    now = dt.datetime.now(KST).isoformat(timespec="seconds")
    row = {"예측 달": month, "월말": end, "채점 시각(KST)": now, "채점 데이터": data,
           "push 시각(KST)": pub["push 시각(KST)"].iloc[0], "늦음": pub["늦음"].fillna("").iloc[0],
           "종목 수": len(p), "정답 없음": int(p["next_ret"].isna().sum())}
    row.update(metrics(both, end))
    row.update(reference_metrics(p, both, end, data))   # 참고만, 판정에 쓰지 않음
    append(RESULTS_CSV, [row])
    miss = p[p["next_ret"].isna()]
    if len(miss):
        append(PENDING_CSV, [{"예측 달": month, "월말": end, "종목코드": t, "종목명": n, "A 보유": a, "B 보유": b, "기록 시각(KST)": now}
                             for t, n, a, b in miss[["종목코드", "종목명", "A 보유", "B 보유"]].itertuples(index=False)])
    print(f"{RESULTS_CSV}에 {month} 한 줄 추가" + (f", 정답 없음 {len(miss)}종목 → {PENDING_CSV}" if len(miss) else ""))
    print(pd.Series(row).to_string())


def resolve(data):
    """pending.csv 중 --data 시점 monthly_clean_all.csv에 정답이 생긴 종목 → pending_resolved.csv, 그달 보정 → results_corrections.csv."""
    require_no_fetch_failures(data)
    pend = read(PENDING_CSV)
    if pend is None:
        raise SystemExit(f"{PENDING_CSV}가 없습니다 (정답 없는 종목이 아직 없음).")
    solved = read(RESOLVED_CSV)
    solved_keys = set() if solved is None else set(zip(solved["예측 달"], solved["종목코드"]))
    clean = pd.read_csv(os.path.join(data, FILES["clean"]), dtype={"종목코드": str}, encoding="utf-8-sig",
                        usecols=["월말", "종목코드", "next_ret", "exit_date"])
    now = dt.datetime.now(KST).isoformat(timespec="seconds")
    for month, g in pend.groupby("예측 달"):
        g = g[[(month, t) not in solved_keys for t in g["종목코드"]]]
        hit = g.merge(clean, on=["월말", "종목코드"], how="inner")
        hit = hit[hit["next_ret"].notna()]
        if hit.empty:
            print(f"{month}: 새로 풀린 종목 없음 (대기 {len(g)})")
            continue
        append(RESOLVED_CSV, [{"예측 달": month, "종목코드": t, "매도일(exit_date)": e, "확인 시각(KST)": now, "확인 데이터": data}
                              for t, e in hit[["종목코드", "exit_date"]].itertuples(index=False)])
        p, both, end = month_frame(month, data)
        row = {"예측 달": month, "월말": end, "보정 시각(KST)": now, "보정 데이터": data,
               "원래 정답 없음": int((pend["예측 달"] == month).sum()), "이번에 풀림": len(hit),
               "남은 대기": int(p["next_ret"].isna().sum())}
        row.update(metrics(both, end))
        row.update(reference_metrics(p, both, end, data))   # 참고만
        append(CORRECTIONS_CSV, [row])
        print(f"{month}: {len(hit)}종목 풀림 → {RESOLVED_CSV}, 보정 결과 → {CORRECTIONS_CSV} (results.csv는 그대로)")


def main():
    ap = argparse.ArgumentParser()
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--check-push", metavar="YYYY-MM", help="push 직후: GitHub push 시각을 published.csv에 기록")
    g.add_argument("--month", metavar="YYYY-MM", help="그달 예측 채점 (다음 월말 데이터 필요)")
    g.add_argument("--resolve", action="store_true", help="정답 없던 종목이 풀렸는지 확인하고 보정 기록")
    ap.add_argument("--data", help="실시간 데이터 폴더 (live_data/YYYY-MM). --month, --resolve에 필요")
    a = ap.parse_args()
    if a.check_push:
        check_push(a.check_push)
    else:
        if not a.data:
            raise SystemExit("--data live_data/YYYY-MM 를 주세요 (연구용 파일로 채점하지 않음).")
        score(a.month, a.data) if a.month else resolve(a.data)


if __name__ == "__main__":
    main()
