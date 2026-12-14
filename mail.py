"""제안 메일: 틀 채우기 + 메일 일괄 발송 (CLAUDE.md §6 ③-5). 네이버 웍스·Gmail·직접 입력(SMTP).

메일 서비스·SMTP 서버·계정(메일 주소·비밀번호)은 발송할 때 화면에서만 받는다. .env·Secrets·파일에 저장하지 않는다:
저장해 두면 앱 주소를 아는 사람이 회사 메일 계정으로 메일을 보낼 수 있기 때문이다(2026-12-13 결정).
"""
import csv
import html
import io
import mimetypes
import re
import smtplib
import ssl
import time
from email.message import EmailMessage
from email.utils import formataddr, make_msgid

from openpyxl import load_workbook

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
IMG_RE = re.compile(r"\{(사진\d*|명함)\}")   # 이미지 자리: {사진} 남은 사진 전부, {사진1}·{사진2}… 그 사진 한 장, {명함}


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
    text = FIELD_RE.sub(lambda m: m[0] if IMG_RE.fullmatch(m[0]) else str(values.get(m[1]) or f"[{m[1]}]"), tpl if tpl is not None else template())
    first, _, body = text.strip().partition("\n")
    return first.removeprefix("제목:").strip(), body.strip() + "\n"


# 명단 파일(다른 플랫폼 셀러): 열 이름에 이 글자가 있으면 이름·가격 열로 본다
NAME_HEADS = ("채널", "이름", "셀러", "닉네임", "업체", "상호", "name")
PRICE_HEADS = ("가격", "단가", "금액", "price")


def read_rows(name, data):
    """엑셀·CSV·텍스트 파일 → 줄 목록(칸은 글자). 엑셀은 모든 시트, CSV는 쉼표(첫 줄에 탭이 있으면 탭)로 나눈다."""
    if name.lower().endswith(".xlsx"):
        try:
            wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
        except Exception:
            raise ValueError("엑셀 파일을 읽을 수 없습니다.") from None
        rows = [["" if c is None else str(c).strip() for c in r] for sh in wb.worksheets for r in sh.iter_rows(values_only=True)]
        wb.close()
        return rows
    for enc in ("utf-8-sig", "cp949"):   # 한글 엑셀에서 저장한 CSV는 cp949인 경우가 많다
        try:
            text = data.decode(enc)
            break
        except UnicodeDecodeError:
            pass
    else:
        raise ValueError("파일 글자 인코딩을 읽을 수 없습니다(UTF-8·CP949).")
    sep = "\t" if "\t" in text.partition("\n")[0] else ","
    return [[c.strip() for c in r] for r in csv.reader(io.StringIO(text), delimiter=sep)]


def read_list(rows):
    """명단 줄 목록 → ([{"email", "title", "price"}], 이메일 없는 줄 수).

    줄마다 처음 나오는 이메일을 받는 주소로 쓴다(같은 주소는 한 번만). 첫 줄에 이메일이 없으면 열 이름 줄로 보고,
    열 이름에 '이름·채널·셀러…'가 있는 열을 {채널명}, '가격·단가·금액'이 있는 열을 {가격}으로 쓴다.
    이름이 없으면 이메일 @ 앞부분, 가격이 없으면 비워 둔다(메일에 [가격]으로 남음). 가격이 숫자면 '30만원'처럼 바꾼다.
    """
    rows = [r for r in rows if any(r)]
    head = rows[0] if rows and not any(detect.EMAIL_RE.search(c) for c in rows[0]) else []

    def col(keys):
        return next((i for i, h in enumerate(head) if any(k in h.lower() for k in keys)), None)
    ni, pi = col(NAME_HEADS), col(PRICE_HEADS)
    out, seen, bad = [], set(), 0
    for r in rows[1:] if head else rows:
        m = next((m for c in r if (m := detect.EMAIL_RE.search(c))), None)
        if not m or not valid(m[0].rstrip(".")):
            bad += 1
            continue
        email = m[0].rstrip(".")
        if email.lower() in seen:
            continue
        seen.add(email.lower())
        cell = lambda i: r[i] if i is not None and i < len(r) else ""
        price = cell(pi).replace(",", "")
        price = won(float(price)) if re.fullmatch(r"\d+(\.\d+)?", price) else cell(pi)
        out.append({"email": email, "title": cell(ni) or email.partition("@")[0], "price": price or None})
    return out, bad


def attachment(name, data, role="사진"):
    """업로드 파일 → (파일 이름, 내용, MIME 형식, 역할 '사진'·'명함')."""
    return name, data, mimetypes.guess_type(name)[0] or "application/octet-stream", role


def layout(body, attachments):
    """본문 + 첨부 → 메일에 보이는 순서 [("text", 글) | ("img", 첨부)].

    {사진N}은 N번째 사진, {사진}은 번호로 안 쓴 나머지 사진 전부, {명함}은 명함 이미지 자리.
    자리를 안 정한 이미지는 끝에 붙는다(사진 → 명함). 이미지 없는 자리 표시는 지운다.
    자리 표시만 있는 줄은 줄째 지워 빈 줄이 남지 않게 한다. PDF 명함은 본문에 못 넣으니 첨부 파일로만 간다.
    """
    photos = [a for a in attachments if a[3] == "사진" and a[2].startswith("image/")]
    cards = [a for a in attachments if a[3] == "명함" and a[2].startswith("image/")]
    body = re.sub(r"^[ \t]*(\{(?:사진\d*|명함)\})[ \t]*\n", r"\1", body, flags=re.M)
    numbered = {int(n) for n in re.findall(r"\{사진(\d+)\}", body)}
    rest = [a for n, a in enumerate(photos, 1) if n not in numbered]
    out, placed, pos = [], set(), 0
    for mt in IMG_RE.finditer(body):
        out.append(("text", body[pos:mt.start()]))
        pos, k = mt.end(), mt[1]
        imgs = cards if k == "명함" else rest if k == "사진" else photos[int(k[2:]) - 1:int(k[2:])] if int(k[2:]) else []
        for a in imgs:
            if id(a) not in placed:
                placed.add(id(a))
                out.append(("img", a))
    out.append(("text", body[pos:]))
    out += [("img", a) for a in photos + cards if id(a) not in placed]
    return [s for s in out if s[0] == "img" or s[1]]


def valid(addr):
    return bool(addr) and detect.EMAIL_RE.fullmatch(addr) is not None


def message(user, from_name, to, subject, body, attachments=()):
    """메일 한 통. 이미지(사진·명함)는 본문의 정한 자리에 보이게 넣고(HTML + cid, layout 참고), PDF 명함은 첨부.

    HTML을 못 보는 메일 프로그램을 위해 글자 본문(자리 표시는 뺀)도 함께 넣는다."""
    m = EmailMessage()
    m["From"], m["To"], m["Subject"] = formataddr((from_name, user)), to, subject
    seg = layout(body, attachments)
    m.set_content("".join(x for t, x in seg if t == "text"))
    images = [x for t, x in seg if t == "img"]
    if images:
        cid = {id(a): make_msgid() for a in images}
        m.add_alternative("".join(
            f'<div style="white-space:pre-wrap;font-family:sans-serif">{html.escape(x)}</div>' if t == "text" else
            f'<p><img src="cid:{cid[id(x)][1:-1]}" alt="{html.escape(x[0])}" style="max-width:600px;height:auto"></p>'
            for t, x in seg), subtype="html")
        page = m.get_payload()[1]
        for a in images:
            page.add_related(a[1], *a[2].split("/", 1), cid=cid[id(a)], filename=a[0], disposition="inline")
    for name, data, mime, _ in attachments:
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
