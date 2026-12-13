"""③-2 후보함·예산."""
import streamlit as st

import scoring as S
import store
from scoring import GRADE_LABEL, won

st.title("후보함")
ws = st.session_state.ws

# 작업 파일 올리기: 예전에 받은 작업 파일로 후보함·진행·결과를 되살린다 (배포 앱이 재시작돼 지워졌을 때)
with st.expander("작업 파일 올리기", expanded=not ws):
    up = st.file_uploader("이 앱의 `작업 파일 받기`로 받은 엑셀(.xlsx)", type="xlsx")
    mode = st.radio("방식", ["합치기", "바꾸기"], horizontal=True,
                    help="합치기: 지금 후보함에 더함(같은 채널은 올린 파일 내용으로). 바꾸기: 지금 후보함을 지우고 파일 내용으로.")
    if up and st.button("올리기", type="primary"):
        try:
            loaded = store.load(up)
        except ValueError as e:
            st.error(str(e))
        else:
            if mode == "바꾸기":
                ws.clear()
            ws.update(loaded)
            store.save(ws)
            st.session_state.upload_msg = f"작업 파일에서 후보 {len(loaded)}명을 불러왔습니다 ({mode})."
            st.rerun()
if msg := st.session_state.pop("upload_msg", None):
    st.success(msg)

if not ws:
    st.info("후보함이 비어 있습니다. '셀러 찾기'에서 셀러를 누르고 `후보 담기`를 누르거나, 위에서 작업 파일을 올리세요.")
    st.stop()

last = st.session_state.get("result") or {}
budget = st.number_input("광고 예산 (원, 0 = 계산 안 함)", min_value=0, value=last.get("budget", 0), step=500_000)

recs = sorted(ws.values(), key=lambda x: -(x["total"] or 0))
# 30일 지나 평균 조회수가 비워진 기록은 조회수 0으로 계산 (단가는 남아 있음)
rows = [{"price": (x["price_low"] or 0, x["price_high"] or 0), "median_views": x["median_views"] or 0} for x in recs]
count, used, views = S.apply_budget(rows, budget)
lo, hi = sum(r["price"][0] for r in rows), sum(r["price"][1] for r in rows)

st.write(f"후보 {len(recs)}명 · 예상 단가 합 {won(lo)} ~ {won(hi)} (추정) · "
         f"예상 총 조회수 약 {sum(r['median_views'] for r in rows):,.0f}회")
if budget:
    msg = (f"예산 {won(budget)}: 후보 {len(recs)}명 중 총점 순으로 {count}명 가능 "
           f"(예상 단가 합 {won(used)}, 상한 기준), 예상 조회수 약 {views:,.0f}회")
    (st.success if count else st.warning)(msg)

widths = [1, 4, 1, 2, 3, 1.5, 1]
for col, h in zip(st.columns(widths), ["등급", "채널", "총점", "평균 조회수", "예상 단가", "예산 내", ""]):
    col.markdown(f"**{h}**")
for x, r in zip(recs, rows):
    c = st.columns(widths, vertical_alignment="center")
    c[0].write(GRADE_LABEL.get(x["grade"], x["grade"]))
    c[1].markdown(f"[{x['title']}](https://www.youtube.com/channel/{x['id']})  \n"
                  f":gray[{x['keyword']} · {x['fmt']} · {x['added']} 담음 · {x['status']}]")
    c[2].write(f"{x['total']:.0f}")
    c[3].write(f"{x['median_views']:,.0f}회" if x["median_views"] is not None else "— (30일 지남)")
    c[4].write(f"{won(r['price'][0])} ~ {won(r['price'][1])}")
    c[5].write("✅" if r["in_budget"] else "")
    if c[6].button("빼기", key=f"rm_{x['id']}", help="진행 상태·결과도 함께 지워집니다"):
        del ws[x["id"]]
        store.save(ws)
        st.rerun()
