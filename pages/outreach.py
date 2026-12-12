"""③-5 제안 메일 일괄 발송: 후보 고르기 → 미리보기 → 확인 후 한 명씩 발송."""
import smtplib
from datetime import date

import streamlit as st

import mail
import store

st.title("제안 메일")
ws = st.session_state.ws
if report := st.session_state.pop("sent_report", None):
    sent = [t for t, e in report if e is None]
    st.success(f"{len(sent)}명에게 보냈습니다. 상태를 '제안 발송'으로 바꿨습니다.")
    for t, e in report:
        if e:
            st.error(f"{t}: 보내지 못함 ({e})")

if not mail.configured():
    st.warning("보내는 Gmail 계정이 설정되지 않았습니다. Secrets(로컬은 .env)에 `SMTP_USER`(Gmail 주소)와 "
               "`SMTP_PASSWORD`(Gmail 앱 비밀번호)를 넣으세요. 설정 전에도 미리보기는 볼 수 있습니다.")

# 보내는 사람 정보: 메일 틀의 {회사명}·{담당자}·{연락처}·{일정}을 채운다 (앱을 다시 열면 다시 입력)
sender = st.session_state.setdefault("sender", {})
with st.form("sender_form"):
    st.markdown("**보내는 사람 정보**")
    cols = st.columns(4)
    hints = {"회사명": "예) 독도수산", "담당자": "예) 김영업 팀장", "연락처": "예) 010-0000-0000 / sales@…",
             "일정": "예) 1월 중 업로드"}
    vals = {k: c.text_input(k, value=sender.get(k, ""), placeholder=hints[k])
            for k, c in zip(mail.SENDER_FIELDS, cols)}
    if st.form_submit_button("저장"):
        sender.update({k: v.strip() for k, v in vals.items()})
        st.rerun()

# 보낼 수 있는 후보: 아직 연락 안 한(미연락) 후보 중 주소가 맞는 사람. 보낸 뒤엔 '제안 발송'으로 바뀌어 다시 안 보낸다.
todo = [x for x in ws.values() if x["status"] == "미연락"]
ok = [x for x in todo if mail.valid(x["email"])]
no_addr = [x["title"] for x in todo if not mail.valid(x["email"])]
st.markdown(f"**보낼 후보** — 미연락 {len(todo)}명 중 이메일 있는 {len(ok)}명")
if no_addr:
    st.caption("이메일이 없거나 형식이 틀려 제외: " + ", ".join(no_addr) + " → '진행 관리'에서 '보낼 이메일'을 넣으세요.")
if not ok:
    st.info("보낼 후보가 없습니다. '셀러 찾기'에서 후보를 담고, '진행 관리'에서 이메일을 확인하세요.")
    st.stop()

names = {x["id"]: f"{x['title']} <{x['email']}>" for x in ok}
picked = st.multiselect("보낼 후보 (기본: 전부)", list(names), default=list(names)[:mail.MAX_PER_SEND],
                        format_func=names.get, max_selections=mail.MAX_PER_SEND)
missing = [k for k in mail.SENDER_FIELDS if not sender.get(k)]
if missing:
    st.warning(f"보내는 사람 정보({', '.join(missing)})가 비어 있어 메일에 [{missing[0]}]처럼 남습니다. 위에서 채워 주세요.")

msgs = [(ws[i]["email"], *mail.render(mail.fields(ws[i], sender))) for i in picked]
for i, (to, subject, body) in zip(picked, msgs):
    with st.expander(f"미리보기 — {ws[i]['title']} <{to}>"):
        st.markdown(f"**제목:** {subject}")
        st.text(body)

st.caption("받는 사람끼리 주소가 보이지 않도록 한 명씩 따로 보냅니다. 보낸 메일은 Gmail '보낸편지함'에 남습니다.")
agree = st.checkbox(f"미리보기를 확인했고, {len(picked)}명에게 보내겠습니다.", disabled=not picked)
if st.button(f"{len(picked)}명에게 발송", type="primary", disabled=not (agree and picked and mail.configured())):
    bar = st.progress(0.0, text="보내는 중…")
    try:
        errors = mail.send_all(msgs, from_name=sender.get("담당자", ""),
                               progress=lambda i, n: bar.progress(i / n, text=f"보내는 중… {i}/{n}"))
    except smtplib.SMTPAuthenticationError:
        st.error("Gmail 로그인에 실패했습니다. SMTP_USER와 앱 비밀번호(일반 비밀번호 아님)를 확인하세요. 아무것도 보내지 않았습니다.")
        st.stop()
    except (smtplib.SMTPException, OSError) as e:
        st.error(f"메일 서버에 연결하지 못했습니다({type(e).__name__}). 아무것도 보내지 않았습니다.")
        st.stop()
    today = date.today().isoformat()
    for i, err in zip(picked, errors):
        if err is None:
            ws[i]["status"], ws[i]["status_date"] = "제안 발송", today
    store.save(ws)
    st.session_state.sent_report = [(ws[i]["title"], err) for i, err in zip(picked, errors)]
    st.rerun()
