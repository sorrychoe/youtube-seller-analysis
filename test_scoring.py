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


def test_news_filter():
    ch = lambda t, d="": {"title": t, "description": d}
    assert detect.is_news(ch("YTN 뉴스"), []) and detect.is_news(ch("SBS 생활경제"), [])
    assert detect.is_news(ch("매일 일보"), []) and not detect.is_news(ch("수부해TV"), [])
    assert not detect.is_news(ch("만세대세 방송", "가수응원 실시간 방송 전문채널"), [])   # 개인 라이브 채널
    assert detect.is_news(ch("HEB방송", "한반도방송(주) 복음방송"), [])
    assert detect.is_news(ch("장윤선의 취재편의점", "장윤선 기자가 취재편의점을 개점"), [])
    news_v = [{"category": "25"}] * 6 + [{"category": "22"}] * 4
    assert detect.is_news(ch("오늘의 이슈"), news_v)                  # 절반 이상 뉴스/정치
    assert not detect.is_news(ch("먹방왕"), news_v[3:])               # 3/7 < 절반
    assert not detect.is_news(ch("먹방왕"), [{"title": "예전 캐시"}])  # 카테고리 없음 → 이름·설명만


def test_live_commerce():
    sell = vid(1, 1, title="🔴 김장김치 특가", desc="10키로 : 130,000원 택배비 무료")
    news = vid(1, 1, title="[다시보기] 김진의 더라방 / 청문회", desc="정치 이슈 총정리")      # '라방' 오탐 없음
    show = vid(1, 1, title="가수 축하공연 현장중계", desc="후원 농협 356-1236")
    assert detect.is_commerce_video(sell) and not detect.is_commerce_video(news) and not detect.is_commerce_video(show)
    assert detect.is_commerce_video(vid(1, 1, desc="정상가 60,000원 👉 공구가 49,900원"))
    assert not detect.is_commerce_video(vid(1, 1, title="새벽예불 온라인 기도", desc="기도비 10만원, 30만원 입금"))  # 기도비
    assert detect.is_live_commerce([sell] * 4 + [show] * 8)          # 4/12 ≥ 30%
    assert not detect.is_live_commerce([sell] * 3 + [show] * 9)      # 3/12 < 30%
    assert not detect.is_live_commerce([sell])                        # 판매 방송 1개뿐
    assert not detect.is_live_commerce([news] * 12)


def test_parse_channel_refs():
    cid = "UC" + "a" * 22
    cells = [f"https://www.youtube.com/channel/{cid}", "https://www.youtube.com/@%EC%A4%80%EB%A7%9B", "@subuhae",
             "문의 biz@gmail.com", "https://youtube.com/user/oldname", cid, None, "채널명", 123]
    assert Y.parse_channel_refs(cells) == [("id", cid), ("handle", "@준맛"), ("handle", "@subuhae"), ("user", "oldname")]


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
    big["mix"] = {"long": 20, "short": 5, "last": "2026-12-05"}   # 롱폼 주력, 최근 업로드
    small = seller("small", [vid(5 + i, 1000, 10, 1) for i in range(12)], [vid(30, 500, title="독도새우")])
    rows = S.rank([small, big], NOW)
    top, low = rows
    assert top["seller"]["id"] == "big" and top["rank"] == 1
    assert top["react"] == 100 and top["fit"] == 100 and top["buy"] == 100 and top["total"] == 100
    assert top["grade"] == "A", top["why"]
    assert low["react"] == 0 and low["buy"] == 0 and low["grade"] == "C" and "최근 조회·참여 낮음" in low["why"]
    assert abs(low["fit"] - (0.4 * 20 + 0.6 * 25)) < 1e-9   # 관련 1개, 성과 0.5배

    # 우선순위 기준(와이낫리테일 리스트업): A = 약점 없음, 약점 하나라도 있으면 B, 공백·낮은 조회·데이터 부족은 C
    base = {"business": None, "days_since": 3, "react": 80, "n": 12, "hits": 2, "long_share": 0.8,
            "spread": 0.5, "mcn": None}
    g = lambda **k: S.grade_of({**base, **k})
    assert g()[0] == "A"
    assert g(long_share=0.2) == ("B", ["쇼츠 위주(링크 클릭 불가)"])
    assert g(mcn="샌드박스네트워크")[0] == "B" and g(spread=0.1)[1] == ["조회 편차 큼"]
    assert g(days_since=15)[1] == ["최근 10일 업로드 없음"] and g(react=40)[1] == ["조회·참여 중간"]
    assert g(days_since=45)[0] == "C" and g(react=10)[0] == "C" and g(n=2)[0] == "C"
    assert g(business="smartstore.naver.com")[0] == "X"
    assert g(hits=0)[0] == "B" and S.grade_of({**base, "hits": 0}, keyword_used=False)[0] == "A"   # 올린 파일은 상품 연결 판단 안 함
    assert g(long_share=None)[0] == "A"                       # 정보 없음(예전 결과)은 약점으로 안 봄
    # 올린 파일: 영상이 없는 채널도 빼지 않고 C(데이터 부족)로 남긴다. 검색은 지금처럼 뺀다
    empty = seller("empty", [])
    assert [r["seller"]["id"] for r in S.rank([empty, big], NOW)] == ["big"]
    kept = S.rank([empty, big], NOW, keep_empty=True)
    assert [r["seller"]["id"] for r in kept] == ["big", "empty"] and kept[1]["grade"] == "C"
    assert "데이터 부족(영상 0개)" in kept[1]["why"] and kept[1]["price"] == (0, 0)
    assert detect.own_business({"description": "주문은 스마트스토어에서 smartstore.naver.com/abc"})
    assert not detect.own_business({"description": "쿠팡 파트너스 활동 link.coupang.com/a/x 수산시장 먹방"})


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
    # 업로드: 엑셀에서 고친 파일(날짜가 날짜 형식, 숫자가 문자열, 이상한 상태) + 엑셀 아닌 파일
    from datetime import datetime as dt
    from io import BytesIO
    from openpyxl import load_workbook
    wb = load_workbook(path)
    sh = wb["후보함"]
    head = [c.value for c in sh[1]]
    sh.cell(2, head.index("담은 날") + 1).value = dt(2026, 12, 1)
    sh.cell(2, head.index("총점") + 1).value = "61.5"
    pr = wb["진행"]
    pr.cell(2, [c.value for c in pr[1]].index("상태") + 1).value = "모름"
    buf = BytesIO()
    wb.save(buf)
    buf.seek(0)
    up = store.load(buf)["c1"]
    assert up["added"] == "2026-12-01" and up["total"] == 61.5 and up["status"] == "미연락" and up["sales"] == 12
    from openpyxl import Workbook
    other = BytesIO()
    Workbook().save(other)                                  # 형식이 다른 엑셀
    for bad in (BytesIO(b"not excel"), BytesIO(other.getvalue())):
        try:
            store.load(bad)
            assert False, "작업 파일이 아니면 거부"
        except ValueError:
            pass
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
    rec = {"title": "수부해TV", "keyword": "독도새우", "fmt": "쇼츠",
           "median_views": 30000, "price_low": 150000, "price_high": 300000}
    subject, body = mail.render(mail.fields(rec), mail.TEMPLATE.read_text())   # 기본 틀: 변수는 채널명·가격뿐
    assert subject == "(광고) 수부해TV님께 광고·판매 협업을 제안드립니다"
    assert "제안 금액: 15만원 ~ 30만원" in body and "[회사명]" in body
    assert mail.IMG_RE.sub("", body).count("{") == 0   # 남는 중괄호는 이미지 자리 {사진}·{명함}뿐
    # 사용자가 고친 틀: 짝 없는 중괄호·모르는 칸에서 오류 없이 [칸]으로 남는다
    assert mail.render(mail.fields(rec), "제목: {채널명} {x\n{가격} {없는칸} 독도수산") == (
        "수부해TV {x", "15만원 ~ 30만원 [없는칸] 독도수산\n")
    # 이미지 자리: {사진2}는 둘째 사진, {사진}은 나머지, {명함}은 명함. 자리 표시 줄은 빈 줄 없이 지워진다
    p1, p2, p3 = (mail.attachment(f"p{n}.png", b"x") for n in (1, 2, 3))
    c = mail.attachment("card.png", b"x", "명함")
    body = mail.render(mail.fields(rec), "제목: s\n가\n{사진2}\n나 {사진}\n다\n{명함}\n{사진9}\n")[1]
    assert [x if t == "text" else x[0] for t, x in mail.layout(body, [p1, p2, p3, c])] == [
        "가\n", "p2.png", "나 ", "p1.png", "p3.png", "\n다\n", "card.png"]
    assert [x if t == "text" else x[0] for t, x in mail.layout("가\n{명함}\n나\n", [p1])] == ["가\n", "나\n", "p1.png"]
    m = mail.message("me@x.com", "", "a@x.com", "s", "가\n{사진}\n나\n", [p1])
    assert m.get_body(("plain",)).get_content() == "가\n나\n"
    page = m.get_body(("html",)).get_content()
    assert page.index("가") < page.index("cid:") < page.index("나")
    # 명단 파일(다른 플랫폼 셀러): 열 이름으로 이름·가격, 숫자 가격은 원, 같은 주소는 한 번, 이메일 없는 줄은 이름만 따로
    rows = mail.read_rows("명단.csv", "셀러 이름,연락처,가격,플랫폼\n그립맘,grip@x.com,300000,그립\n틱톡언니,tt@x.com,\"50만원\",틱톡\n"
                                     "중복,GRIP@x.com,1,\n번호만,010-1234,,\n,nobody@y.co.kr,,\n".encode("cp949"))
    people, no_email = mail.read_list(rows)
    assert [(x["email"], x["title"], x["price"], x["row"], x["platform"]) for x in people] == [
        ("grip@x.com", "그립맘", "30만원", 2, "그립"), ("tt@x.com", "틱톡언니", "50만원", 3, "틱톡"),
        ("nobody@y.co.kr", "nobody", None, 6, "")] and no_email == ["번호만"]
    assert [x["email"] for x in mail.read_list(mail.read_rows("a.txt", b"a@x.com\tA\nb@x.com\n"))[0]] == ["a@x.com", "b@x.com"]
    # 크리에이터 리스트업 형식(와이낫리테일): 채널 이름에 링크, 이메일·인스타 한 칸, 진행 상태·우선순위, 표 아래 메모, 둘째 시트
    from openpyxl import Workbook, load_workbook
    import io, youtube as Y
    wb = Workbook(); sh = wb.active
    sh.append(["카테고리", "플랫폼", "채널·계정 (링크)", "우선순위", "기타 메모", "이메일·인스타", "진행 상태"])
    sh.append(["먹방", "유튜브", "대평이", "A", "메모 x@memo.com", "charm@gmail.com / @charm_cr", "후보"])
    sh["C2"].hyperlink = "https://www.youtube.com/@%EB%8C%80%ED%8F%89%EC%9D%B4"
    sh.append(["먹방", "인스타그램", "바니", "B", "", "@bunny_eating_", "후보"])
    sh["C3"].hyperlink = "https://www.instagram.com/bunny_eating_"
    sh.append(["먹방", "유튜브", "홍시", "B", "", "@hhhongsiii (인스타 DM)", "후보"])
    sh["C4"].hyperlink = "https://www.youtube.com/channel/UC" + "a" * 22
    sh.append(["먹방", "틱톡", "공삼", "C", "", "gongsam@gmail.com", "제외"])
    sh.append([]); sh.append(["플랫폼별 인원 메모 @memo"])
    wb.create_sheet("기준·메모").append(["항목", "내용"])
    buf = io.BytesIO(); wb.save(buf); data = buf.getvalue()
    assert Y.refs_from_rows(mail.read_rows("l.xlsx", data, links=True)) == [("handle", "@대평이"), ("id", "UC" + "a" * 22)]
    people, no_email = mail.read_list(mail.read_rows("l.xlsx", data, first_sheet=True))
    assert [(x["email"], x["title"], x["priority"], x["status"], x["row"]) for x in people] == [
        ("charm@gmail.com", "대평이", "A", "후보", 2), ("gongsam@gmail.com", "공삼", "C", "제외", 5)]
    assert no_email == ["바니", "홍시"] and "제외" not in mail.OPEN_STATUSES
    dup, _ = mail.read_list([["이름", "이메일"], ["가", "a@x.com"], ["가 인스타", "A@x.com"], ["나", "b@x.com"]])
    assert [(x["email"], x["row"], [o["row"] for o in x["same_rows"]]) for x in dup] == [("a@x.com", 2, [3]), ("b@x.com", 4, [])]
    assert dup[0]["same_rows"][0]["title"] == "가 인스타"
    two, _ = mail.read_list([["이름", "이메일"], ["가", "a@x.com / b@y.net."], ["가 틱톡", "b@y.net"]])   # 주소 두 개 → 둘 다
    assert [(x["email"], [o["row"] for o in x["same_rows"]]) for x in two] == [("a@x.com, b@y.net", [3])]
    # 결과물: 같은 파일 + '대량 메일 발송' 열만 (진행 상태·링크·다른 시트 그대로)
    out = mail.with_bulk_column("l.xlsx", data, {2: "발송 (2026-12-19)", 3: mail.NOT_SENT})
    wb2 = load_workbook(io.BytesIO(out))
    sh2 = wb2.worksheets[0]
    col = sh2.max_column
    assert sh2.cell(1, col).value == mail.BULK_HEAD and sh2.cell(2, col).value == "발송 (2026-12-19)"
    assert sh2["G2"].value == wb.worksheets[0]["G2"].value and sh2["C2"].hyperlink is not None
    assert wb2.sheetnames == wb.sheetnames
    again, _ = mail.read_list(mail.read_rows("l.xlsx", out, first_sheet=True))   # 다시 올리면 결과 칸을 읽고, 이메일 열은 그대로
    assert again[0]["bulk"].startswith("발송") and [x["email"] for x in again] == [x["email"] for x in people]
    out2 = mail.with_bulk_column("l.xlsx", out, {3: "실패: 550"})                # 이미 있는 열을 고침(열이 늘지 않음)
    assert load_workbook(io.BytesIO(out2)).worksheets[0].max_column == col
    csv_out = mail.with_bulk_column("l.csv", "이름,이메일\n가,a@x.com\n".encode(), {2: "발송 (2026-12-19)"})
    assert csv_out.decode("utf-8-sig") == "이름,이메일,대량 메일 발송\n가,a@x.com,발송 (2026-12-19)\n"
    # 붙여넣은 앱 비밀번호: Gmail은 사이 공백 제거, 그 밖에는 앞뒤 공백만
    assert mail.clean_password(" abcd efgh ijkl mnop ", "smtp.gmail.com") == "abcdefghijklmnop"
    assert mail.clean_password(" a b ", "smtp.worksmobile.com") == "a b"
    assert mail.valid("a.b@gmail.com") and not mail.valid("a@b.com\nBcc: x@y.com") and not mail.valid(None)

    sent, logins = [], []

    class FakeSMTP:                       # 진짜 메일은 보내지 않는다
        def __init__(self, *a, **k): pass
        drop_once = False                 # True면 다음 메일에서 서버가 연결을 한 번 끊는다
        def quit(self): pass
        def close(self): pass
        def login(self, u, p):
            if p == "gmail-reject":           # Gmail은 로그인을 거부할 때 연결을 끊는다
                raise mail.smtplib.SMTPServerDisconnected("Connection unexpectedly closed")
            p.encode("ascii")                 # 진짜 smtplib처럼 ASCII가 아니면 UnicodeEncodeError
            assert u == "me@works.co.kr" and p == "pw"
            logins.append(u)
        def send_message(self, m):
            if FakeSMTP.drop_once:
                FakeSMTP.drop_once = False
                raise mail.smtplib.SMTPServerDisconnected("closed")
            if m["To"] == "bad@x.com":
                raise mail.smtplib.SMTPRecipientsRefused({})
            sent.append((m["To"], m["Subject"]))
            # 사진은 본문(HTML) 안에 cid로 보이고, PDF 명함은 첨부. 글자 본문도 남는다
            if m.get_body(("html",)) is None:   # 첨부 없는 메일은 글자 본문만
                return
            page = m.get_body(("html",)).get_content()
            parts = {p.get_filename(): p for p in m.walk() if p.get_filename()}
            assert parts["사진.jpg"]["Content-ID"][1:-1] in page and parts["사진.jpg"].get_content_disposition() == "inline"
            assert parts["명함.pdf"].get_content_disposition() == "attachment"
            # 파일 첨부(PDF·PPT, '파일'로 올린 이미지): 명함과 따로, 본문에 안 넣고 첨부 파일로
            for f in ("제안서.pptx", "소개서.pdf", "상품.png"):
                assert parts[f].get_content_disposition() == "attachment" and parts[f].get_filename() not in page
            assert parts["제안서.pptx"].get_content_type().endswith("presentationml.presentation")
            assert m.get_body(("plain",)).get_content() == "b\n"

    real, mail.smtplib.SMTP_SSL, mail.SEND_GAP_SEC = mail.smtplib.SMTP_SSL, FakeSMTP, 0
    try:
        errs = mail.send_all([("a@x.com", "s1", "b"), ("bad@x.com", "s2", "b"), ("c@x.com", "s3", "b")],
                             "me@works.co.kr", "pw", *mail.PROVIDERS["네이버 웍스"][:2],
                             attachments=[mail.attachment("사진.jpg", b"JPG"), mail.attachment("명함.pdf", b"PDF", "명함"),
                                          *(mail.attachment(f, b"F", "파일") for f in ("제안서.pptx", "소개서.pdf", "상품.png"))])
        assert sent == [("a@x.com", "s1"), ("c@x.com", "s3")] and errs[0] is None and errs[1] and errs[2] is None
        # 로그인 거부(Gmail의 연결 끊기, 한글 비밀번호)는 LoginError — 아무것도 안 보냄
        for pw in ("gmail-reject", "비밀번호"):
            try:
                mail.send_all([("a@x.com", "s", "b")], "me@works.co.kr", pw, "smtp.gmail.com")
                raise AssertionError("LoginError가 나야 함")
            except mail.LoginError:
                pass
        # 보내는 도중 서버가 끊으면 다시 로그인해서 그 메일부터 보낸다
        sent.clear(); logins.clear(); FakeSMTP.drop_once = True
        errs = mail.send_all([("a@x.com", "s1", "b"), ("c@x.com", "s2", "b")], "me@works.co.kr", "pw", "smtp.worksmobile.com")
        assert errs == [None, None] and sent == [("a@x.com", "s1"), ("c@x.com", "s2")] and len(logins) == 2
    finally:
        mail.smtplib.SMTP_SSL = real


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
