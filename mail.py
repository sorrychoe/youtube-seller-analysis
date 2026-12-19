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


# 명단 파일(다른 플랫폼 셀러): 열 이름에 이 글자가 있으면 그 열로 본다
NAME_HEADS = ("채널", "이름", "셀러", "닉네임", "업체", "상호", "name")
PRICE_HEADS = ("가격", "단가", "금액", "price")
EMAIL_HEADS = ("이메일", "메일", "email", "연락처")      # 이메일은 이 열에서 먼저 찾고, 없으면 줄 전체에서
STATUS_HEADS = ("상태", "status")
PRIORITY_HEADS = ("우선순위",)
PLATFORM_HEADS = ("플랫폼", "platform")
OPEN_STATUSES = ("", "후보", "미연락")      # 진행 상태 열이 있으면 이 상태인 줄에만 보낸다(이미 연락·제외한 사람 빼기)
BULK_HEAD = "대량 메일 발송"                # 결과 파일에 덧붙이는 열(2026-12-19). 다른 열은 건드리지 않는다
NOT_SENT = "미발송"


def read_rows(name, data, first_sheet=False, links=False):
    """엑셀·CSV·텍스트 파일 → 줄 목록(칸은 글자). 빈 줄도 남겨 줄 번호 = 엑셀 행 번호 - 1.

    엑셀은 모든 시트(first_sheet면 첫 시트만). links면 칸에 걸린 링크(하이퍼링크) 주소를 줄 끝 칸으로 덧붙인다
    (채널 이름 칸에 유튜브 주소가 링크로만 걸린 파일). CSV는 쉼표(첫 줄에 탭이 있으면 탭)로 나눈다."""
    if name.lower().endswith(".xlsx"):
        try:
            wb = load_workbook(io.BytesIO(data), data_only=True)
        except Exception:
            raise ValueError("엑셀 파일을 읽을 수 없습니다.") from None
        rows = []
        for sh in wb.worksheets[:1] if first_sheet else wb.worksheets:
            for r in sh.iter_rows(min_row=1):
                rows.append(["" if c.value is None else str(c.value).strip() for c in r]
                            + ([c.hyperlink.target for c in r if c.hyperlink and c.hyperlink.target] if links else []))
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


def _head_col(head, keys):
    return next((i for i, h in enumerate(head) if any(k in h.lower() for k in keys)), None)


def read_list(rows):
    """명단 줄 목록 → (보낼 사람 [{"email", "title", "price", "row", "status", "priority", "platform", "bulk"}],
    이메일 없는 사람 이름들). bulk = 이전에 받은 결과 파일의 '대량 메일 발송' 칸.
    same_rows = 같은 주소의 다른 줄들 [{"row", "title", "priority", "platform"}] (같은 사람의 다른 플랫폼 계정).

    첫 줄에 이메일이 없으면 열 이름 줄로 보고 열 이름으로 이름({채널명})·가격({가격})·이메일·진행 상태·우선순위·플랫폼 열을 찾는다.
    이메일은 이메일 열에서 먼저, 없으면 줄 전체에서 처음 나오는 것('a@x.com / @인스타' → a@x.com). 같은 주소는 첫 줄만.
    이메일이 없는 줄(인스타 DM·쪽지 등)은 이름만 따로 돌려준다. 이름이 없으면 이메일 @ 앞부분, 가격이 숫자면 '30만원'처럼.
    row = 엑셀 행 번호(결과 파일에 발송 여부를 적을 때 씀).
    """
    first = next((n for n, r in enumerate(rows) if any(r)), None)
    if first is None:
        return [], []
    head = rows[first] if not any(detect.EMAIL_RE.search(c) for c in rows[first]) else []
    bi = head.index(BULK_HEAD) if BULK_HEAD in head else None
    head = ["" if n == bi else h for n, h in enumerate(head)]   # '대량 메일 발송'을 이메일 열('메일')로 잘못 잡지 않게
    ni, pi, ei, si, ri, fi = (_head_col(head, k) for k in
                              (NAME_HEADS, PRICE_HEADS, EMAIL_HEADS, STATUS_HEADS, PRIORITY_HEADS, PLATFORM_HEADS))
    out, seen, no_email = [], {}, []
    for n, r in enumerate(rows[first + 1 if head else first:], first + 2 if head else first + 1):
        if not any(r):
            continue
        cell = lambda i: r[i] if i is not None and i < len(r) else ""
        # 한 칸에 주소가 여럿('a@x.com / b@y.net')이면 모두에게 보낸다(받는 사람 칸에 함께, 메일은 한 통)
        found = detect.EMAIL_RE.findall(cell(ei)) or next((f for c in r if (f := detect.EMAIL_RE.findall(c))), [])
        addrs = list(dict.fromkeys(a for m in found if valid(a := m.rstrip("."))))
        if not addrs:
            if ni is None or cell(ni):   # 이름 열이 비어 있는 줄(표 아래 메모 등)은 셀러가 아니다
                no_email.append(cell(ni) or next(c for c in r if c))
            continue
        email = ", ".join(addrs)
        if same := next((seen[a.lower()] for a in addrs if a.lower() in seen), None):
            # 같은 사람의 다른 플랫폼 줄: 메일은 한 번, 결과 칸·필터는 그 줄도 본다
            same["same_rows"].append({"row": n, "title": cell(ni), "priority": cell(ri), "platform": cell(fi)})
            continue
        price = cell(pi).replace(",", "")
        price = won(float(price)) if re.fullmatch(r"\d+(\.\d+)?", price) else cell(pi)
        out.append({"email": email, "title": cell(ni) or email.partition("@")[0], "price": price or None, "row": n,
                    "status": cell(si), "priority": cell(ri), "platform": cell(fi), "bulk": cell(bi), "same_rows": []})
        seen.update({a.lower(): out[-1] for a in addrs})
    return out, no_email


def with_bulk_column(name, data, results):
    """올린 명단 파일 + '대량 메일 발송' 열 → 같은 형식의 파일(bytes). results = {행 번호: 적을 값}.

    엑셀은 첫 시트 맨 오른쪽에 열을 덧붙인다(이미 있으면 그 열을 고침). 서식·드롭다운·링크·다른 시트·다른 열은 그대로.
    CSV·텍스트는 같은 구분자로 열을 덧붙여 UTF-8(엑셀에서 열리게 BOM)로 돌려준다. 행 번호에 없는 줄은 그대로 둔다."""
    if name.lower().endswith(".xlsx"):
        wb = load_workbook(io.BytesIO(data))
        sh = wb.worksheets[0]
        top = next((r for r in range(1, sh.max_row + 1) if any(c.value not in (None, "") for c in sh[r])), 1)
        head = [str(c.value or "").strip() for c in sh[top]]
        col = head.index(BULK_HEAD) + 1 if BULK_HEAD in head else sh.max_column + 1
        if not any(detect.EMAIL_RE.search(h) for h in head):   # 첫 줄이 열 이름 줄일 때만 열 이름을 쓴다
            sh.cell(top, col).value = BULK_HEAD
            if col > 1 and sh.cell(top, col - 1).has_style:
                sh.cell(top, col)._style = sh.cell(top, col - 1)._style   # 옆 열 이름 칸 모양 그대로
        for n, v in results.items():
            sh.cell(n, col).value = v
        buf = io.BytesIO()
        wb.save(buf)
        return buf.getvalue()
    rows = read_rows(name, data)
    top = next((n for n, r in enumerate(rows) if any(r)), 0)
    if rows and not any(detect.EMAIL_RE.search(c) for c in rows[top]):
        results = {top + 1: BULK_HEAD, **results}
    width = max(map(len, rows), default=0)
    bi = rows[top].index(BULK_HEAD) if rows and BULK_HEAD in rows[top] else width
    for n, r in enumerate(rows, 1):
        r += [""] * (max(width, bi + 1) - len(r))
        if n in results:
            r[bi] = results[n]
    buf = io.StringIO()
    csv.writer(buf, delimiter="\t" if "\t" in data.decode("utf-8-sig", "replace").partition("\n")[0] else ",",
               lineterminator="\n").writerows(rows)
    return buf.getvalue().encode("utf-8-sig")


DOC_TYPES = ["pdf", "ppt", "pptx", "doc", "docx", "xls", "xlsx", "hwp", "hwpx", "txt", "zip", "jpg", "jpeg", "png"]   # '파일 첨부'


def attachment(name, data, role="사진"):
    """업로드 파일 → (파일 이름, 내용, MIME 형식, 역할 '사진'·'명함'·'파일'). '파일'은 본문에 넣지 않고 첨부 파일로만 간다."""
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
    for name, data, mime, role in attachments:
        if role == "파일" or not mime.startswith("image/"):   # 문서(PDF·PPT 등)와 '파일'로 올린 이미지는 첨부 파일로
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
