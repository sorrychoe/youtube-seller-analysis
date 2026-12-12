"""후보함·진행 ↔ 작업 파일(엑셀) data/workspace.xlsx (CLAUDE.md §7). 불러오기(업로드)는 없다.

작업 공간 = {채널 ID: 기록}. 한 기록 = 셀러 하나(후보함 + 진행 상태 + 캠페인 결과).
"""
from datetime import date, timedelta
from io import BytesIO

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font

import scoring as S
import youtube as Y

PATH = Y.ROOT / "data" / "workspace.xlsx"
STATUSES = ["미연락", "제안 발송", "협상 중", "확정", "거절"]
RAW_MAX_DAYS = 30                       # YouTube 원 데이터 보관 한도 (§7 30일 규칙)
RAW_KEYS = ("subs", "median_views", "emails")
# (엑셀 열 이름, 기록 키)
CAND_COLS = [("채널 ID", "id"), ("채널", "title"), ("키워드", "keyword"), ("형식", "fmt"), ("담은 날", "added"),
             ("등급", "grade"), ("총점", "total"), ("반응", "react"), ("적합도", "fit"), ("구매신호", "buy"),
             ("구독자", "subs"), ("평균 조회수", "median_views"), ("예상 단가 하한", "price_low"),
             ("예상 단가 상한", "price_high"), ("이메일", "emails"),
             ("관련 영상", "hit_title")]
# 보낼 주소(email)는 사용자가 확인·입력하는 연락처라 30일 규칙에서 비우지 않는다
PROG_COLS = [("채널 ID", "id"), ("채널", "title"), ("보낼 이메일", "email"), ("상태", "status"),
             ("상태 바꾼 날", "status_date"), ("계약 단가", "contract"), ("결과 조회수", "views"), ("클릭 수", "clicks"), ("판매량", "sales")]


def snapshot(r, keyword, fmt, today):
    """랭킹 한 줄 → 후보 기록. 담을 때의 지표를 그대로 남긴다(§6 ③-4)."""
    s = r["seller"]
    return {"id": s["id"], "title": s["title"], "keyword": keyword, "fmt": fmt, "added": today.isoformat(),
            "grade": r["grade"], "total": round(r["total"], 1), "react": round(r["react"], 1),
            "fit": round(r["fit"], 1), "buy": round(r["buy"], 1), "subs": s["subs"],
            "median_views": r["median_views"], "price_low": r["price"][0], "price_high": r["price"][1],
            "emails": ", ".join(r["emails"]), "email": r["emails"][0] if r["emails"] else None,
            "hit_title": max(s["hits"], key=lambda v: v["views"])["title"] if s["hits"] else None, "status": STATUSES[0], "status_date": today.isoformat(),
            "contract": None, "views": None, "clicks": None, "sales": None}


def purge(ws, today):
    """담은 지 30일 지난 기록의 YouTube 원 데이터를 비운다. 점수·결과는 남긴다."""
    cutoff = (today - timedelta(days=RAW_MAX_DAYS)).isoformat()
    for rec in ws.values():
        if rec["added"] < cutoff:
            rec.update(dict.fromkeys(RAW_KEYS))
    return ws


def to_bytes(ws, today=None):
    purge(ws, today or date.today())
    wb = Workbook()
    for i, (name, cols) in enumerate([("후보함", CAND_COLS), ("진행", PROG_COLS)]):
        sh = wb.active if i == 0 else wb.create_sheet()
        sh.title = name
        sh.append([c for c, _ in cols])
        for cell in sh[1]:
            cell.font = Font(bold=True)
        for rec in ws.values():
            sh.append([rec[k] for _, k in cols])
        sh.freeze_panes = "A2"
        for j, (c, _) in enumerate(cols):
            sh.column_dimensions[sh.cell(1, j + 1).column_letter].width = 28 if c in ("채널", "채널 ID", "이메일") else 12
    # 가중치 시트: 기록용 (불러올 때는 캠페인 결과에서 다시 계산한다)
    w, n, corr = S.calibrate(ws.values())
    sh = wb.create_sheet("가중치")
    sh.append(["항목", "보정 가중치", "기본값", "판매 성과와 순위 상관", "반영 캠페인 수"])
    for cell in sh[1]:
        cell.font = Font(bold=True)
    for k, name in [("react", "반응"), ("fit", "적합도"), ("buy", "구매신호")]:
        sh.append([name, round(w[k], 3), S.DEFAULT_WEIGHTS[k], round(corr[k], 3) if corr else None, n])
    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()


def save(ws):
    PATH.parent.mkdir(exist_ok=True)
    PATH.write_bytes(to_bytes(ws))


def _rows(sh, cols):
    head = [c.value for c in sh[1]]
    keys = dict(cols)
    for vals in sh.iter_rows(min_row=2, values_only=True):
        yield {keys[h]: v for h, v in zip(head, vals) if h in keys}


def load(path=PATH):
    """작업 파일 → 작업 공간. 파일이 없으면 빈 작업 공간."""
    if not path.exists():
        return {}
    wb = load_workbook(path, read_only=True)
    ws = {r["id"]: {k: None for _, k in CAND_COLS + PROG_COLS} | r for r in _rows(wb["후보함"], CAND_COLS)}
    for r in _rows(wb["진행"], PROG_COLS):
        if r["id"] in ws:
            ws[r["id"]].update(r)
    wb.close()
    for rec in ws.values():   # 예전 작업 파일: 보낼 주소가 비어 있으면 찾은 이메일 첫 번째로
        rec["email"] = rec["email"] or (rec["emails"] or "").split(", ")[0] or None
    return purge(ws, date.today())
