"""제안 메일: 틀 채우기 + 메일 일괄 발송 (CLAUDE.md §6 ③-5). 네이버 웍스·Gmail·직접 입력(SMTP).

메일 서비스·SMTP 서버·계정(메일 주소·비밀번호)은 발송할 때 화면에서만 받는다. .env·Secrets·파일에 저장하지 않는다:
저장해 두면 앱 주소를 아는 사람이 회사 메일 계정으로 메일을 보낼 수 있기 때문이다(2026-12-13 결정).
"""
import mimetypes
import re
import smtplib
import ssl
import time
from email.message import EmailMessage
from email.utils import formataddr

import detect
import youtube as Y
from scoring import won

TEMPLATE = Y.ROOT / "templates" / "proposal.txt"          # 기본 틀 (저장소에 있음)
MY_TEMPLATE = Y.ROOT / "data" / "proposal.txt"            # 화면에서 고쳐 저장한 틀 (커밋 안 됨)
# 메일 서비스 → (SMTP 서버, 포트, 비밀번호 안내). '직접 입력'은 화면에서 서버·포트를 받는다
PROVIDERS = {
    "네이버 웍스": ("smtp.worksmobile.com", 465, "네이버 웍스 '환경설정 > 보안 > 외부 앱 비밀번호'에서 만든 비밀번호"),
    "Gmail": ("smtp.gmail.com", 465, "Google 계정 '보안 > 2단계 인증 > 앱 비밀번호'에서 만든 16자리 (일반 비밀번호 아님)"),
    "직접 입력": (None, 465, "메일 서비스의 SMTP 비밀번호(외부 앱 비밀번호)"),
}
MAX_PER_SEND = 50             # 한 번에 보내는 최대 수
SEND_GAP_SEC = 2              # 메일 사이 간격 (한꺼번에 몰아 보내면 스팸으로 막힐 수 있음)
SENDER_FIELDS = ["회사명", "담당자", "연락처", "일정"]
MAX_ATTACH_MB = 10            # 첨부(사진·명함) 합계 한도. 받는 쪽 서버가 큰 메일을 거부할 수 있음
FIELD_RE = re.compile(r"\{(\w+)\}")


def fields(rec, sender):
    """후보 기록 + 보내는 사람 정보 → 틀 채울 값."""
    return {**{k: v for k, v in sender.items() if v}, "채널명": rec["title"], "상품": rec["keyword"] or "상품명",
            "형식": rec["fmt"], "관련영상": rec.get("hit_title") or rec["keyword"] or "[관련 영상]",
            "평균조회수": f"{rec['median_views']:,.0f}" if rec["median_views"] else "-",
            "단가하한": won(rec["price_low"] or 0), "단가상한": won(rec["price_high"] or 0)}


def template():
    """지금 쓰는 틀: 화면에서 저장한 틀이 있으면 그것, 없으면 기본 틀."""
    return (MY_TEMPLATE if MY_TEMPLATE.exists() else TEMPLATE).read_text()


def save_template(text):
    """화면에서 고친 틀 저장. None이면 지우고 기본 틀로 되돌린다."""
    if text is None:
        MY_TEMPLATE.unlink(missing_ok=True)
    else:
        MY_TEMPLATE.parent.mkdir(exist_ok=True)
        MY_TEMPLATE.write_text(text)


def render(values, tpl=None):
    """틀 채우기 → (제목, 본문). 틀의 첫 줄이 '제목: …'. {칸}만 바꾸고, 모르는 칸·안 채운 칸은 [칸]으로 남긴다.

    str.format을 쓰지 않는다: 사용자가 고친 틀의 짝 없는 중괄호에서 오류가 나지 않게."""
    text = FIELD_RE.sub(lambda m: str(values.get(m[1]) or f"[{m[1]}]"), tpl if tpl is not None else template())
    first, _, body = text.strip().partition("\n")
    return first.removeprefix("제목:").strip(), body.strip() + "\n"


def attachment(name, data):
    """업로드 파일 → (파일 이름, 내용, MIME 형식)."""
    return name, data, mimetypes.guess_type(name)[0] or "application/octet-stream"


def valid(addr):
    return bool(addr) and detect.EMAIL_RE.fullmatch(addr) is not None


def send_all(msgs, user, password, host, port=465, from_name="", attachments=(), progress=lambda i, n: None):
    """[(받는 주소, 제목, 본문)] → SMTP 서버(host:port)에 계정(user·password)으로 로그인해 한 명씩 따로 보낸다.

    attachments = [(파일 이름, 내용, MIME)] — 모든 메일에 똑같이 붙인다(사진·명함).
    465는 처음부터 SSL, 그 밖의 포트(587 등)는 STARTTLS로 암호화한다. 암호화 없이 보내지는 않는다.

    반환: 주소별 오류(성공은 None). 연결·로그인 실패는 그대로 던진다(이때는 아무것도 안 보냄).
    비밀번호는 이 함수 안에서만 쓰고 어디에도 남기지 않는다.
    """
    errors = []
    ctx = ssl.create_default_context()
    conn = smtplib.SMTP_SSL(host, port, context=ctx, timeout=30) if port == 465 else smtplib.SMTP(host, port, timeout=30)
    with conn as s:
        if port != 465:
            s.starttls(context=ctx)
        s.login(user, password)
        for i, (to, subject, body) in enumerate(msgs, 1):
            m = EmailMessage()
            m["From"], m["To"], m["Subject"] = formataddr((from_name, user)), to, subject
            m.set_content(body)
            for name, data, mime in attachments:
                m.add_attachment(data, *mime.split("/", 1), filename=name)
            try:
                s.send_message(m)
                errors.append(None)
            except (smtplib.SMTPException, OSError) as e:   # 한 통 실패(끊김 포함)는 기록하고 계속
                errors.append(f"{type(e).__name__}: {e}")
            progress(i, len(msgs))
            if i < len(msgs):
                time.sleep(SEND_GAP_SEC)
    return errors
