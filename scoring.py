"""지표·총점·등급·예상 단가·예산 (CLAUDE.md §5). API 호출 없음."""
import statistics
from datetime import datetime, timedelta

import detect

RECENT_N = 12                 # 지표에 쓰는 최근 영상 수
MIN_AGE_DAYS = 3              # 이보다 최근 영상은 조회수가 덜 쌓여 제외
W_REACT = {"views": 0.4, "vps": 0.3, "cpm": 0.3}       # 반응 = 평균 조회수·조회수/구독자·1만 회당 댓글
FIT_COUNT_MAX, FIT_PERF_MAX = 5, 2.0                   # 적합도 만점 기준
W_FIT_COUNT, W_FIT_PERF = 0.4, 0.6
DEFAULT_WEIGHTS = {"react": 0.35, "fit": 0.35, "buy": 0.30}   # 총점 가중치 (§6 ③-4에서 보정)
# 우선순위 등급 (2026-12-19, 와이낫리테일 리스트업 '기준·메모' 시트 기준). 총점은 같은 등급 안의 순서에만 쓴다.
#  A 1차 섭외: 최근 10일 업로드 + 조회·참여 상위권 + 상품과 연결(관련 영상) + 직링크 포맷(롱폼) 주력, 약점 없음
#  B 2차 섭외: 상품과 맞지만 약점이 있음(쇼츠 위주·조회 편차·소속사 경유·최근 업로드 없음·조회 중간)
#  C 보조·테스트: 업로드 공백·최근 조회 낮음·데이터 부족
#  X 제외: 본인 사업체 의심(자기 상품을 파는 채널) — 첫 연락 때 확인
RECENT_UPLOAD_DAYS = 10       # A: 이 기간 안에 업로드가 있어야
STALE_DAYS = 30               # C: 이 기간 넘게 업로드가 없으면 '업로드 공백'
TOP_PCT = 50                  # A: 반응(조회·참여) 백분위가 이 이상 = 상위권
LOW_PCT = 25                  # C: 반응 백분위가 이 미만 = 최근 조회·참여 낮음
LONG_SHARE_MIN = 0.5          # A: 최근 90일 업로드 중 롱폼 비율이 이 이상 = 직링크 포맷 주력 (쇼츠는 링크 클릭 불가)
SPREAD_MIN = 0.2              # B: 최근 조회수 하위 25% ÷ 상위 25%가 이 미만 = 조회 편차 큼
MIN_VIDEOS = 3                # C: 지표를 낼 최근 영상이 이보다 적으면 데이터 부족
GRADE_ORDER = {"A": 0, "B": 1, "C": 2, "X": 3}
WON_PER_VIEW = (5, 10)        # 예상 단가 = 평균 조회수 × 5~10원. 예산 계산은 상한
SORTS = {"우선순위순": "rank", "조회수순": "median_views", "댓글률순": "cpm"}   # rank만 오름차순
CALIB_MIN = 5                 # 결과 입력된 캠페인이 이보다 적으면 보정 안 함
CALIB_PRIOR = 20              # 캠페인이 적을 때 기본값 쪽으로 당기는 세기 (§6 ③-4)
GRADE_LABEL = {"A": "🟢 A", "B": "🔵 B", "C": "⚪ C", "X": "⛔ 제외"}


def won(x):
    """원 → '150만원' 같은 읽기 쉬운 표기."""
    return f"{x / 10000:,.0f}만원" if x >= 10000 else f"{x:,.0f}원"


def eligible(videos, now):
    cutoff = now - timedelta(days=MIN_AGE_DAYS)
    return [v for v in videos if datetime.fromisoformat(v["published"]) <= cutoff]


def metrics(seller, now, keep_empty=False):
    """셀러 하나 → 지표. 지표를 낼 영상이 없으면 None(keep_empty면 0으로 채워 남긴다 → 등급 C '데이터 부족')."""
    vs = eligible(seller["videos"], now)[:RECENT_N]
    if not vs and not keep_empty:
        return None
    views = [v["views"] for v in vs] or [0]
    cm = [v for v in vs if v["comments"] is not None]
    lk = [v for v in vs if v["likes"] is not None]
    cv, lv = sum(v["views"] for v in cm), sum(v["views"] for v in lk)
    comment_rate = sum(v["comments"] for v in cm) / cv if cv else 0
    like_rate = sum(v["likes"] for v in lk) / lv if lv else 0
    med = statistics.median(views)
    q = statistics.quantiles(views, n=4) if len(views) >= 2 else [med, med, med]
    mix = seller.get("mix") or {}           # 예전 검색 결과에는 없음 → 판단 안 함
    last = max([mix.get("last") or ""] + [v["published"][:10] for v in seller["videos"]])

    pool = eligible(seller["videos"], now) or vs
    base = statistics.median(v["views"] for v in pool) if pool else 0
    hits = seller["hits"]
    perf = statistics.median(v["views"] for v in hits) / base if hits and base else None

    # 구매 의향 댓글: 댓글을 받아 온 채널만 (상위 채널, §4.1-5)
    texts = seller.get("comment_texts")
    intents = [t for t in texts if detect.is_buy_intent(t)] if texts is not None else []
    descs = [seller["description"]] + [v["description"] for v in seller["videos"] + hits]

    seen, ads = set(), []
    for v in seller["videos"] + hits:
        if v["id"] not in seen and (m := detect.ad_markers(v)):
            ads.append({**v, "markers": m})
        seen.add(v["id"])

    return {
        "seller": seller,
        "n": len(vs),
        "median_views": med,
        "vps": med / seller["subs"] if seller["subs"] else 0,
        "cpm": comment_rate * 10000,
        "er": like_rate + comment_rate,
        "hits": len(hits),
        "perf": perf,
        "ads": ads,
        "comment_rate": (len(intents) / len(texts) if texts else 0.0) if texts is not None else None,
        "comments_checked": len(texts) if texts is not None else 0,
        "intent_samples": intents[:10],
        "emails": detect.emails(descs),
        "mcn": detect.mcn(descs),
        "price": (med * WON_PER_VIEW[0], med * WON_PER_VIEW[1]),
        "days_since": (now.date() - datetime.fromisoformat(last).date()).days if last else None,
        "long_share": mix["long"] / (mix["long"] + mix["short"]) if mix.get("long", 0) + mix.get("short", 0) else None,
        "spread": q[0] / q[2] if q[2] else 1.0,
        "business": detect.own_business(seller),
    }


def percentiles(xs):
    """각 값의 백분위(0~100). 동점은 같은 값."""
    n = len(xs)
    if n == 1:
        return [100.0]
    return [(sum(y < x for y in xs) + (sum(y == x for y in xs) - 1) / 2) / (n - 1) * 100 for x in xs]


def grade_of(r, keyword_used=True):
    """지표 한 줄(react 포함) → (등급, 이유 목록). 위의 우선순위 기준."""
    if r["business"]:
        return "X", [f"본인 사업체 의심(설명에 '{r['business']}')"]
    low = []
    if r["days_since"] is not None and r["days_since"] > STALE_DAYS:
        low.append(f"업로드 공백 {r['days_since']}일")
    if r["react"] < LOW_PCT:
        low.append("최근 조회·참여 낮음")
    if r["n"] < MIN_VIDEOS:
        low.append(f"데이터 부족(영상 {r['n']}개)")
    if low:
        return "C", low
    weak = []
    if r["days_since"] is None or r["days_since"] > RECENT_UPLOAD_DAYS:
        weak.append(f"최근 {RECENT_UPLOAD_DAYS}일 업로드 없음")
    if r["react"] < TOP_PCT:
        weak.append("조회·참여 중간")
    if keyword_used and not r["hits"]:
        weak.append("관련 영상 없음")
    if r["long_share"] is not None and r["long_share"] < LONG_SHARE_MIN:
        weak.append("쇼츠 위주(링크 클릭 불가)")
    if r["spread"] < SPREAD_MIN:
        weak.append("조회 편차 큼")
    if r["mcn"]:
        weak.append(f"소속사 경유({r['mcn']})")
    return ("B", weak) if weak else ("A", ["최근 업로드·조회 상위·롱폼 주력"])


def score(rows, weights=DEFAULT_WEIGHTS):
    """rows에 react·fit·buy·total·grade를 채운다."""
    if not rows:
        return rows
    pv, pp, pc = (percentiles([r[k] for r in rows]) for k in ("median_views", "vps", "cpm"))
    with_comments = [r for r in rows if r["comment_rate"] is not None]
    pcr = dict(zip(map(id, with_comments), percentiles([r["comment_rate"] for r in with_comments]))) \
        if with_comments else {}
    for r, a, b, c in zip(rows, pv, pp, pc):
        r["react"] = W_REACT["views"] * a + W_REACT["vps"] * b + W_REACT["cpm"] * c
        r["fit"] = 0.0 if not r["hits"] else (
            W_FIT_COUNT * min(r["hits"], FIT_COUNT_MAX) / FIT_COUNT_MAX * 100
            + W_FIT_PERF * min(r["perf"] or 0, FIT_PERF_MAX) / FIT_PERF_MAX * 100)
        ad = 100.0 if r["ads"] else 0.0
        # 댓글을 확인하지 않은 채널은 광고·판매 이력만으로 (§5.2)
        r["buy"] = ad if id(r) not in pcr else 0.5 * ad + 0.5 * pcr[id(r)]
        r["total"] = weights["react"] * r["react"] + weights["fit"] * r["fit"] + weights["buy"] * r["buy"]
    keyword_used = any(r["hits"] for r in rows)   # 키워드 없이 분석(올린 파일)하면 상품 연결은 판단 안 함
    for r in rows:
        r["grade"], r["why"] = grade_of(r, keyword_used)
    return rows


def rank(sellers, now, weights=DEFAULT_WEIGHTS, keep_empty=False):
    """keep_empty: 영상이 없는 셀러도 남긴다(올린 파일 = 유튜브 채널은 전부 보여 줌)."""
    rows = [m for s in sellers if (m := metrics(s, now, keep_empty))]
    score(rows, weights)
    rows.sort(key=lambda r: (GRADE_ORDER[r["grade"]], -r["total"]))   # 등급 먼저, 같은 등급은 총점순
    for i, r in enumerate(rows, 1):
        r["rank"] = i
    return rows


def apply_budget(rows, budget):
    """위(지금 정렬 순서)에서부터 예산 안에 드는 셀러를 고른다. 비싸서 안 들어가는 셀러는 건너뛴다.

    예상 단가 상한으로 계산한다(보수적). 반환: (고른 수, 단가 합, 예상 조회수 합). rows에 in_budget 표시.
    """
    used = views = count = 0
    for r in rows:
        cost = r["price"][1]
        r["in_budget"] = bool(budget) and used + cost <= budget
        if r["in_budget"]:
            used += cost
            views += r["median_views"]
            count += 1
    return count, used, views


def spearman(xs, ys):
    """순위 상관(-1~1). 값이 모두 같아 정의되지 않으면 0."""
    try:
        return statistics.correlation(percentiles(xs), percentiles(ys))
    except statistics.StatisticsError:
        return 0.0


def calibrate(records):
    """후보 기록들 → (가중치, 반영 캠페인 수, 항목별 상관 또는 None). §6 ③-4.

    성과 = 판매량 ÷ 계약 단가. 상관이 높은 점수 항목에 가중치를 더 주고, 캠페인이 적으면 기본값에 가깝게 섞는다.
    """
    done = [r for r in records if r["sales"] is not None and r["contract"]
            and all(r[k] is not None for k in DEFAULT_WEIGHTS)]
    n = len(done)
    if n < CALIB_MIN:
        return dict(DEFAULT_WEIGHTS), n, None
    perf = [r["sales"] / r["contract"] for r in done]
    corr = {k: spearman([r[k] for r in done], perf) for k in DEFAULT_WEIGHTS}
    total = sum(max(c, 0) for c in corr.values())
    data = {k: max(c, 0) / total for k, c in corr.items()} if total else DEFAULT_WEIGHTS
    a = n / (n + CALIB_PRIOR)
    return {k: a * data[k] + (1 - a) * DEFAULT_WEIGHTS[k] for k in DEFAULT_WEIGHTS}, n, corr


def won_per_view(records):
    """실제 계약 단가 ÷ 담을 때 평균 조회수의 중앙값. 계약이 없으면 None (참고용, 자동 적용 안 함)."""
    xs = [r["contract"] / r["median_views"] for r in records if r["contract"] and r["median_views"]]
    return statistics.median(xs) if xs else None
