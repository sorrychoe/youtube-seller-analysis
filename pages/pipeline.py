"""③-3 진행 관리: 상태·계약 단가·캠페인 결과."""
from collections import Counter
from datetime import date

import pandas as pd
import streamlit as st

import scoring as S
import store

st.title("진행 관리")
ws = st.session_state.ws
if not ws:
    st.info("후보함이 비어 있습니다. '셀러 찾기'에서 `후보 담기`를 누르면 여기에 나옵니다.")
    st.stop()

counts = Counter(x["status"] for x in ws.values())
st.write(" → ".join(f"{s} {counts[s]}명" for s in store.STATUSES[:-1]) + f" · 거절 {counts['거절']}명")
st.caption("표에서 바로 고치면 자동 저장됩니다. 상태를 바꾸면 그날 날짜가 기록됩니다. 결과는 캠페인이 끝난 뒤 넣으세요.")

ids = list(ws)
NUM = [("계약 단가", "contract"), ("결과 조회수", "views"), ("클릭 수", "clicks"), ("판매량", "sales")]
df = pd.DataFrame([{"채널": ws[i]["title"], "보낼 이메일": ws[i]["email"], "상태": ws[i]["status"], "상태 바꾼 날": ws[i]["status_date"],
                    **{c: ws[i][k] for c, k in NUM}} for i in ids]).astype({c: "Int64" for c, _ in NUM})
num = st.column_config.NumberColumn
edited = st.data_editor(df, key="pipeline", hide_index=True, width="stretch", num_rows="fixed",
                        disabled=["채널", "상태 바꾼 날"], column_config={
    "보낼 이메일": st.column_config.TextColumn(
        help="채널 설명에서 찾은 주소가 미리 들어 있습니다. 없으면 채널 정보 페이지에서 확인해 넣으세요."),
    "상태": st.column_config.SelectboxColumn(options=store.STATUSES, required=True),
    "계약 단가": num(min_value=0, step=10_000, format="localized", help="실제 계약한 금액(원)"),
    "결과 조회수": num(min_value=0, step=1, format="localized"),
    "클릭 수": num(min_value=0, step=1, format="localized"),
    "판매량": num(min_value=0, step=1, format="localized"),
})

changed = False
for i, row in zip(ids, edited.to_dict("records")):
    rec = ws[i]
    email = (row["보낼 이메일"] or "").strip() or None
    if email != rec["email"]:
        rec["email"] = email
        changed = True
    if row["상태"] != rec["status"]:
        rec["status"], rec["status_date"] = row["상태"], date.today().isoformat()
        changed = True
    for c, k in NUM:
        v = None if pd.isna(row[c]) else int(row[c])
        if v != rec[k]:
            rec[k] = v
            changed = True
if changed:
    store.save(ws)
    st.rerun()

# ── ③-4 결과 반영 (가중치 자동 보정) ─────────────────────────
st.divider()
st.subheader("결과 반영")
w, n, corr = S.calibrate(ws.values())
off = st.session_state.get("calib_off", False)
if corr is None:
    st.info(f"판매량과 계약 단가를 모두 넣은 캠페인이 {n}개입니다. {S.CALIB_MIN}개부터 가중치를 보정합니다. 지금은 기본값을 씁니다.")
else:
    st.write(f"현재 가중치: **{'기본값' if off else f'보정값 (캠페인 {n}개 반영)'}** — 셀러 찾기 랭킹에 바로 적용됩니다.")
    st.dataframe([{"항목": name, "보정값": w[k], "기본값": S.DEFAULT_WEIGHTS[k], "판매 성과와 순위 상관": corr[k]}
                  for k, name in [("react", "반응"), ("fit", "적합도"), ("buy", "구매신호")]],
                 hide_index=True, column_config={c: st.column_config.NumberColumn(format="%.2f")
                                                 for c in ["보정값", "기본값", "판매 성과와 순위 상관"]})
    st.caption(f"판매 성과 = 판매량 ÷ 계약 단가. 캠페인이 적을수록 기본값에 가깝게 섞습니다(캠페인 {n}개 → 보정 비중 {n / (n + S.CALIB_PRIOR):.0%}).")
    if off and st.button("보정값 다시 쓰기"):
        st.session_state.calib_off = False
        st.rerun()
    if not off and st.button("기본값으로 되돌리기"):
        st.session_state.calib_off = True
        st.rerun()

if (wpv := S.won_per_view(ws.values())) is not None:
    st.caption(f"참고: 실제 계약 단가는 평균 조회수 1회당 약 {wpv:.1f}원(중앙값)입니다. "
               f"지금 예상 단가는 {S.WON_PER_VIEW[0]}~{S.WON_PER_VIEW[1]}원 기준입니다(자동으로 바꾸지 않음).")
