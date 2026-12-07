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
