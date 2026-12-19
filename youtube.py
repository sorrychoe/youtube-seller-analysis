"""YouTube Data API 호출과 셀러 찾기 (CLAUDE.md §4). 계산은 scoring.py."""
import hashlib
import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

import detect

FETCH_N = 50                  # 채널별로 받는 최근 영상 수
TARGET_CHANNELS = 30          # 검색으로 이만큼(조건에 맞는 채널) 모이면 페이지를 그만 넘긴다
MAX_SEARCH_PAGES = 4          # search.list 최대 4페이지(50개씩) = 최대 400 유닛
SHORTS_MAX_SEC = 180          # 쇼츠 최대 길이
COMMENT_TOP_CHANNELS = 20     # 구매 의향 댓글을 볼 상위 채널 수
COMMENT_VIDEOS = 3            # 채널당 댓글을 볼 영상 수 (조회수 상위)
COMMENTS_PER_VIDEO = 100      # 영상당 댓글 수 (commentThreads.list 1회 = 1 유닛)
CACHE_TTL = timedelta(hours=24)
CACHE_MAX_AGE = timedelta(days=30)   # YouTube API 약관: 30일 넘게 보관 금지
FORMATS = ("쇼츠", "롱폼", "라이브", "전체")      # 첫 번째가 기본값
PLAYLIST_PREFIX = {"쇼츠": "UUSH", "롱폼": "UULF", "라이브": "UULV", "전체": "UU"}   # UUSH·UULF·UULV는 비공식

ROOT = Path(__file__).parent
CACHE_DIR = ROOT / "cache"
API = "https://www.googleapis.com/youtube/v3/"


class ApiError(Exception):
    """채널 하나만 건너뛰면 되는 오류."""


class FatalApiError(Exception):
    """키 오류·할당량 초과 등 전체를 멈춰야 하는 오류."""


def secret(name):
    """환경 변수(배포: Streamlit Cloud Secrets) → 로컬 .env 순서로 찾는다. 없으면 빈 문자열."""
    if v := os.environ.get(name, "").strip():
        return v
    env = ROOT / ".env"
    for line in env.read_text().splitlines() if env.exists() else []:
        k, _, v = line.partition("=")
        if k.strip() == name:
            return v.strip().strip("'\"")
    return ""


def load_key():
    if key := secret("YOUTUBE_API_KEY"):
        return key
    raise FatalApiError("YOUTUBE_API_KEY가 없습니다. 로컬은 .env, 배포는 Streamlit Cloud의 Secrets에 넣으세요.")


def api(key, endpoint, **params):
    url = API + endpoint + "?" + urllib.parse.urlencode({**params, "key": key})
    try:
        with urllib.request.urlopen(url, timeout=30) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        # URL에 API 키가 들어 있으므로 URL은 출력하지 않는다
        try:
            err = json.load(e)["error"]
            reason, msg = err["errors"][0].get("reason", ""), err.get("message", "")
        except Exception:
            reason, msg = "", ""
        if reason in ("quotaExceeded", "dailyLimitExceeded", "keyInvalid", "forbidden") or e.code in (400, 401):
            raise FatalApiError(f"API 오류({e.code} {reason}): {msg}")
        raise ApiError(f"{e.code} {reason}")


# ── 판별 도우미 ───────────────────────────────────────────
def norm(s):
    return re.sub(r"\s+", "", s or "").lower()


def has_keyword(video, keyword):
    """제목·설명·태그에 키워드가 있는지 (공백 무시)."""
    k = norm(keyword)
    return bool(k) and k in norm(" ".join([video["title"], video["description"], *video["tags"]]))


def fits_format(video, fmt):
    """라이브 = 끝난 라이브 방송(다시보기). 쇼츠·롱폼은 라이브가 아닌 업로드 영상. 0초(방송 전·중)는 모두 제외."""
    live = video.get("live", False)   # 예전 캐시에는 없음
    if fmt == "쇼츠":
        return not live and 0 < video["seconds"] <= SHORTS_MAX_SEC
    if fmt == "롱폼":
        return not live and video["seconds"] > SHORTS_MAX_SEC
    if fmt == "라이브":
        return live and video["seconds"] > 0
    return video["seconds"] > 0


def iso_seconds(d):
    m = re.fullmatch(r"P(?:(\d+)D)?T?(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?", d or "")
    if not m:
        return 0
    dd, h, mi, s = (int(x or 0) for x in m.groups())
    return dd * 86400 + h * 3600 + mi * 60 + s


# ── API 묶음 ──────────────────────────────────────────────
def fetch_videos(key, ids):
    out = []
    for i in range(0, len(ids), 50):
        r = api(key, "videos", part="snippet,statistics,contentDetails,liveStreamingDetails",
                id=",".join(ids[i:i + 50]))
        for v in r.get("items", []):
            st, sn = v.get("statistics", {}), v["snippet"]
            out.append({
                "id": v["id"],
                "channel_id": sn["channelId"],
                "title": sn.get("title", ""),
                "description": sn.get("description", ""),
                "tags": sn.get("tags", []),
                "category": sn.get("categoryId"),
                "published": sn["publishedAt"],
                "seconds": iso_seconds(v["contentDetails"].get("duration")),
                "views": int(st.get("viewCount", 0)),
                "likes": int(st["likeCount"]) if "likeCount" in st else None,
                "comments": int(st["commentCount"]) if "commentCount" in st else None,
                # ponytail: 최초 공개(프리미어)도 liveStreamingDetails가 있어 라이브로 잡힘. 문제되면 길이·제목으로 거름
                "live": "actualStartTime" in v.get("liveStreamingDetails", {}),
            })
    out.sort(key=lambda v: v["published"], reverse=True)
    return out


def search_page(key, keyword, fmt, since, token=None):
    """search.list 한 페이지 → (영상 ID, 다음 페이지 토큰). 100 유닛."""
    params = dict(part="snippet", q=keyword, type="video", maxResults=50, regionCode="KR",
                  relevanceLanguage="ko", publishedAfter=since.strftime("%Y-%m-%dT%H:%M:%SZ"),
                  videoDuration="short" if fmt == "쇼츠" else "any")   # short = 4분 미만, 정확한 길이는 뒤에서 거름
    if fmt == "라이브":
        params["eventType"] = "completed"   # 끝난 라이브 방송만
    if token:
        params["pageToken"] = token
    r = api(key, "search", **params)
    return [it["id"]["videoId"] for it in r.get("items", [])], r.get("nextPageToken")


def live_info(key, cid, now):
    """채널의 라이브 영상(UULV 재생목록, 비공식) → {"count": 최근 50개 중 수, "last": 마지막 라이브 날짜}. 1 유닛, 24시간 캐시."""
    p = CACHE_DIR / f"lv_{cid}.json"
    if (v := _read(p, now)) is not None:
        return v
    try:
        r = api(key, "playlistItems", part="contentDetails", playlistId="UULV" + cid[2:], maxResults=50)
        dates = [it["contentDetails"].get("videoPublishedAt", "") for it in r.get("items", [])]
    except ApiError:          # 라이브가 한 번도 없으면 재생목록이 없다(404)
        dates = []
    v = {"count": len(dates), "last": max(dates)[:10] if dates else None}
    _write(p, now, v)
    return v


MIX_DAYS = 90                 # 롱폼·쇼츠 비율을 볼 기간 (직링크 포맷 판단, 우선순위 A)


def upload_mix(key, cid, now):
    """형식과 상관없는 업로드 현황 → {"long": 최근 90일 롱폼 수, "short": 쇼츠 수, "last": 마지막 업로드 날짜}.

    UULF·UUSH 재생목록(비공식) 최근 50개씩 = 2 유닛, 24시간 캐시. 검색 형식이 쇼츠여도 롱폼 주력인지 알려고 쓴다.
    """
    p = CACHE_DIR / f"mx_{cid}.json"
    if (v := _read(p, now)) is not None:
        return v
    cut = (now - timedelta(days=MIX_DAYS)).isoformat()[:10]
    out, last = {}, []
    for k, pre in (("long", "UULF"), ("short", "UUSH")):
        try:
            r = api(key, "playlistItems", part="contentDetails", playlistId=pre + cid[2:], maxResults=50)
            dates = [it["contentDetails"].get("videoPublishedAt", "")[:10] for it in r.get("items", [])]
        except ApiError:      # 그 형식 영상이 한 번도 없으면 재생목록이 없다(404)
            dates = []
        out[k] = sum(d >= cut for d in dates)
        last += [d for d in dates if d]
    v = {**out, "last": max(last) if last else None}
    _write(p, now, v)
    return v


def fetch_channels(key, ids):
    out = {}
    for i in range(0, len(ids), 50):
        r = api(key, "channels", part="snippet,statistics", id=",".join(ids[i:i + 50]))
        for c in r.get("items", []):
            st, sn = c["statistics"], c["snippet"]
            out[c["id"]] = {
                "id": c["id"],
                "title": sn["title"],
                "handle": sn.get("customUrl", ""),
                "thumb": sn.get("thumbnails", {}).get("default", {}).get("url", ""),
                "description": sn.get("description", ""),
                "subs": None if st.get("hiddenSubscriberCount") else int(st.get("subscriberCount", 0)),
            }
    return out


def recent_videos(key, cid, fmt):
    """형식별 재생목록(UUSH·UULF·UULV는 비공식)에서 최근 영상. 안 되면 전체 업로드에서 길이로 거른다."""
    def ids_of(pl):
        try:
            r = api(key, "playlistItems", part="contentDetails", playlistId=pl + cid[2:], maxResults=FETCH_N)
        except ApiError:
            return []
        return [it["contentDetails"]["videoId"] for it in r.get("items", [])]

    # ponytail: UU 대체 경로는 업로드 50개 중 형식에 맞는 것만 남아 적게 잡힐 수 있음. 부족하면 페이지 추가.
    ids = ids_of(PLAYLIST_PREFIX[fmt]) or (ids_of("UU") if fmt != "전체" else [])
    return [v for v in fetch_videos(key, ids) if fits_format(v, fmt)]


def video_comments(key, vid, now):
    """영상 댓글(관련도 순 최대 100개) 본문. 댓글이 꺼져 있으면 빈 목록. 24시간 캐시."""
    p = CACHE_DIR / f"cm_{vid}.json"
    if (texts := _read(p, now)) is not None:
        return texts
    try:
        r = api(key, "commentThreads", part="snippet", videoId=vid, maxResults=COMMENTS_PER_VIDEO,
                order="relevance", textFormat="plainText")
        texts = [it["snippet"]["topLevelComment"]["snippet"]["textDisplay"] for it in r.get("items", [])]
    except ApiError:   # 댓글 꺼짐 등
        texts = []
    _write(p, now, texts)
    return texts


def attach_comments(key, seller, now):
    """조회수 상위 영상 몇 개의 댓글을 seller['comment_texts']에 붙인다 (영상당 1 유닛)."""
    top = sorted(seller["videos"], key=lambda v: -v["views"])[:COMMENT_VIDEOS]
    seller["comment_texts"] = [t for v in top for t in video_comments(key, v["id"], now)]
    return seller


# ── 캐시 ──────────────────────────────────────────────────
def _read(p, now, ttl=CACHE_TTL):
    if not p.exists():
        return None
    data = json.loads(p.read_text())
    if ttl and now - datetime.fromisoformat(data["fetched_at"]) >= ttl:
        return None
    return data["value"]


def _write(p, now, value):
    CACHE_DIR.mkdir(exist_ok=True)
    p.write_text(json.dumps({"fetched_at": now.isoformat(), "value": value}, ensure_ascii=False))


def clean_cache(now):
    for p in CACHE_DIR.glob("*.json"):
        if now - datetime.fromtimestamp(p.stat().st_mtime, timezone.utc) > CACHE_MAX_AGE:
            p.unlink()


def _channel_path(cid, fmt):
    return CACHE_DIR / f"ch_{PLAYLIST_PREFIX[fmt]}_{cid}.json"


# ── 셀러 찾기 ─────────────────────────────────────────────
def find_sellers(key, keyword, fmt, period_days, min_subs, max_subs, now,
                 log=lambda m: None, progress=lambda i, n: None, exclude_news=True):
    """키워드 영상을 올린 채널 → [{채널 정보, videos: 최근 영상, hits: 키워드 영상}]. fmt: FORMATS 중 하나."""
    CACHE_DIR.mkdir(exist_ok=True)
    clean_cache(now)
    since = now - timedelta(days=period_days)

    # 1~2. 검색 → 영상 상세 → 키워드·형식 확인 (같은 조건은 24시간 재사용)
    #      조건(구독자 범위·언론사 아님)에 맞는 채널이 TARGET_CHANNELS개 모일 때까지 페이지를 넘긴다
    qkey = hashlib.sha1(f"{norm(keyword)}|{fmt}|{period_days}|{min_subs}|{max_subs}|{exclude_news}".encode()).hexdigest()[:16]
    qpath = CACHE_DIR / f"q_{qkey}.json"
    hits = _read(qpath, now)
    if hits is None:
        hits, token, infos = [], None, {}
        for page in range(MAX_SEARCH_PAGES):
            ids, token = search_page(key, keyword, fmt, since, token)
            hits += [v for v in fetch_videos(key, ids) if has_keyword(v, keyword) and fits_format(v, fmt)]
            new = list({v["channel_id"] for v in hits} - infos.keys())
            infos |= fetch_channels(key, new)
            ok = [c for c in infos.values() if c["subs"] is not None and min_subs <= c["subs"] <= max_subs
                  and not (exclude_news and detect.is_news_profile(c))]
            if len(ok) >= TARGET_CHANNELS or not token:
                break
        log(f"유튜브 검색 {page + 1}페이지 (조건에 맞는 채널 {len(ok)}개)")
        _write(qpath, now, hits)
    hits_by_ch = {}
    for v in hits:
        hits_by_ch.setdefault(v["channel_id"], []).append(v)

    # 6. 셀러 풀: 예전에 받은 채널 중 최근 영상에 키워드 영상이 있는 채널도 후보로
    for p in CACHE_DIR.glob(f"ch_{PLAYLIST_PREFIX[fmt]}_*.json"):
        ch = _read(p, now, ttl=None)
        if ch and ch["id"] not in hits_by_ch and any(
                has_keyword(v, keyword) and datetime.fromisoformat(v["published"]) >= since for v in ch["videos"]):
            hits_by_ch[ch["id"]] = []
    log(f"키워드 영상을 올린 채널 {len(hits_by_ch)}개")

    return _build(key, hits_by_ch, keyword, fmt, since, now, log, progress,
                  subs_range=(min_subs, max_subs), exclude_news=exclude_news, commerce_only=fmt == "라이브")


# ── 올린 셀러 목록 ─────────────────────────────────────────
MAX_UPLOAD = 100              # 한 번에 분석하는 최대 채널 수 (채널당 약 3 유닛 + 댓글)
CHANNEL_ID_RE = re.compile(r"UC[\w-]{22}")
HANDLE_URL_RE = re.compile(r"youtube\.com/(@[^/?#\s]+)")
USER_URL_RE = re.compile(r"youtube\.com/user/([^/?#\s]+)")


def parse_channel_refs(cells):
    """파일의 칸들 → [("id", UC…) | ("handle", @…) | ("user", 이름)] (중복 제거, 나온 순서).

    채널 ID·채널 주소(/channel/, /@핸들, /user/)·칸 전체가 @핸들인 것만 읽는다. 이메일의 @는 무시한다.
    """
    refs = []
    for cell in cells:
        t = urllib.parse.unquote(str(cell or "")).strip()
        refs += [("id", m) for m in CHANNEL_ID_RE.findall(t)]
        refs += [("handle", m) for m in HANDLE_URL_RE.findall(t)]
        refs += [("user", m) for m in USER_URL_RE.findall(t)]
        if re.fullmatch(r"@[^\s@/]+", t):
            refs.append(("handle", t))
    return list(dict.fromkeys(refs))


def refs_from_rows(rows):
    """파일의 줄들 → 채널 참조(parse_channel_refs와 같은 형식).

    - '플랫폼' 열이 있으면 그 칸이 유튜브인 줄만 읽는다(인스타·틱톡 줄의 @계정을 유튜브 핸들로 잘못 찾지 않게).
    - 줄에 유튜브 주소가 있으면 그 주소만 쓴다(같은 줄의 '@인스타계정' 칸은 무시). 없을 때만 @핸들 칸을 읽는다.
    """
    head = next((r for r in rows if any(r)), [])
    pc = next((i for i, h in enumerate(head) if "플랫폼" in h or "platform" in h.lower()), None)
    refs = []
    for r in rows:
        if pc is not None and r is not head and pc < len(r) and r[pc] and not (
                "유튜브" in r[pc] or "youtube" in r[pc].lower()):
            continue
        urls = [c for c in r if "youtube.com" in c or "youtu.be" in c]
        refs += parse_channel_refs(urls) or parse_channel_refs(r)
    return list(dict.fromkeys(refs))


def resolve_channels(key, refs):
    """@핸들·/user/ 이름 → 채널 ID (1 유닛씩). 반환: (채널 ID 목록, 못 찾은 것 목록)."""
    ids, missing = [], []
    for kind, v in refs:
        if kind == "id":
            ids.append(v)
            continue
        try:
            r = api(key, "channels", part="id", **({"forHandle": v} if kind == "handle" else {"forUsername": v}))
        except ApiError:
            r = {}
        if r.get("items"):
            ids.append(r["items"][0]["id"])
        else:
            missing.append(v)
    return list(dict.fromkeys(ids)), missing


def upload_sellers(key, cids, keyword, fmt, period_days, now, log=lambda m: None, progress=lambda i, n: None):
    """올린 채널들 → 셀러 (find_sellers와 같은 형태). 검색은 하지 않고, 키워드 영상은 최근 영상에서 찾는다.

    사용자가 고른 채널이라 구독자 범위·언론사·라이브커머스 필터는 쓰지 않는다.
    """
    CACHE_DIR.mkdir(exist_ok=True)
    clean_cache(now)
    return _build(key, {cid: [] for cid in cids}, keyword, fmt, now - timedelta(days=period_days), now, log, progress)


def _build(key, hits_by_ch, keyword, fmt, since, now, log, progress,
           subs_range=None, exclude_news=False, commerce_only=False):
    """채널 → 채널 정보·최근 영상·키워드 영상을 붙인 셀러 목록 (§4.1 3~4단계, 필터 포함)."""
    # 3. 채널 정보 (캐시가 오래된 것만 새로 받음) → 구독자 범위로 거름
    cached = {cid: _read(_channel_path(cid, fmt), now) for cid in hits_by_ch}
    info = fetch_channels(key, [cid for cid, c in cached.items() if c is None])
    sellers = []
    gone = [cid for cid in hits_by_ch if not (cached[cid] or info.get(cid))]
    if gone:
        log(f"찾을 수 없는 채널 {len(gone)}개 (삭제·비공개?): " + ", ".join(gone[:5]))
    targets = [cid for cid in hits_by_ch if cid not in gone]
    if subs_range:
        lo, hi = subs_range
        targets = [cid for cid in targets if (c := cached[cid] or info[cid])["subs"] is not None and lo <= c["subs"] <= hi]
        if skipped := len(hits_by_ch) - len(gone) - len(targets):
            log(f"구독자 범위 밖이거나 구독자 수를 숨긴 채널 {skipped}개 제외")
    news, not_commerce = [], []
    if exclude_news:   # 이름·설명으로 먼저 거른다 (최근 영상 받는 비용 절약)
        news = [c["title"] for cid in targets if detect.is_news_profile(c := cached[cid] or info[cid])]
        targets = [cid for cid in targets if not detect.is_news_profile(cached[cid] or info[cid])]

    # 4. 최근 영상
    for i, cid in enumerate(targets, 1):
        progress(i, len(targets))
        ch = cached[cid]
        if ch is None:
            try:
                ch = {**info[cid], "videos": recent_videos(key, cid, fmt)}
            except ApiError as e:
                log(f"{info[cid]['title']}: 최근 영상을 받지 못해 건너뜀 ({e})")
                continue
            _write(_channel_path(cid, fmt), now, ch)
        seen = {v["id"] for v in hits_by_ch[cid]}
        recent_hits = [v for v in ch["videos"] if has_keyword(v, keyword) and v["id"] not in seen
                       and datetime.fromisoformat(v["published"]) >= since]
        if exclude_news and detect.is_news(ch, ch["videos"]):
            news.append(ch["title"])
            continue
        if commerce_only and not detect.is_live_commerce(ch["videos"]):
            not_commerce.append(ch["title"])
            continue
        sellers.append({**ch, "hits": hits_by_ch[cid] + recent_hits,
                        "live": live_info(key, cid, now),     # 라이브 영상 유무 (§3 라이브 필터)
                        "mix": upload_mix(key, cid, now)})    # 롱폼·쇼츠 비율, 마지막 업로드 (우선순위 등급)
    if not_commerce:
        log(f"라이브에서 판매하지 않는 채널 {len(not_commerce)}개 제외(라이브커머스 셀러만): "
            + ", ".join(not_commerce[:10]) + (" 외" if len(not_commerce) > 10 else ""))
    if news:
        log(f"언론사·방송사로 보이는 채널 {len(news)}개 제외: " + ", ".join(news[:10]) + (" 외" if len(news) > 10 else ""))
    return sellers
