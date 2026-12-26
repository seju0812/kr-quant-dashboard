"""47개 빨간불 검사(quality_check.csv)를 화면과 공개 요약용으로 세는 함수. app.py와 make_check_summary.py가 같이 쓴다.

- 판정 기준(CHECK_PLAN.md)과 quality_check.csv의 원래 판정은 바꾸지 않는다. 여기서는 세기만 한다.
- "사후 점검 후"는 quality_check.csv의 '사후 점검 빚 판정' 칸으로만 만든다 (quality_check.py의 POST_CHECK, README와 같은 규칙):
  - '빨간불로 바뀜' → 빚 빨간불
  - '확인 못 함(기준 시점)' → 세 검사 모두 확인 못 함 (6월 결산이라 계획한 기준 시점의 보고서가 아님)
  - '통과 유지'나 빈칸 → 원래 판정 그대로
- 개수 규칙은 CHECK_PLAN.md "보고 방법": 빨간불 0개는 세 검사가 모두 통과한 회사만, 0개인데 비교 불가·확인 못 함이 있으면 따로.
- 시세 값(주가·시가총액·PBR·PER)은 다루지 않는다.
"""
import pandas as pd

CHECKS = {"현금": "현금 판정", "최근 이익": "최근이익 판정", "빚": "빚 판정"}
VERDICTS = ["빨간불", "통과", "비교 불가", "확인 못 함"]
BUCKETS = ["0개 (세 검사 모두 통과)", "0개, 판정 못 한 검사 있음", "1개", "2개", "3개"]
VIEWS = ["원래 판정", "사후 점검 후"]
# 자료 기준일 (README·CHECK_PLAN.md와 같음)
DATES = {"검사 실행": "2026-12-22", "사후 점검": "2026-12-23", "재무 기준": "2026-09-30 (2026년 3분기보고서)",
         "대상 선별": "2026-12-18 screen.py (PBR 기준일 2026-12-10)"}


def verdicts(q, view):
    """회사별 세 검사 판정 (열 이름: 현금·최근 이익·빚)."""
    out = pd.DataFrame({name: q[col] for name, col in CHECKS.items()})
    if view == "사후 점검 후":
        post = q["사후 점검 빚 판정"].fillna("")
        out.loc[post == "빨간불로 바뀜", "빚"] = "빨간불"
        out.loc[post == "확인 못 함(기준 시점)", list(CHECKS)] = "확인 못 함"
    bad = set(out.stack()) - set(VERDICTS)
    if bad:
        raise ValueError(f"모르는 판정 값: {bad}")
    return out


def bucket(row):
    red = int((row == "빨간불").sum())
    if red == 0:
        return BUCKETS[0] if (row == "통과").all() else BUCKETS[1]
    return f"{red}개"


def summary(q):
    """공개 요약 표: 구분, 항목, 원래 판정, 사후 점검 후 (모두 회사 수). 회사 이름·종목코드 없음."""
    rows = [{"구분": "전체", "항목": "검사한 회사"} | {v: len(q) for v in VIEWS}]
    per = {v: verdicts(q, v) for v in VIEWS}
    b = {v: per[v].apply(bucket, axis=1) for v in VIEWS}
    for name in BUCKETS:
        rows.append({"구분": "빨간불 개수", "항목": name} | {v: int((b[v] == name).sum()) for v in VIEWS})
        if name in ("1개", "2개"):
            rows.append({"구분": "빨간불 개수", "항목": f"{name} 중 판정 못 한 검사 있음"}
                        | {v: int(((b[v] == name) & per[v].isin(["비교 불가", "확인 못 함"]).any(axis=1)).sum()) for v in VIEWS})
    for c in CHECKS:
        for verdict in VERDICTS:
            rows.append({"구분": f"검사: {c}", "항목": verdict} | {v: int((per[v][c] == verdict).sum()) for v in VIEWS})
    out = pd.DataFrame(rows)
    for k, d in DATES.items():
        out[k] = d
    return out


def count(s, group, item, view="원래 판정"):
    r = s[(s["구분"] == group) & (s["항목"] == item)]
    if len(r) != 1:
        raise KeyError(f"{group} / {item}")
    return int(r[view].iloc[0])


def company_table(q):
    """화면용 회사별 표 (로컬 전용). 원래 판정은 그대로 두고, 바뀐 내용은 '사후 점검' 칸에만 적는다."""
    v = verdicts(q, "원래 판정")
    post = q["사후 점검 빚 판정"].fillna("")
    note = [f"빚: {p} — {t}" if p else "" for p, t in zip(post, q["사후 점검"].fillna(""))]
    return pd.DataFrame({"순위": q["순위"], "회사명": q["회사명"], "현금": v["현금"], "최근 이익": v["최근 이익"], "빚": v["빚"],
                         "빨간불 개수": (v == "빨간불").sum(axis=1), "판정 못 한 검사": q["판정 못 한 검사 수"],
                         "사후 점검": note})
