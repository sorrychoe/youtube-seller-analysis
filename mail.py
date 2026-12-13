"""제안 메일: 틀 채우기 + 메일 일괄 발송 (CLAUDE.md §6 ③-5). 네이버 웍스·Gmail·직접 입력(SMTP).

메일 서비스·SMTP 서버·계정(메일 주소·비밀번호)은 발송할 때 화면에서만 받는다. .env·Secrets·파일에 저장하지 않는다:
저장해 두면 앱 주소를 아는 사람이 회사 메일 계정으로 메일을 보낼 수 있기 때문이다(2026-12-13 결정).
"""
import html
import mimetypes
import re
import smtplib
import ssl
import time
from email.message import EmailMessage
from email.utils import formataddr, make_msgid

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
FIELDS = ("채널명", "가격")      # 틀에서 셀러마다 바뀌는 칸. 회사명·상품 등은 틀에 직접 쓴다
MAX_ATTACH_MB = 10            # 첨부(사진·명함) 합계 한도. 받는 쪽 서버가 큰 메일을 거부할 수 있음
FIELD_RE = re.compile(r"\{(\w+)\}")


def fields(rec):
    """후보 기록 → 틀 채울 값: 채널명, 가격(예상 단가 범위)."""
    return {"채널명": rec["title"], "가격": f"{won(rec['price_low'] or 0)} ~ {won(rec['price_high'] or 0)}"}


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
    """틀 채우기 → (제목, 본문). 틀의 첫 줄이 '제목: …'. {채널명}·{가격}만 바꾸고, 모르는 {칸}은 [칸]으로 남긴다.

    str.format을 쓰지 않는다: 사용자가 고친 틀의 짝 없는 중괄호에서 오류가 나지 않게."""
    text = FIELD_RE.sub(lambda m: str(values.get(m[1]) or f"[{m[1]}]"), tpl if tpl is not None else template())
    first, _, body = text.strip().partition("\n")
    return first.removeprefix("제목:").strip(), body.strip() + "\n"


def attachment(name, data):
    """업로드 파일 → (파일 이름, 내용, MIME 형식)."""
    return name, data, mimetypes.guess_type(name)[0] or "application/octet-stream"


def valid(addr):
    return bool(addr) and detect.EMAIL_RE.fullmatch(addr) is not None


def message(user, from_name, to, subject, body, attachments=()):
    """메일 한 통. 이미지(사진·명함)는 본문 아래에 순서대로 보이게 넣고(HTML + cid), 그 밖의 파일(PDF 명함)은 첨부.

    HTML을 못 보는 메일 프로그램을 위해 글자 본문도 함께 넣는다."""
    m = EmailMessage()
    m["From"], m["To"], m["Subject"] = formataddr((from_name, user)), to, subject
    m.set_content(body)
    images = [a for a in attachments if a[2].startswith("image/")]
    if images:
        cids = [make_msgid() for _ in images]
        m.add_alternative(
            f'<div style="white-space:pre-wrap;font-family:sans-serif">{html.escape(body)}</div>'
            + "".join(f'<p><img src="cid:{c[1:-1]}" alt="{html.escape(n)}" style="max-width:600px;height:auto"></p>'
                      for c, (n, _, _) in zip(cids, images)), subtype="html")
        page = m.get_payload()[1]
        for c, (name, data, mime) in zip(cids, images):
            page.add_related(data, *mime.split("/", 1), cid=c, filename=name, disposition="inline")
    for name, data, mime in attachments:
        if not mime.startswith("image/"):
            m.add_attachment(data, *mime.split("/", 1), filename=name)
    return m


class LoginError(Exception):
    """로그인 거부: 주소·비밀번호·메일 서비스가 안 맞음. Gmail은 거부할 때 오류 없이 연결을 끊는다(SMTPServerDisconnected)."""


class ConnectError(Exception):
    """메일 서버에 접속하거나 암호화하지 못함."""


def _reason(e):
    if isinstance(e, smtplib.SMTPResponseException):
        return f"{e.smtp_code} {e.smtp_error.decode(errors='replace') if isinstance(e.smtp_error, bytes) else e.smtp_error}"
    return f"{type(e).__name__}: {e}"


def clean_password(password, host):
    """붙여넣은 앱 비밀번호 정리: 앞뒤 공백 제거, Gmail 앱 비밀번호는 'abcd efgh …'처럼 보이므로 사이 공백도 뺀다."""
    password = password.strip()
    return password.replace(" ", "") if host == PROVIDERS["Gmail"][0] else password


def _connect(user, password, host, port):
    """접속 → 암호화 → 로그인. 단계별로 LoginError·ConnectError를 던진다(오류 문구에 비밀번호는 없다)."""
    ctx = ssl.create_default_context()
    try:
        s = smtplib.SMTP_SSL(host, port, context=ctx, timeout=30) if port == 465 else smtplib.SMTP(host, port, timeout=30)
        if port != 465:
            s.starttls(context=ctx)
    except (smtplib.SMTPException, OSError) as e:
        raise ConnectError(f"{host}:{port} — {_reason(e)}") from None
    try:
        s.login(user, password)
    except UnicodeEncodeError:   # smtplib는 비밀번호를 ASCII로만 보낸다
        s.close()
        raise LoginError("비밀번호에 한글 등 영문·숫자·기호가 아닌 글자가 있습니다 (한/영 키 확인)") from None
    except (smtplib.SMTPException, OSError) as e:
        s.close()
        raise LoginError(_reason(e)) from None
    return s


def _close(s):
    try:
        s.quit()
    except (smtplib.SMTPException, OSError):
        s.close()


def send_all(msgs, user, password, host, port=465, from_name="", attachments=(), progress=lambda i, n: None):
    """[(받는 주소, 제목, 본문)] → SMTP 서버(host:port)에 계정(user·password)으로 로그인해 한 명씩 따로 보낸다.

    attachments = [(파일 이름, 내용, MIME)] — 모든 메일에 똑같이 넣는다. 이미지는 본문 안, PDF는 첨부(message 참고).
    465는 처음부터 SSL, 그 밖의 포트(587 등)는 STARTTLS로 암호화한다. 암호화 없이 보내지는 않는다.

    반환: 주소별 오류(성공은 None). 처음 접속·로그인 실패는 ConnectError·LoginError로 던진다(이때는 아무것도 안 보냄).
    보내는 도중 서버가 연결을 끊으면 다시 접속해 그 메일부터 한 번 더 보낸다.
    비밀번호는 이 함수 안에서만 쓰고 어디에도 남기지 않는다.
    """
    errors = []
    s = _connect(user, password, host, port)
    try:
        for i, (to, subject, body) in enumerate(msgs, 1):
            m = message(user, from_name, to, subject, body, attachments)
            err = None
            for retry in (False, True):
                try:
                    s.send_message(m)
                    err = None
                    break
                except smtplib.SMTPServerDisconnected as e:   # 서버가 중간에 끊음 → 다시 접속해서 이 메일부터
                    err = f"연결이 끊김 ({e})"
                    if retry:
                        break
                    try:
                        s = _connect(user, password, host, port)
                    except (LoginError, ConnectError) as e2:
                        err = f"다시 접속하지 못함 ({e2})"
                        break
                except (smtplib.SMTPException, OSError) as e:  # 이 주소만 실패: 기록하고 다음 사람
                    err = _reason(e)
                    break
            errors.append(err)
            progress(i, len(msgs))
            if i < len(msgs):
                time.sleep(SEND_GAP_SEC)
    finally:
        _close(s)
    return errors
