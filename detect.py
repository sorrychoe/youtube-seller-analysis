"""글자로 추정하는 판별 (CLAUDE.md §4.2). 결과는 모두 '추정'."""
import re

# 광고·협찬 표시. 공백은 무시하고 비교한다.
AD_WORDS = ["유료광고", "광고", "협찬", "ppl", "제작지원", "공동구매", "공구", "#ad", "sponsored"]
# 광고가 아니라는 표시. 이게 있으면 '광고' 한 단어만으로는 광고로 보지 않는다.
NOT_AD_WORDS = ["광고아님", "광고x", "노광고", "내돈내산", "광고없"]
# 판매 링크 (쿠팡 파트너스 등 제휴 링크 포함)
SHOP_DOMAINS = ["smartstore.naver.com", "brand.naver.com", "shopping.naver.com", "coupang.com",
                "link.coupang.com", "coupa.ng", "11st.co.kr", "gmarket.co.kr", "auction.co.kr",
                "kurly.com", "musinsa.com", "ohou.se", "wadiz.kr", "idus.com"]


def ad_markers(video):
    """영상에서 광고·판매 표시로 보이는 것들. 없으면 빈 목록."""
    text = re.sub(r"\s+", "", " ".join([video["title"], video["description"], *video["tags"]])).lower()
    found = [w for w in AD_WORDS if w in text]
    if found == ["광고"] and any(w in text for w in NOT_AD_WORDS):
        found = []
    found += [d for d in SHOP_DOMAINS if d in text]
    # '유료광고'가 걸리면 그 안의 '광고'는 중복이므로 뺀다
    if "유료광고" in found and "광고" in found:
        found.remove("광고")
    if "공동구매" in found and "공구" in found:
        found.remove("공구")
    if "link.coupang.com" in found and "coupang.com" in found:
        found.remove("coupang.com")
    return found


# 구매 의향 댓글 (공백 무시)
BUY_INTENT_WORDS = ["링크", "어디서사", "어디서구매", "어디서파", "판매처", "파는곳", "구매", "구입", "주문",
                    "제품명", "어디거", "어디꺼", "살수있", "사고싶", "정보좀", "정보부탁", "공구언제"]
# 알려진 MCN (설명에 이름이 있으면 소속사로 추정)
MCN_NAMES = {"샌드박스": "샌드박스네트워크", "sandboxnetwork": "샌드박스네트워크",
             "트레져헌터": "트레져헌터", "treasurehunter": "트레져헌터",
             "다이아티비": "CJ ENM 다이아 티비", "diatv": "CJ ENM 다이아 티비",
             "레페리": "레페리", "leferi": "레페리", "비디오빌리지": "비디오빌리지", "videovillage": "비디오빌리지",
             "어반브로": "어반브로", "urbanbro": "어반브로"}
EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")


def _flat(text):
    return re.sub(r"\s+", "", text or "").lower()


def is_buy_intent(comment):
    t = _flat(comment)
    return any(w in t for w in BUY_INTENT_WORDS)


def emails(texts):
    """설명 글들에서 이메일 주소 (중복 제거, 나온 순서)."""
    return list(dict.fromkeys(m.group(0).rstrip(".") for t in texts for m in EMAIL_RE.finditer(t or "")))


def mcn(texts):
    """설명 글들에서 알려진 MCN 이름. 없으면 None."""
    t = _flat(" ".join(texts))
    return next((name for k, name in MCN_NAMES.items() if k in t), None)


# 본인 사업체 (추정, 우선순위 '제외'). 남의 상품을 소개·판매하는 셀러만 섭외한다(리스트업 기준).
# 채널 설명에 자기 스토어 링크나 운영 표시가 있으면 의심. 쿠팡 파트너스(link.coupang.com) 같은 제휴 링크는 아니다.
OWN_SHOP_DOMAINS = ["smartstore.naver.com", "brand.naver.com", "cafe24", "imweb.me", "sixshop"]
OWN_BIZ_WORDS = ["자사몰", "쇼핑몰운영", "직영", "직접생산", "직접재배", "농원", "본점", "매장운영", "식당운영",
                 "판매중", "구매는", "주문은", "스토어바로가기"]


def own_business(channel):
    """채널 설명에서 본인 사업체 표시(스토어 링크·운영 단어). 걸린 것 또는 None."""
    t = _flat(channel.get("description", ""))
    return next((w for w in OWN_SHOP_DOMAINS + OWN_BIZ_WORDS if w in t), None)


# 언론사·방송사 (추정). 라이브 검색에 뉴스 생중계가 많이 섞이기 때문에 뺀다. 셋 중 하나면 언론사로 본다:
# ① 채널 이름에 NEWS_NAME_WORDS ② 채널 설명에 NEWS_DESC_WORDS ③ 최근 영상 절반 이상이 '뉴스/정치' 카테고리(25)
# '방송'만으로는 안 본다: "OO 방송"이라는 개인 라이브 채널이 많다.
NEWS_NAME_WORDS = ["뉴스", "news", "일보", "신문", "언론", "통신사", "방송국", "방송사", "kbs", "mbc", "sbs", "jtbc",
                   "ytn", "mbn", "tv조선", "채널a", "연합", "obs", "tbs", "cbs", "bbs", "ebs"]
NEWS_DESC_WORDS = ["언론사", "보도국", "보도본부", "기자", "방송(주)", "방송㈜", "방송주식회사", "신문사"]
NEWS_CATEGORY = "25"
NEWS_SHARE = 0.5


def is_news_profile(channel):
    """채널 이름·설명만으로 언론사로 보이는지 (최근 영상을 받기 전에 거르려고)."""
    return (any(w in _flat(channel["title"]) for w in NEWS_NAME_WORDS)
            or any(w in _flat(channel.get("description")) for w in NEWS_DESC_WORDS))


def is_news(channel, videos):
    """언론사·방송사로 보이는 채널인지 (추정)."""
    if is_news_profile(channel):
        return True
    cats = [v["category"] for v in videos if v.get("category")]   # 예전 캐시에는 카테고리가 없음
    return bool(cats) and sum(c == NEWS_CATEGORY for c in cats) / len(cats) >= NEWS_SHARE


# 라이브커머스 셀러: 라이브 방송에서 물건을 파는 채널만 남긴다 (라이브 형식에서만, CLAUDE.md §4.2).
# 방송 제목·설명에 판매 단어나 판매 링크가 있으면 '판매 방송'. 가격("10만원")·입금만으로는 안 본다(기도비·후원 계좌).
# 최근 라이브 COMMERCE_RECENT개 중 판매 방송이 COMMERCE_SHARE 이상이고 COMMERCE_MIN개 이상이면 라이브커머스 셀러.
# '라방'은 넣지 않는다: 뉴스 프로그램 이름("더라방")에 걸린다.
COMMERCE_WORDS = ["판매", "공구", "공동구매", "특가", "최저가", "무료배송", "택배", "문자주문", "전화주문", "주문링크",
                  "주문하기", "주문방법", "구매링크", "구매하기", "쇼핑몰", "스토어", "라이브커머스", "라이브쇼핑", "할인",
                  "가격", "배송비"]
COMMERCE_RECENT, COMMERCE_SHARE, COMMERCE_MIN = 12, 0.3, 2


def is_commerce_video(video):
    t = _flat(f"{video['title']} {video['description']}")
    return any(w in t for w in COMMERCE_WORDS) or any(d in t for d in SHOP_DOMAINS)


def is_live_commerce(videos):
    """최근 라이브 방송들(최신순) → 라이브커머스 셀러인지 (추정)."""
    vs = videos[:COMMERCE_RECENT]
    n = sum(map(is_commerce_video, vs))
    return n >= COMMERCE_MIN and n / len(vs) >= COMMERCE_SHARE
