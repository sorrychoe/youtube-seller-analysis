"""광고 셀러 추천기 (Streamlit, 여러 페이지). 실행: make web"""
import hmac
import os
from datetime import date

import streamlit as st

import store

st.set_page_config(page_title="광고 셀러 추천기", page_icon="🎬", layout="wide")

# ── 비밀번호 입구: 공개 저장소로 배포하므로 아무나 API 할당량을 쓰지 못하게 (APP_PASSWORD가 있을 때만) ──
_pw = os.environ.get("APP_PASSWORD", "")
if _pw and not st.session_state.get("authed"):
    st.title("광고 셀러 추천기")
    entered = st.text_input("비밀번호", type="password")
    if entered and hmac.compare_digest(entered.encode(), _pw.encode()):
        st.session_state.authed = True
        st.rerun()
    if entered:
        st.error("비밀번호가 맞지 않습니다.")
    st.stop()

# 작업 공간(후보함·진행)은 data/workspace.xlsx에서 한 번 읽고, 바뀔 때마다 store.save로 자동 저장
if "ws" not in st.session_state:
    st.session_state.ws = store.load()

pg = st.navigation([st.Page("pages/search.py", title="셀러 찾기", icon="🔎", default=True),
                    st.Page("pages/shortlist.py", title="후보함", icon="🧺"),
                    st.Page("pages/outreach.py", title="제안 메일", icon="✉️"),
                    st.Page("pages/pipeline.py", title="진행 관리", icon="📋")])

with st.sidebar:
    st.download_button("작업 파일 받기", store.to_bytes(st.session_state.ws),
                       file_name=f"작업파일_{date.today():%Y%m%d}.xlsx",
                       mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    st.caption("후보함·진행 상태는 자동 저장됩니다. 배포 앱은 재시작되면 지워지므로 작업 파일을 받아 두세요.")

pg.run()
