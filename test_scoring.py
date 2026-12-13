"""계산·판별 검증 (API 호출 없음). 실행: make test"""
from datetime import datetime, timedelta, timezone

import detect
import scoring as S
import youtube as Y

NOW = datetime(2026, 12, 7, tzinfo=timezone.utc)


def vid(days_ago, views, likes=0, comments=0, title="", desc="", vid_id=None, seconds=30):
    return {"id": vid_id or f"v{days_ago}_{views}_{title}", "channel_id": "c", "title": title,
            "description": desc, "tags": [], "published": (NOW - timedelta(days=days_ago)).isoformat(),
            "seconds": seconds, "views": views, "likes": likes, "comments": comments}


def seller(cid, videos, hits=(), subs=100000):
    return {"id": cid, "title": cid, "handle": "", "thumb": "", "description": "", "subs": subs,
            "videos": list(videos), "hits": list(hits)}


def test_keyword_and_format():
    v = vid(5, 100, title="독도 새우 먹방")
    assert Y.has_keyword(v, "독도새우") and not Y.has_keyword(v, "간장게장")
    assert Y.fits_format(vid(1, 1, seconds=60), "쇼츠") and not Y.fits_format(vid(1, 1, seconds=600), "쇼츠")
    assert Y.fits_format(vid(1, 1, seconds=600), "롱폼") and not Y.fits_format(vid(1, 1, seconds=0), "전체")
    live = {**vid(1, 1, seconds=3600), "live": True}
    assert Y.fits_format(live, "라이브") and Y.fits_format(live, "전체")
    assert not Y.fits_format(live, "롱폼") and not Y.fits_format(vid(1, 1, seconds=3600), "라이브")
    assert not Y.fits_format({**live, "seconds": 0}, "라이브")      # 방송 전·중
    assert Y.iso_seconds("PT2M5S") == 125 and Y.iso_seconds("P0D") == 0


def test_ad_markers():
    assert detect.ad_markers(vid(1, 1, title="유료 광고 포함")) == ["유료광고"]
    assert detect.ad_markers(vid(1, 1, desc="구매 https://link.coupang.com/a/xx")) == ["link.coupang.com"]
    assert detect.ad_markers(vid(1, 1, title="광고 아님! 내돈내산")) == []
    assert detect.ad_markers(vid(1, 1, title="오늘 저녁")) == []


def test_comment_and_contact_detection():
    assert detect.is_buy_intent("이거 어디서 사요?") and detect.is_buy_intent("링크 주세요")
    assert not detect.is_buy_intent("너무 맛있겠다")
    assert detect.emails(["문의: ab.c@gmail.com.", "x@naver.com / x@naver.com"]) == ["ab.c@gmail.com", "x@naver.com"]
    assert detect.mcn(["Sandbox Network 소속"]) == "샌드박스네트워크" and detect.mcn(["개인 채널"]) is None


def test_comment_rate():
    s = seller("a", [vid(5 + i, 1000, 10, 1) for i in range(12)], [vid(30, 1000, title="독도새우")])
    assert S.metrics(s, NOW)["comment_rate"] is None            # 댓글 미확인
    s["comment_texts"] = ["링크 주세요", "맛있겠다", "어디서 사요", "와"]
    m = S.metrics(s, NOW)
    assert m["comment_rate"] == 0.5 and m["comments_checked"] == 4 and len(m["intent_samples"]) == 2
    s["comment_texts"] = []                                       # 댓글 꺼짐
    assert S.metrics(s, NOW)["comment_rate"] == 0.0


def test_metrics():
    recent = [vid(1, 999999)] + [vid(3 + i, 1000, 50, 10) for i in range(15)]   # 1일 전 영상은 제외
    hits = [vid(40, 3000, title="독도새우", vid_id="h1"), vid(41, 1000, title="독도새우", vid_id="h2")]
    m = S.metrics(seller("a", recent, hits, subs=10000), NOW)
    assert m["n"] == 12 and m["median_views"] == 1000
    assert m["vps"] == 0.1
    assert abs(m["cpm"] - 100) < 1e-9 and abs(m["er"] - 0.06) < 1e-9
    assert m["hits"] == 2 and m["perf"] == 2.0       # 중앙값 2000 / 평소 1000
    assert m["price"] == (5000, 10000)
    assert S.metrics(seller("b", [vid(1, 10)]), NOW) is None   # 지표 낼 영상 없음


def test_score_and_grade():
    big = seller("big", [vid(5 + i, 100000, 5000, 500, title="광고 협찬") for i in range(12)],
                 [vid(30, 300000, title="독도새우")] * 5)
    small = seller("small", [vid(5 + i, 1000, 10, 1) for i in range(12)], [vid(30, 500, title="독도새우")])
    rows = S.rank([small, big], NOW)
    top, low = rows
    assert top["seller"]["id"] == "big" and top["rank"] == 1
    assert top["react"] == 100 and top["fit"] == 100 and top["buy"] == 100 and top["total"] == 100
    assert top["grade"] == "S"
    assert low["react"] == 0 and low["buy"] == 0 and low["grade"] == "C"
    assert abs(low["fit"] - (0.4 * 20 + 0.6 * 25)) < 1e-9   # 관련 1개, 성과 0.5배
    assert S.grade_of(75) == "S" and S.grade_of(74.9) == "A" and S.grade_of(45) == "B" and S.grade_of(10) == "C"


def test_budget():
    rows = [{"price": (100, 200), "median_views": 20}, {"price": (200, 400), "median_views": 40},
            {"price": (50, 100), "median_views": 10}]
    # 상한 기준: 200 들어감, 400은 넘쳐서 건너뜀, 100 들어감
    assert S.apply_budget(rows, 300) == (2, 300, 30)
    assert [r["in_budget"] for r in rows] == [True, False, True]
    assert S.apply_budget(rows, 0) == (0, 0, 0)


def test_store_roundtrip_and_30day_rule():
    import tempfile
    from datetime import date
    from pathlib import Path
    import store
    s = seller("c1", [vid(5 + i, 1000, 10, 1) for i in range(12)], [vid(30, 1000, title="독도새우")])
    r = S.rank([s], NOW)[0]
    today = date(2026, 12, 7)
    ws = {"c1": store.snapshot(r, "독도새우", "쇼츠", today)}
    ws["c1"].update(status="확정", contract=50000, sales=12)
    path = Path(tempfile.mkdtemp()) / "w.xlsx"
    path.write_bytes(store.to_bytes(ws, today))
    back = store.load(path)
    assert back["c1"]["status"] == "확정" and back["c1"]["sales"] == 12 and back["c1"]["median_views"] == 1000
    # 30일 지나면 원 데이터(구독자·조회수·이메일)만 비우고 점수·결과는 남긴다
    store.purge(ws, date(2027, 1, 7))
    assert ws["c1"]["subs"] is None and ws["c1"]["median_views"] is None
    assert ws["c1"]["total"] == back["c1"]["total"] and ws["c1"]["sales"] == 12


def test_calibrate():
    # 가짜 캠페인 10개: 판매 성과(판매량÷계약 단가)가 적합도 순서와 같고, 반응과는 반대, 구매신호와는 무관
    recs = [{"react": 100 - i * 10, "fit": i * 10, "buy": 50, "contract": 100000, "sales": i * 5,
             "median_views": 20000} for i in range(10)]
    w, n, corr = S.calibrate(recs)
    assert n == 10 and abs(corr["fit"] - 1) < 1e-9 and abs(corr["react"] + 1) < 1e-9 and corr["buy"] == 0
    a = 10 / 30                                        # 캠페인 10개 → 보정 비중 1/3
    assert abs(w["fit"] - (a * 1 + (1 - a) * 0.35)) < 1e-9
    assert abs(w["react"] - (1 - a) * 0.35) < 1e-9 and abs(sum(w.values()) - 1) < 1e-9
    assert w["fit"] > S.DEFAULT_WEIGHTS["fit"] and w["react"] < S.DEFAULT_WEIGHTS["react"]
    # 4개뿐이면 보정 안 함, 결과 없는 기록은 세지 않음
    assert S.calibrate(recs[:4]) == (S.DEFAULT_WEIGHTS, 4, None)
    assert S.calibrate(recs[:4] + [{**recs[5], "sales": None}])[1] == 4
    # 상관이 모두 0 이하면 기본값
    flat = [{**r, "react": 50, "fit": 50} for r in recs]
    assert S.calibrate(flat)[0] == S.DEFAULT_WEIGHTS
    assert S.won_per_view(recs) == 5.0 and S.won_per_view([{"contract": None, "median_views": 1}]) is None


def test_mail():
    import mail
    rec = {"title": "수부해TV", "keyword": "독도새우", "fmt": "쇼츠", "hit_title": "독도새우 먹방",
           "median_views": 30000, "price_low": 150000, "price_high": 300000}
    subject, body = mail.render(mail.fields(rec, {"회사명": "독도수산", "담당자": ""}))
    assert subject == "(광고) [독도새우] 수부해TV님께 광고·판매 협업을 제안드립니다"
    assert "독도수산" in body and "[담당자]" in body and "15만원 ~ 30만원" in body and "독도새우 먹방" in body
    assert mail.valid("a.b@gmail.com") and not mail.valid("a@b.com\nBcc: x@y.com") and not mail.valid(None)

    sent = []

    class FakeSMTP:                       # 진짜 메일은 보내지 않는다
        def __init__(self, *a, **k): pass
        def __enter__(self): return self
        def __exit__(self, *a): pass
        def login(self, u, p): assert u == "me@gmail.com" and p == "pw"
        def send_message(self, m):
            if m["To"] == "bad@x.com":
                raise mail.smtplib.SMTPRecipientsRefused({})
            sent.append((m["To"], m["Subject"]))

    import os
    os.environ.update(SMTP_USER="me@gmail.com", SMTP_PASSWORD="pw")
    real, mail.smtplib.SMTP_SSL, mail.SEND_GAP_SEC = mail.smtplib.SMTP_SSL, FakeSMTP, 0
    try:
        errs = mail.send_all([("a@x.com", "s1", "b"), ("bad@x.com", "s2", "b"), ("c@x.com", "s3", "b")])
    finally:
        mail.smtplib.SMTP_SSL = real
    assert sent == [("a@x.com", "s1"), ("c@x.com", "s3")] and errs[0] is None and errs[1] and errs[2] is None


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
