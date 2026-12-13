"""① 입력(검색 또는 셀러 목록 파일) + ② 랭킹 + ③-1 셀러 상세."""
import re
from datetime import date, datetime, timezone
from io import BytesIO

import streamlit as st
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font, PatternFill

import mail
import scoring as S
import store
import youtube as Y
from scoring import GRADE_LABEL, won

MIN_SUBS_FLOOR = 10_000                 # 최소 구독자 입력 하한
DEFAULT_SUBS = (30_000, 500_000)       # 구독자 범위 기본값 (2026-12-13: 10만~100만 → 3만~50만)
PERIODS = {"1개월": 30, "3개월": 90, "6개월": 180, "1년": 365}
GRADE_FILL = {"S": "FFD966", "A": "A9D08E", "B": "9BC2E6", "C": "D9D9D9"}

st.title("셀러 찾기")
ws = st.session_state.ws


# ── ① 입력 ─────────────────────────────────────────────────
with st.form("search"):
    keyword = st.text_input("상품 키워드 *", placeholder="예) 독도새우")
    c1, c2, c3, c4, c5 = st.columns([1, 1, 1, 1, 1.2])
    min_subs = c1.number_input("최소 구독자", min_value=MIN_SUBS_FLOOR, value=DEFAULT_SUBS[0], step=10_000,
                               help=f"{MIN_SUBS_FLOOR:,}명까지 낮출 수 있습니다.")
    max_subs = c2.number_input("최대 구독자", min_value=MIN_SUBS_FLOOR, value=DEFAULT_SUBS[1], step=50_000)
    fmt = c3.selectbox("콘텐츠 형식", Y.FORMATS, help="기본은 쇼츠(3분 이하). 롱폼은 3분 초과 업로드 영상. 라이브는 끝난 라이브 방송 기준이며, 라이브에서 물건을 파는 라이브커머스 셀러만 남깁니다")
    period = c4.selectbox("최근 업로드 기간", list(PERIODS), index=3,
                          help="키워드 영상을 이 기간 안에 올린 채널만 찾습니다.")
    budget = c5.number_input("광고 예산 (원, 0 = 계산 안 함)", min_value=0, value=0, step=500_000)
    exclude_news = st.checkbox("언론사·방송사 제외", value=True,
                               help="채널 이름(뉴스·일보·방송·KBS 등)이나 최근 영상 절반 이상이 '뉴스/정치' 카테고리인 채널을 뺍니다(추정).")
    go = st.form_submit_button("셀러 찾기", type="primary")
st.caption("검색 1회에 YouTube API 약 300 유닛을 씁니다(하루 무료 10,000). 같은 키워드·조건은 24시간 동안 다시 쓰므로 무료입니다.")

# 셀러 목록 파일: 올리는 즉시 키워드 없이 분석한다 (폼 밖이라 올리면 바로 실행됨)
with st.container(border=True):
    st.markdown("**셀러 목록 파일로 분석** — 키워드 없이, 올리는 즉시 그 채널들을 분석합니다")
    u1, u2 = st.columns([4, 1])
    up = u1.file_uploader("채널 주소·@핸들·채널 ID가 들어 있는 엑셀·CSV·텍스트", type=["xlsx", "csv", "txt"],
                          help="예: https://www.youtube.com/@handle, @handle, UC로 시작하는 채널 ID. 이 앱에서 받은 랭킹·작업 파일도 "
                               "됩니다. 구독자 범위·언론사·라이브커머스 필터는 적용하지 않습니다.")
    up_fmt = u2.selectbox("콘텐츠 형식", Y.FORMATS, key="up_fmt", help="점수 계산에 쓸 영상 종류. 바꾸면 다시 분석합니다.")
    st.caption(f"채널당 API 약 3~6 유닛, 한 번에 최대 {Y.MAX_UPLOAD}개. 분석 결과를 본 뒤 `후보 담기`·`모두 후보함에 담기`로 넘깁니다.")


def file_cells(f):
    """올린 파일 → 칸 글자들. 엑셀은 모든 시트의 모든 칸, CSV·텍스트는 줄·쉼표·탭으로 나눈 칸."""
    data = f.getvalue()
    if f.name.lower().endswith(".xlsx"):
        try:
            wb = load_workbook(BytesIO(data), read_only=True)
        except Exception:
            raise ValueError("엑셀 파일을 읽을 수 없습니다.")
        cells = [c for sh in wb.worksheets for row in sh.iter_rows(values_only=True) for c in row if c]
        wb.close()
        return cells
    for enc in ("utf-8-sig", "cp949"):   # 한글 엑셀에서 저장한 CSV는 cp949인 경우가 많다
        try:
            return re.split(r"[\r\n,\t]+", data.decode(enc))
        except UnicodeDecodeError:
            pass
    raise ValueError("파일 글자 인코딩을 읽을 수 없습니다(UTF-8·CP949).")


# 총점 가중치: 진행 관리에서 입력한 캠페인 결과로 보정한 값 (기본값으로 되돌렸으면 기본값)
W = S.DEFAULT_WEIGHTS if st.session_state.get("calib_off") else S.calibrate(ws.values())[0]


def rerank(res):
    res["rows"] = S.rank(res["sellers"], res["now"], W)


def run(collect, kw, fmt, budget, uploaded):
    """수집 → 상위 채널 댓글 → 결과 저장. collect(key, now, log, progress) → 셀러 목록."""
    now = datetime.now(timezone.utc)
    notes = []
    bar = st.progress(0.0, text="유튜브에서 찾는 중…")
    try:
        key = Y.load_key()
        sellers = collect(key, now, notes.append, lambda i, n: bar.progress(i / n, text=f"채널 영상 받는 중… {i}/{n}"))
        # 1차 점수 상위 채널만 구매 의향 댓글 확인 (비용 때문에)
        top = [r["seller"] for r in S.rank(sellers, now, W)[:Y.COMMENT_TOP_CHANNELS]]
        for i, sl in enumerate(top, 1):
            bar.progress(i / len(top), text=f"댓글 확인 중… {i}/{len(top)}")
            Y.attach_comments(key, sl, now)
    except Y.FatalApiError as e:
        bar.empty()
        st.error(str(e))
        st.stop()
    bar.empty()
    res = st.session_state.result = {"sellers": sellers, "now": now, "keyword": kw, "fmt": fmt, "budget": budget,
                                     "notes": notes, "uploaded": uploaded}
    rerank(res)
    if uploaded and (dropped := len(sellers) - len(res["rows"])):
        notes.append(f"최근 {fmt} 영상이 없어 점수를 못 낸 채널 {dropped}개 (콘텐츠 형식을 '전체'로 바꿔 보세요)")


if go:
    if not keyword.strip():
        st.warning("상품 키워드를 입력하세요.")
    elif min_subs > max_subs:
        st.warning("최소 구독자가 최대 구독자보다 큽니다.")
    else:
        run(lambda key, now, log, prog: Y.find_sellers(key, keyword.strip(), fmt, PERIODS[period], min_subs, max_subs,
                                                       now, log=log, progress=prog, exclude_news=exclude_news),
            keyword.strip(), fmt, budget, uploaded=False)

# 새 파일을 올렸거나 형식을 바꿨을 때만 분석 (다시 그릴 때마다 API를 부르지 않게)
if up and (sig := (up.file_id, up_fmt)) != st.session_state.get("up_sig"):
    st.session_state.up_sig = sig
    try:
        refs = Y.parse_channel_refs(file_cells(up))
    except ValueError as e:
        st.error(str(e))
        refs = []
    if not refs:
        st.warning("파일에서 채널 주소·@핸들·채널 ID를 찾지 못했습니다.")
    else:
        def collect(key, now, log, prog):
            rs = refs
            if len(rs) > Y.MAX_UPLOAD:
                log(f"파일의 채널 {len(rs)}개 중 앞의 {Y.MAX_UPLOAD}개만 분석했습니다.")
                rs = rs[:Y.MAX_UPLOAD]
            cids, missing = Y.resolve_channels(key, rs)
            log(f"올린 파일 '{up.name}'에서 채널 {len(rs)}개를 읽었습니다."
                + (f" 못 찾은 것 {len(missing)}개: {', '.join(missing[:10])}" if missing else ""))
            # 키워드 없이 분석: 관련 영상·적합도는 비어 있고, 반응·구매신호로 순위를 매긴다
            return Y.upload_sellers(key, cids, "", up_fmt, 365, now, log=log, progress=prog)
        run(collect, "", up_fmt, 0, uploaded=True)

res = st.session_state.get("result")
if not res:
    st.stop()
rerank(res)   # 가중치가 바뀌었을 수 있어 매번 다시 매긴다 (API 호출 없음)

# ── ② 랭킹 리스트 ─────────────────────────────────────────
for n in res["notes"]:
    st.caption("· " + n)
rows = res["rows"]
if not rows:
    st.info("조건에 맞는 셀러가 없습니다. 구독자 범위나 기간을 넓혀 보세요.")
    st.stop()

LIVE_FILTER = {"전체": None, "라이브 있음": True, "라이브 없음": False}
c1, c2, c3 = st.columns([1.2, 1, 1.6])
sort = c1.radio("정렬", list(S.SORTS), horizontal=True)
live_f = LIVE_FILTER[c2.radio("라이브 영상", list(LIVE_FILTER), horizontal=True,
                              help="채널에 라이브 방송(다시보기)이 하나라도 있는지로 거릅니다.")]
grades = c3.multiselect("등급", list(GRADE_LABEL), default=list(GRADE_LABEL))


def has_live(r):
    return bool((r["seller"].get("live") or {}).get("count"))   # 예전 검색 결과에는 정보가 없음 → 없음으로


view = sorted([r for r in rows if r["grade"] in grades and (live_f is None or has_live(r) == live_f)],
              key=lambda r: -r[S.SORTS[sort]])
count, used, views = S.apply_budget(view, res["budget"])

if res["budget"]:
    st.success(f"예산 {won(res['budget'])} 안에서 {count}명 가능 · 예상 단가 합 {won(used)} (상한 기준) · "
               f"예상 조회수 약 {views:,.0f}회")
kw = res["keyword"]
who = "올린 파일의 셀러" if res.get("uploaded") else f"'{kw}' 영상을 올린 셀러"
st.caption(f"{who} {len(view)}명 · {sort} · 광고·판매 이력과 예상 단가는 추정입니다 · "
           f"총점 가중치 반응 {W['react']:.2f} · 적합도 {W['fit']:.2f} · 구매신호 {W['buy']:.2f}")

table = [{
    "순위": r["rank"],
    "등급": GRADE_LABEL[r["grade"]],
    "총점": r["total"],
    "프로필": r["seller"]["thumb"],
    "채널": r["seller"]["title"],
    "링크": f"https://www.youtube.com/channel/{r['seller']['id']}",
    "구독자": r["seller"]["subs"],
    "평균 조회수": r["median_views"],
    "조회수/구독자": r["vps"],
    "1만 회당 댓글": r["cpm"],
    "관련 영상": f"{kw} 영상 {r['hits']}개" if kw else "—",
    "라이브": (f"있음 {lv['count']}개 · 최근 {lv['last']}" if (lv := r["seller"].get("live") or {}).get("count")
               else "없음"),
    "광고·판매 이력": f"있음 ({len(r['ads'])}개)" if r["ads"] else "없음",
    "구매 의향 댓글": None if r["comment_rate"] is None else r["comment_rate"],
    "예상 단가": f"{won(r['price'][0])} ~ {won(r['price'][1])}",
    "예산 내": "✅" if r["in_budget"] else "",
    "후보함": "담음" if r["seller"]["id"] in ws else "",
} for r in view]
event = None
if table:
    num = st.column_config.NumberColumn
    st.caption("왼쪽 칸을 눌러 셀러를 고르세요(여러 명 가능). 고른 셀러는 아래에서 후보함에 담고 상세를 볼 수 있습니다.")
    event = st.dataframe(table, hide_index=True, width="stretch", key="ranking",
                         on_select="rerun", selection_mode="multi-row", column_config={
        "총점": st.column_config.ProgressColumn(min_value=0, max_value=100, format="%.0f"),
        "프로필": st.column_config.ImageColumn(width="small"),
        "링크": st.column_config.LinkColumn(display_text="열기"),
        "구독자": num(format="localized"),
        "평균 조회수": num(format="localized", help=f"최근 {res['fmt']} {S.RECENT_N}개 조회수 중앙값"),
        "조회수/구독자": num(format="percent", help="평균 조회수 ÷ 구독자 수"),
        "1만 회당 댓글": num(format="%.1f"),
        "구매 의향 댓글": num(format="percent", help=f"확인한 댓글 중 구매 의향 댓글 비율. 상위 {Y.COMMENT_TOP_CHANNELS}개 채널만 확인(비어 있으면 미확인)"),
        "예산 내": st.column_config.TextColumn(help="위에서부터 예산(예상 단가 상한)에 드는 셀러"),
    }, column_order=None if res["budget"] else [k for k in table[0] if k != "예산 내"])
else:
    st.info("고른 등급에 해당하는 셀러가 없습니다.")


# ── 엑셀 받기 ─────────────────────────────────────────────
def ranking_xlsx(view):
    wb = Workbook()
    ws = wb.active
    ws.title = "셀러 랭킹"
    ws.append(["순위", "등급", "총점", "채널", "구독자", "평균 조회수", "조회수/구독자", "1만 회당 댓글",
               "관련 영상 수", "광고·판매 영상 수", "구매 의향 댓글 비율", "예상 단가 하한", "예상 단가 상한",
               "이메일", "소속사(추정)", "예산 내", "채널 링크"])
    for cell in ws[1]:
        cell.font = Font(bold=True)
    for r in view:
        link = f"https://www.youtube.com/channel/{r['seller']['id']}"
        ws.append([r["rank"], r["grade"], round(r["total"], 1), r["seller"]["title"], r["seller"]["subs"],
                   r["median_views"], r["vps"], round(r["cpm"], 1), r["hits"], len(r["ads"]),
                   r["comment_rate"], r["price"][0], r["price"][1], ", ".join(r["emails"]), r["mcn"] or "",
                   "O" if r["in_budget"] else "", link])
        row = ws.max_row
        ws.cell(row, 2).fill = PatternFill("solid", fgColor=GRADE_FILL[r["grade"]])
        ws.cell(row, 17).hyperlink = link
        for col, f in [(5, "#,##0"), (6, "#,##0"), (7, "0.0%"), (11, "0.0%"), (12, "#,##0"), (13, "#,##0")]:
            ws.cell(row, col).number_format = f
    ws.freeze_panes = "A2"
    for col, w in zip("ABCDEFGHIJKLMNOPQ", [6, 6, 7, 28, 12, 12, 12, 12, 12, 14, 14, 14, 14, 28, 16, 8, 45]):
        ws.column_dimensions[col].width = w
    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()


# ponytail: 고른 줄은 지금 보이는 순서의 번호라, 정렬·필터를 바꾸면 고른 셀러가 바뀔 수 있다
chosen = [view[i] for i in (event.selection.rows if event else []) if i < len(view)]
if view:
    c1, c2 = st.columns([1, 3])
    c1.download_button("엑셀 받기", ranking_xlsx(view), file_name=f"셀러랭킹_{kw or '올린셀러'}_{date.today():%Y%m%d}.xlsx",
                       mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    new = [r for r in chosen if r["seller"]["id"] not in ws]
    if c2.button(f"선택한 {len(new)}명 후보함에 담기", type="primary", disabled=not new,
                 help="표에서 고른 셀러 중 아직 후보함에 없는 셀러를 담습니다. 담은 뒤 '제안 메일'에서 메일을 보냅니다."):
        for r in new:
            ws[r["seller"]["id"]] = store.snapshot(r, kw, res["fmt"], date.today())
        store.save(ws)
        st.session_state.bulk_msg = f"{len(new)}명을 후보함에 담았습니다. '후보함'·'제안 메일'에서 이어서 진행하세요."
        st.rerun()
    if msg := st.session_state.pop("bulk_msg", None):
        st.success(msg)


# ── ③-1 셀러 상세 ────────────────────────────────────────
def video_link(v):
    if not v.get("live") and 0 < v["seconds"] <= Y.SHORTS_MAX_SEC:
        return f"https://www.youtube.com/shorts/{v['id']}"
    return f"https://www.youtube.com/watch?v={v['id']}"


# 표에서 고른 줄이 바뀔 때만 상세 대상을 바꾼다. 댓글 확인 뒤 순서가 바뀌어도 같은 셀러를 계속 보여주기 위해 채널 ID로 기억한다.
# 상세: 고른 셀러 중 하나 (여러 명이면 고르기)
r = None
if chosen:
    r = chosen[0] if len(chosen) == 1 else st.selectbox(
        "상세 볼 셀러", chosen, format_func=lambda x: x["seller"]["title"], key="detail_pick")
if r:
    sl = r["seller"]
    st.divider()
    head = st.columns([1, 8])
    if sl["thumb"]:
        head[0].image(sl["thumb"], width=72)
    head[1].subheader(f"{sl['title']}  ·  {GRADE_LABEL[r['grade']]}  ·  총점 {r['total']:.0f}")
    head[1].caption(f"구독자 {sl['subs']:,}명 · 평균 조회수 {r['median_views']:,.0f}회 · "
                    f"예상 단가 {won(r['price'][0])} ~ {won(r['price'][1])} (추정)")

    c1, c2 = st.columns(2)
    with c1:
        st.markdown("**연락처**")
        st.write(", ".join(r["emails"]) if r["emails"] else "설명에서 이메일을 찾지 못했습니다.")
        st.markdown(f"[채널 정보 페이지에서 비즈니스 이메일 확인](https://www.youtube.com/channel/{sl['id']}/about)")
    with c2:
        st.markdown("**소속사 (MCN, 추정)**")
        st.write(r["mcn"] or "설명에서 알려진 MCN 이름을 찾지 못했습니다.")

    now = res["now"]
    recent = S.eligible(sl["videos"], now)[:S.RECENT_N]
    st.markdown(f"**최근 {res['fmt']} {len(recent)}개**")
    st.dataframe([{
        "제목": v["title"], "링크": video_link(v), "올린 날": v["published"][:10],
        "조회수": v["views"], "좋아요": v["likes"], "댓글": v["comments"],
        "참여율": ((v["likes"] or 0) + (v["comments"] or 0)) / v["views"] if v["views"] else None,
    } for v in recent], hide_index=True, width="stretch", column_config={
        "링크": st.column_config.LinkColumn(display_text="보기"),
        "조회수": st.column_config.NumberColumn(format="localized"),
        "좋아요": st.column_config.NumberColumn(format="localized", help="비어 있으면 숨김"),
        "댓글": st.column_config.NumberColumn(format="localized", help="비어 있으면 꺼짐"),
        "참여율": st.column_config.NumberColumn(format="percent"),
    })

    base = r["median_views"] or 1
    if kw:   # 키워드 없이 분석한 셀러(올린 파일)는 관련 영상이 없다
        st.markdown(f"**'{kw}' 관련 영상 {r['hits']}개** — 채널 평균 조회수 대비")
        st.dataframe([{
            "제목": v["title"], "링크": video_link(v), "올린 날": v["published"][:10],
            "조회수": v["views"], "평균 대비": v["views"] / base,
        } for v in sorted(sl["hits"], key=lambda v: -v["views"])], hide_index=True, width="stretch", column_config={
            "링크": st.column_config.LinkColumn(display_text="보기"),
            "조회수": st.column_config.NumberColumn(format="localized"),
            "평균 대비": st.column_config.NumberColumn(format="%.2f배", help="1배보다 크면 평소보다 잘 나온 영상"),
        })

    st.markdown(f"**광고·판매 영상 {len(r['ads'])}개 (추정)**")
    if r["ads"]:
        st.dataframe([{"제목": v["title"], "링크": video_link(v), "올린 날": v["published"][:10],
                       "걸린 표시": ", ".join(v["markers"])} for v in r["ads"]],
                     hide_index=True, width="stretch",
                     column_config={"링크": st.column_config.LinkColumn(display_text="보기")})
    else:
        st.caption("최근 영상 설명·제목에서 광고·판매 표시를 찾지 못했습니다.")

    st.markdown("**구매 의향 댓글 샘플**")
    if r["comment_rate"] is None:
        st.caption(f"상위 {Y.COMMENT_TOP_CHANNELS}위 밖이라 댓글을 아직 확인하지 않았습니다.")
        if st.button(f"이 셀러 댓글 확인 (API {Y.COMMENT_VIDEOS} 유닛)"):
            try:
                Y.attach_comments(Y.load_key(), sl, now)
            except Y.FatalApiError as e:
                st.error(str(e))
                st.stop()
            rerank(res)
            st.rerun()
    elif r["intent_samples"]:
        st.caption(f"조회수 상위 영상 댓글 {r['comments_checked']}개 중 {r['comment_rate']:.1%}가 구매 의향 댓글")
        for t in r["intent_samples"]:
            st.markdown(f"> {t[:200]}")
    else:
        st.caption(f"확인한 댓글 {r['comments_checked']}개 중 구매 의향 댓글이 없습니다.")

    with st.expander("제안 메일 초안"):
        st.caption("[대괄호] 부분은 '제안 메일' 화면의 보내는 사람 정보로 채워집니다. 틀은 '제안 메일' 화면의 "
                   "'메일 틀 고치기'에서 바꿀 수 있습니다. 오른쪽 위 아이콘으로 복사합니다.")
        subject, body = mail.render(mail.fields(store.snapshot(r, kw, res["fmt"], date.today()),
                                                st.session_state.get("sender", {})))
        st.code(f"제목: {subject}\n\n{body}", language=None, wrap_lines=True)
    if sl["id"] in ws:
        st.success("후보함에 담겨 있습니다. 왼쪽 '후보함'에서 예산을, '진행 관리'에서 섭외 상태를 관리합니다.")
    elif st.button("후보 담기", type="primary"):
        ws[sl["id"]] = store.snapshot(r, kw, res["fmt"], date.today())
        store.save(ws)
        st.rerun()
