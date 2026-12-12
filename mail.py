"""제안 메일: 틀 채우기 + Gmail SMTP 일괄 발송 (CLAUDE.md §6 ③-5).

보내는 계정은 Secrets(로컬은 .env)의 SMTP_USER(Gmail 주소)·SMTP_PASSWORD(Gmail 앱 비밀번호).
"""
import smtplib
import ssl
import time
from email.message import EmailMessage
from email.utils import formataddr

import detect
import youtube as Y
from scoring import won

TEMPLATE = Y.ROOT / "templates" / "proposal.txt"
SMTP_HOST, SMTP_PORT = "smtp.gmail.com", 465
MAX_PER_SEND = 50             # 한 번에 보내는 최대 수 (Gmail 하루 한도 약 500통)
SEND_GAP_SEC = 2              # 메일 사이 간격 (한꺼번에 몰아 보내면 스팸으로 막힐 수 있음)
SENDER_FIELDS = ["회사명", "담당자", "연락처", "일정"]


class _Keep(dict):
    def __missing__(self, k):     # 안 채운 칸은 [칸 이름]으로 남긴다
        return f"[{k}]"


def fields(rec, sender):
    """후보 기록 + 보내는 사람 정보 → 틀 채울 값."""
    return {**{k: v for k, v in sender.items() if v}, "채널명": rec["title"], "상품": rec["keyword"],
            "형식": rec["fmt"], "관련영상": rec.get("hit_title") or rec["keyword"],
            "평균조회수": f"{rec['median_views']:,.0f}" if rec["median_views"] else "-",
            "단가하한": won(rec["price_low"] or 0), "단가상한": won(rec["price_high"] or 0)}


def render(values):
    """틀 채우기 → (제목, 본문). 틀의 첫 줄이 '제목: …'."""
    first, _, body = TEMPLATE.read_text().format_map(_Keep(values)).partition("\n")
    return first.removeprefix("제목:").strip(), body.strip() + "\n"


def valid(addr):
    return bool(addr) and detect.EMAIL_RE.fullmatch(addr) is not None


def configured():
    return bool(Y.secret("SMTP_USER") and Y.secret("SMTP_PASSWORD"))


def send_all(msgs, from_name="", progress=lambda i, n: None):
    """[(받는 주소, 제목, 본문)] → 한 명씩 따로 보낸다. 반환: 주소별 오류(성공은 None).

    연결·로그인 실패는 그대로 던진다(이때는 아무것도 안 보냄).
    """
    user = Y.secret("SMTP_USER")
    errors = []
    with smtplib.SMTP_SSL(SMTP_HOST, SMTP_PORT, context=ssl.create_default_context(), timeout=30) as s:
        s.login(user, Y.secret("SMTP_PASSWORD"))
        for i, (to, subject, body) in enumerate(msgs, 1):
            m = EmailMessage()
            m["From"], m["To"], m["Subject"] = formataddr((from_name, user)), to, subject
            m.set_content(body)
            try:
                s.send_message(m)
                errors.append(None)
            except (smtplib.SMTPException, OSError) as e:   # 한 통 실패(끊김 포함)는 기록하고 계속
                errors.append(f"{type(e).__name__}: {e}")
            progress(i, len(msgs))
            if i < len(msgs):
                time.sleep(SEND_GAP_SEC)
    return errors
