"""③-5 제안 메일 일괄 발송: 받는 사람(후보함 또는 명단 파일) → 미리보기 → 확인 후 한 명씩 발송."""
import csv
import io
from datetime import date

import streamlit as st

import mail
import store

st.title("제안 메일")
# 나에게 테스트 발송에서 후보가 없을 때 쓰는 예시 셀러
TEST_REC = {"title": "테스트 채널", "price_low": 150_000, "price_high": 300_000}
ws = st.session_state.ws
if test_report := st.session_state.pop("test_report", None):
    to, err = test_report
    if err:
        st.error(f"테스트 메일을 보내지 못했습니다: {err}")
    else:
        st.success(f"테스트 메일을 {to}(으)로 보냈습니다. 받은메일함(없으면 스팸함)을 확인하세요. 후보 상태는 그대로입니다.")
if report := st.session_state.pop("sent_report", None):
    rows, from_ws, sent_lines = report           # rows = [(이름, 이메일, 오류 또는 None)], sent_lines = 보낸 줄 수(명단 파일)
    sent = [r for r in rows if r[2] is None]
    st.success((f"{len(sent)}명에게 보냈습니다. " if from_ws else
                f"{sent_lines}줄에 보냈습니다(메일 {len(sent)}통). ") + ("상태를 '제안 발송'으로 바꿨습니다." if from_ws else
               "아래 '대량 메일 발송 여부를 넣은 명단 받기'로 올린 파일에 결과 열을 붙여 받으세요. "
               "그 파일을 다시 올리면 보낸 사람은 빠집니다."))
    for name, to, e in rows:
        if e:
            st.error(f"{name} <{to}>: 보내지 못함 ({e})")
    buf = io.StringIO()
    csv.writer(buf).writerows([("이름", "이메일", "결과", "보낸 날")] +
                              [(n, to, "보냄" if e is None else f"실패: {e}", date.today().isoformat()) for n, to, e in rows])
    st.download_button("발송 결과 받기 (CSV)", buf.getvalue().encode("utf-8-sig"), f"발송결과_{date.today()}.csv", "text/csv")

# 메일 틀: 모든 후보에게 같이 쓰는 틀. 저장하면 data/proposal.txt에 남는다(배포 앱은 재시작하면 기본 틀로 돌아감)
with st.expander("메일 틀 고치기 — 회사명·상품·담당자·연락처는 여기에 직접 쓰세요", expanded="[회사명]" in mail.template()):
    with st.form("tpl_form"):
        tpl = st.text_area("메일 틀 (첫 줄은 '제목: …')", value=mail.template(), height=420)
        st.caption("셀러마다 자동으로 채워지는 칸은 {채널명}(채널 이름)과 {가격}(예상 단가 범위, 예: 15만원 ~ 30만원) 두 개뿐입니다. "
                   "[회사명]처럼 대괄호로 된 곳은 직접 바꿔 쓰세요.  \n"
                   "이미지 자리: `{사진}` 올린 사진 전부(번호로 쓴 것 빼고) · `{사진1}` `{사진2}` … 그 사진 한 장 · `{명함}` 명함. "
                   "자리를 안 정한 이미지는 메일 맨 아래에 붙습니다.")
        t1, t2 = st.columns([1, 4])
        if t1.form_submit_button("틀 저장", type="primary"):
            mail.save_template(tpl.replace("\r\n", "\n"))
            st.rerun()
        if t2.form_submit_button("기본 틀로 되돌리기"):
            mail.save_template(None)
            st.rerun()
    if "[회사명]" in mail.template():
        st.warning("틀에 아직 [회사명] 같은 빈 칸이 있습니다. 위 틀에서 직접 바꿔 쓰고 '틀 저장'을 누르세요.")
    if not mail.template().lstrip().startswith("제목:"):
        st.warning("틀 첫 줄이 '제목:'으로 시작하지 않아 첫 줄 전체가 제목이 됩니다.")

# 받는 사람: 후보함(유튜브에서 찾은 셀러) 또는 명단 파일(그립·틱톡 등 다른 플랫폼 셀러)
# targets = {키: (이름, 이메일, 틀 값 {채널명, 가격})}
FROM_WS, FROM_FILE = "후보함 후보", "명단 파일 올리기 (다른 플랫폼 셀러)"
src = st.radio("받는 사람", [FROM_WS, FROM_FILE], horizontal=True)
if src == FROM_WS:
    # 아직 연락 안 한(미연락) 후보 중 주소가 맞는 사람. 보낸 뒤엔 '제안 발송'으로 바뀌어 다시 안 보낸다.
    todo = [x for x in ws.values() if x["status"] == "미연락"]
    ok = [x for x in todo if mail.valid(x["email"])]
    no_addr = [x["title"] for x in todo if not mail.valid(x["email"])]
    st.markdown(f"**보낼 후보** — 미연락 {len(todo)}명 중 이메일 있는 {len(ok)}명")
    if no_addr:
        st.caption("이메일이 없거나 형식이 틀려 제외: " + ", ".join(no_addr) + " → '진행 관리'에서 '보낼 이메일'을 넣으세요.")
    if not ok:
        st.info("보낼 후보가 없습니다. '셀러 찾기'에서 후보를 담고, '진행 관리'에서 이메일을 확인하세요. "
                "아래 `나에게 테스트 발송`으로 메일 설정은 미리 확인할 수 있습니다.")
    targets = {x["id"]: (x["title"], x["email"], mail.fields(x)) for x in ok}
    lines = {}
else:
    # 명단 파일: 줄마다 이메일 하나. 후보함에는 넣지 않는다. 결과는 올린 파일에 '대량 메일 발송' 열만 붙여 돌려준다
    up = st.file_uploader("셀러 명단 (엑셀·CSV·텍스트)", type=["xlsx", "csv", "txt"],
                          help="줄마다 이메일 하나(엑셀은 첫 시트). 열 이름에 '이름'(채널·셀러·닉네임)·'가격'(단가·금액)이 있으면 "
                               "{채널명}·{가격}에 씁니다. '진행 상태' 열이 있으면 '후보'인 사람에게만, '우선순위'·'플랫폼' "
                               "열이 있으면 골라서 보낼 수 있습니다. 열 순서는 상관없습니다.")
    sent_list = st.session_state.setdefault("list_sent", {})
    lines = {}   # 받는 주소 → 명단의 줄 수 (같은 사람의 다른 플랫폼 줄 포함). 화면의 숫자는 줄 기준(2026-12-19)   # 이메일(소문자) → '발송 날짜' 또는 '실패: 사유' (이번 세션)
    targets = {}
    if not up:
        st.info("명단 파일을 올리세요. 예) 첫 줄에 `이름 | 이메일 | 가격`, 다음 줄부터 셀러 한 명씩. "
                "이름이 없으면 이메일 @ 앞부분을 씁니다.")
    else:
        try:
            people, no_email = mail.read_list(mail.read_rows(up.name, up.getvalue(), first_sheet=True))
        except ValueError as e:
            st.error(str(e))
            people, no_email = [], []
        # 발송 여부: 이번 세션 결과 → 예전 결과 파일의 칸 → 미발송. '발송'으로 시작하면 보낸 사람(다시 안 보냄)
        result = {n: sent_list.get(x["email"].lower()) or x["bulk"] or mail.NOT_SENT
                  for x in people for n in [x["row"], *(o["row"] for o in x["same_rows"])]}   # 거르기 전 전원 + 같은 주소의 다른 줄(결과 파일용)
        # 우선순위·플랫폼 열이 있으면 골라서 보낼 수 있게 (예: 1차 섭외 = 우선순위 A)
        f1, f2 = st.columns(2)
        for col, key, label in ((f1, "priority", "우선순위"), (f2, "platform", "플랫폼")):
            if opts := sorted({x[key] for x in people} - {""}):
                keep = col.multiselect(label, opts, default=opts, key=f"list_{key}")
                # 같은 사람의 줄 중 하나라도 맞으면 남긴다(첫 줄이 틱톡이어도 유튜브 줄이 있으면 '유튜브'에 잡힘)
                people = [x for x in people if any(v in keep or not v for v in [x[key], *(o[key] for o in x["same_rows"])])]
        done = [x for x in people if result[x["row"]].startswith("발송")]
        closed = [x for x in people if x["status"] not in mail.OPEN_STATUSES and x not in done]
        targets = {x["email"].lower(): (x["title"], x["email"], {"채널명": x["title"], "가격": x["price"]})
                   for x in people if x not in done and x not in closed}
        lines = {x["email"].lower(): 1 + len(x["same_rows"]) for x in people}
        nl = lambda xs: sum(1 + len(x["same_rows"]) for x in xs)
        n_rows, merged = nl(people), nl(people) - len(people)
        st.markdown(f"**명단** — 이메일 있는 셀러 {n_rows}줄 · 보낼 {sum(lines[k] for k in targets)}줄"
                    + (f" · 이미 보낸 {nl(done)}줄 제외" if done else "")
                    + (f" · 진행 상태가 '후보'가 아닌 {nl(closed)}줄 제외" if closed else ""))
        if merged:
            st.caption(f"메일은 {len(people)}통입니다: 같은 이메일을 쓰는 {merged}줄은 같은 사람의 다른 플랫폼 계정이라 "
                       "한 통으로 보내고, 결과는 그 줄마다 적습니다.")
        if no_email:
            with st.expander(f"이메일이 없어 뺀 셀러 {len(no_email)}줄 — 인스타 DM·쪽지 등으로 따로 연락"):
                st.write(", ".join(no_email))
        if people and all(x["price"] is None for x in people) and "{가격}" in mail.template():
            st.warning("명단에 가격 열이 없어 메일의 {가격} 자리가 [가격]으로 남습니다. 파일에 '가격' 열을 넣거나 틀에서 {가격}을 지우세요.")
        with st.expander(f"명단 보기 ({n_rows}줄)"):
            st.dataframe([{"행": o["row"], "이름": o["title"] or x["title"], "플랫폼": o["platform"], "우선순위": o["priority"],
                           "이메일": x["email"], "묶음": "" if o is x else f"{x['row']}행과 같은 메일 (한 통)",
                           "가격": x["price"] or "", "진행 상태": x["status"], mail.BULK_HEAD: result[o["row"]]}
                          for x in people for o in [x, *x["same_rows"]]], hide_index=True)
        # 결과물 = 올린 파일 그대로 + '대량 메일 발송' 열 (우선순위·플랫폼으로 거른 사람만 적는다)
        if people:
            xlsx = up.name.lower().endswith(".xlsx")
            st.download_button(f"대량 메일 발송 여부를 넣은 명단 받기 (보냄 {nl(done)}줄)",
                               mail.with_bulk_column(up.name, up.getvalue(), result), up.name,
                               "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet" if xlsx else "text/csv",
                               help=f"올린 파일과 같은 파일에 '{mail.BULK_HEAD}' 열만 덧붙입니다(다른 열·서식은 그대로). "
                                    "값: 발송 (날짜) / 실패: 사유 / 미발송. 이 파일을 다음에 올리면 보낸 사람은 빠집니다.")

names = {k: f"{n} <{e}>" + (f" · {lines[k]}줄 묶음" if lines.get(k, 1) > 1 else "") for k, (n, e, _) in targets.items()}
# 받는 사람 목록이 바뀌면(다른 파일, 보낸 뒤) 고른 목록도 새로: 앞에서부터 50명
picked = [] if not targets else st.multiselect(
    "보낼 셀러 (기본: 앞에서부터 메일 최대 50통)", list(names), default=list(names)[:mail.MAX_PER_SEND], format_func=names.get,
    max_selections=mail.MAX_PER_SEND, key=f"pick_{src}_{hash(tuple(names))}")
if len(targets) > mail.MAX_PER_SEND:
    st.caption(f"한 번에 메일 {mail.MAX_PER_SEND}통까지 보냅니다. 보낸 셀러는 목록에서 빠지니, 발송 후 다시 눌러 다음 {mail.MAX_PER_SEND}통을 보내세요.")
picked_lines = sum(lines.get(k, 1) for k in picked)
who = (f"{len(picked)}명" if src == FROM_WS else
       f"{picked_lines}줄" + (f"(메일 {len(picked)}통)" if picked_lines != len(picked) else ""))

# 사진·명함: 틀의 {사진}·{사진N}·{명함} 자리에 보이게 넣는다(자리 없으면 맨 아래, PDF 명함은 첨부 파일).
# 파일(PDF·PPT 등 제안서): 본문에 넣지 않고 첨부 파일로. 이번 화면에서만 쓰고 저장하지 않는다(앱을 다시 열면 다시 올림)
a1, a2, a3 = st.columns(3)
photos = a1.file_uploader("사진 첨부 (여러 장)", type=["jpg", "jpeg", "png", "gif", "webp"], accept_multiple_files=True,
                          help="올린 순서대로 {사진1}, {사진2} … 입니다. 틀의 {사진} 자리에 들어갑니다.")
card = a2.file_uploader("명함 첨부", type=["jpg", "jpeg", "png", "pdf"], help="틀의 {명함} 자리에 들어갑니다. PDF는 첨부 파일로 갑니다.")
docs = a3.file_uploader("파일 첨부 (PDF·PPT 등, 여러 개)", type=mail.DOC_TYPES, accept_multiple_files=True,
                        help="제안서·소개서 등. 본문에 넣지 않고 첨부 파일로 보냅니다(모든 메일에 똑같이).")
files = ([mail.attachment(f.name, f.getvalue()) for f in photos]
         + ([mail.attachment(card.name, card.getvalue(), "명함")] if card else [])
         + [mail.attachment(f.name, f.getvalue(), "파일") for f in docs])
if photos:
    a1.caption(" · ".join(f"{{사진{n}}} {f.name}" for n, f in enumerate(photos, 1)))
too_big = sum(len(a[1]) for a in files) > mail.MAX_ATTACH_MB * 1024 * 1024
if too_big:
    st.error(f"첨부 파일 합계가 {mail.MAX_ATTACH_MB}MB를 넘습니다. 사진·파일을 줄이거나 크기를 낮춰 주세요(PPT는 PDF로 바꾸면 작아집니다).")

# 미리보기 = 셀러별 초안. 여기서 고친 내용이 그대로 나간다(틀을 바꾸면 다시 채워짐)
msgs = []
for i in picked:
    name, to, vals = targets[i]
    subject, body = mail.render(vals)
    sig = hash((subject, body))                 # 틀이 바뀌면 고친 내용 대신 새로 채운 초안을 보여준다
    with st.expander(f"미리보기·고치기 — {name} <{to}>"):
        subject = st.text_input("제목", value=subject, key=f"subj_{i}_{sig}")
        body = st.text_area("본문 ({사진}·{사진1}·{명함}을 옮기면 이미지 자리가 바뀝니다)", value=body, height=360,
                            key=f"body_{i}_{sig}")
        if files:   # 받는 사람에게 보이는 모습: 글과 이미지를 메일과 같은 순서로
            st.markdown("**받는 사람에게 보이는 모습**")
            with st.container(border=True):
                for t, x in mail.layout(body, files):
                    if t == "text":
                        st.text(x)
                        continue
                    try:
                        st.image(x[1], caption=x[0], width=300)
                    except OSError:   # 깨진 이미지: 미리보기만 못 하고 메일에는 그대로 넣는다
                        st.caption(f"🖼 {x[0]} (미리보기를 할 수 없는 이미지)")
            for n, _, mime, role in files:
                if role == "파일" or not mime.startswith("image/"):
                    st.caption(f"📎 첨부 파일: {n}")
    msgs.append((to, subject, body))

# 메일 서비스·SMTP·계정: 발송할 때마다 화면에서 입력. 세션·파일·.env·Secrets 어디에도 저장하지 않는다
provider = st.radio("메일 서비스", list(mail.PROVIDERS), horizontal=True)
host, port, pw_help = mail.PROVIDERS[provider]
with st.form("send_form", clear_on_submit=True):
    st.markdown(f"**{provider} 메일로 보내기**")
    if host is None:
        h1, h2 = st.columns([3, 1])
        host = h1.text_input("SMTP 서버", placeholder="예) smtp.회사메일.com").strip()
        port = int(h2.number_input("포트", min_value=1, max_value=65535, value=465, help="465 = SSL, 587 = STARTTLS"))
    else:
        st.caption(f"SMTP 서버: {host}:{port}")
    f1, f2 = st.columns(2)
    user = f1.text_input("보내는 메일 주소", placeholder="name@회사도메인")
    password = f2.text_input("비밀번호", type="password", key="send_pw", help=pw_help + ". 저장하지 않습니다.")
    agree = st.checkbox(f"미리보기를 확인했고, {who}에게 보내겠습니다.")
    st.caption("받는 사람끼리 주소가 보이지 않도록 한 명씩 따로 보냅니다. 보낸 메일은 그 계정의 보낸메일함에 남습니다. "
               "SMTP·메일 주소·비밀번호는 이번 발송에만 쓰고 저장하지 않습니다.")
    b1, b2 = st.columns([1, 3])
    send = b1.form_submit_button(f"{who}에게 발송", type="primary", disabled=not picked or too_big)
    test = b2.form_submit_button("나에게 테스트 발송", disabled=too_big,
                                 help="보내는 메일 주소로 제안 메일 1통을 보내 설정·내용을 확인합니다. 후보 상태는 바뀌지 않습니다.")
if send or test:
    del st.session_state["send_pw"]   # 비밀번호는 지역 변수로만 쓰고, 입력칸 값은 세션에서 바로 지운다
    user = user.strip()
    password = mail.clean_password(password, host)
    if send and not agree:
        st.warning("미리보기 확인에 체크해 주세요.")
        st.stop()
    if not mail.valid(user) or not password or not host:
        st.warning("SMTP 서버, 보내는 메일 주소, 비밀번호를 넣어 주세요.")
        st.stop()
    # ponytail: 비밀번호는 이 실행 동안만 메모리에 있다. 서버 메모리까지 지우는 건 파이썬에서 보장할 수 없다
    if test:   # 나에게 테스트: 첫 번째 후보의 메일(후보가 없으면 예시)을 보내는 주소로 1통
        _, subject, body = msgs[0] if msgs else ("", *mail.render(mail.fields(TEST_REC)))
        msgs = [(user, f"[테스트] {subject}", body)]
    bar = st.progress(0.0, text="보내는 중…")
    try:
        errors = mail.send_all(msgs, user, password, host, port, attachments=files,
                               progress=lambda i, n: bar.progress(i / n, text=f"보내는 중… {i}/{n}"))
    except mail.LoginError as e:
        domain = user.rpartition("@")[2].lower()
        if provider == "Gmail" and domain not in ("gmail.com", "googlemail.com"):
            st.warning(f"'Gmail'을 골랐는데 주소가 @{domain}입니다. 회사(네이버 웍스) 메일이면 위에서 '네이버 웍스'를 고르세요. "
                       "Gmail은 주소·비밀번호가 맞지 않으면 오류 없이 연결을 끊습니다.")
        elif provider == "네이버 웍스" and domain in ("gmail.com", "naver.com"):
            st.warning(f"'네이버 웍스'를 골랐는데 주소가 @{domain}입니다. 그 메일 서비스를 고르세요.")
        st.error(f"{provider} 로그인이 거부됐습니다 ({e}). 아무것도 보내지 않았습니다.\n\n"
                 f"1. 메일 서비스가 주소와 맞는지: 회사 네이버 웍스 주소면 '네이버 웍스', @gmail.com이면 'Gmail'\n"
                 f"2. 비밀번호는 로그인 비밀번호가 아니라 {pw_help}\n"
                 "3. 외부 메일 프로그램(SMTP) 사용이 켜져 있는지 — 꺼져 있으면 관리자에게 요청")
        st.stop()
    except mail.ConnectError as e:
        st.error(f"메일 서버에 접속하지 못했습니다 ({e}). SMTP 서버·포트(465 SSL / 587 STARTTLS)와 인터넷 연결을 "
                 "확인하세요. 아무것도 보내지 않았습니다.")
        st.stop()
    finally:
        password = None
    if test:
        st.session_state.test_report = (user, errors[0])
        st.rerun()
    if src == FROM_WS:
        today = date.today().isoformat()
        for i, err in zip(picked, errors):
            if err is None:
                ws[i]["status"], ws[i]["status_date"] = "제안 발송", today
        store.save(ws)
    else:   # 명단 파일: 결과를 기억해 결과 파일의 '대량 메일 발송' 열에 적고, 보낸 사람은 다시 안 보낸다
        today = date.today().isoformat()
        sent_list.update({i: f"발송 ({today})" if err is None else f"실패: {err}" for i, err in zip(picked, errors)})
    st.session_state.sent_report = ([(targets[i][0], targets[i][1], err) for i, err in zip(picked, errors)], src == FROM_WS,
                                     sum(lines.get(i, 1) for i, err in zip(picked, errors) if err is None))
    st.rerun()
