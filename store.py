"""후보함·진행 ↔ 작업 파일(엑셀) data/workspace.xlsx (CLAUDE.md §7). 불러오기(업로드)는 없다.

작업 공간 = {채널 ID: 기록}. 한 기록 = 셀러 하나(후보함 + 진행 상태 + 캠페인 결과).
"""
from datetime import date, datetime, timedelta
from io import BytesIO
from pathlib import Path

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


NUM_KEYS = {"total", "react", "fit", "buy", "subs", "median_views", "price_low", "price_high",
            "contract", "views", "clicks", "sales"}
DATE_KEYS = {"added", "status_date"}


def _clean(rec, today):
    """엑셀에서 읽은 값 정리. 업로드한 파일은 사용자가 엑셀에서 고쳤을 수 있다(날짜 형식, 숫자 문자열 등)."""
    out = {}
    for k, v in rec.items():
        if k in NUM_KEYS:
            try:
                v = None if v in (None, "") else float(v)
                v = int(v) if v is not None and v.is_integer() else v
            except (TypeError, ValueError):
                v = None
        elif k in DATE_KEYS:
            v = v.date().isoformat() if isinstance(v, datetime) else v.isoformat() if isinstance(v, date) \
                else str(v)[:10] if v else today.isoformat()
        elif v is not None:
            v = str(v).strip() or None
        out[k] = v
    if out["status"] not in STATUSES:
        out["status"] = STATUSES[0]
    out["email"] = out["email"] or (out["emails"] or "").split(", ")[0] or None   # 예전 작업 파일
    return out


def load(src=PATH):
    """작업 파일(경로 또는 업로드한 파일) → 작업 공간. 경로에 파일이 없으면 빈 작업 공간.

    앱에서 받은 작업 파일 형식이 아니면 ValueError.
    """
    if isinstance(src, Path) and not src.exists():
        return {}
    try:
        wb = load_workbook(src, read_only=True)
    except Exception as e:   # 엑셀이 아니거나 깨진 파일
        raise ValueError("엑셀(.xlsx) 파일을 읽을 수 없습니다.") from e
    try:
        if "후보함" not in wb.sheetnames or [c.value for c in next(wb["후보함"].iter_rows(max_row=1))][:1] != ["채널 ID"]:
            raise ValueError("'후보함' 시트가 없거나 형식이 다릅니다. 이 앱의 `작업 파일 받기`로 받은 파일을 올리세요.")
        blank = {k: None for _, k in CAND_COLS + PROG_COLS}
        ws = {str(r["id"]).strip(): blank | r for r in _rows(wb["후보함"], CAND_COLS) if r.get("id")}
        if "진행" in wb.sheetnames:
            for r in _rows(wb["진행"], PROG_COLS):
                if r.get("id") and str(r["id"]).strip() in ws:
                    ws[str(r["id"]).strip()].update(r)
    finally:
        wb.close()
    today = date.today()
    return purge({cid: _clean({**rec, "id": cid}, today) for cid, rec in ws.items()}, today)
