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

FETCH_N = 50                  # 채널별로 받는 최근 영상 수
SEARCH_PAGES = 2              # search.list 50개 × 2페이지 = 200 유닛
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


def search_ids(key, keyword, fmt, since):
    """search.list → 영상 ID. 페이지당 100 유닛."""
    ids, token = [], None
    for _ in range(SEARCH_PAGES):
        params = dict(part="snippet", q=keyword, type="video", maxResults=50, regionCode="KR",
                      relevanceLanguage="ko", publishedAfter=since.strftime("%Y-%m-%dT%H:%M:%SZ"),
                      videoDuration="short" if fmt == "쇼츠" else "any")   # short = 4분 미만, 정확한 길이는 뒤에서 거름
        if fmt == "라이브":
            params["eventType"] = "completed"   # 끝난 라이브 방송만
        if token:
            params["pageToken"] = token
        r = api(key, "search", **params)
        ids += [it["id"]["videoId"] for it in r.get("items", [])]
        token = r.get("nextPageToken")
        if not token:
            break
    return ids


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
                 log=lambda m: None, progress=lambda i, n: None):
    """키워드 영상을 올린 채널 → [{채널 정보, videos: 최근 영상, hits: 키워드 영상}]. fmt: FORMATS 중 하나."""
    CACHE_DIR.mkdir(exist_ok=True)
    clean_cache(now)
    since = now - timedelta(days=period_days)

    # 1~2. 검색 → 영상 상세 → 키워드·형식 확인 (같은 조건은 24시간 재사용)
    qkey = hashlib.sha1(f"{norm(keyword)}|{fmt}|{period_days}".encode()).hexdigest()[:16]
    qpath = CACHE_DIR / f"q_{qkey}.json"
    hits = _read(qpath, now)
    if hits is None:
        found = fetch_videos(key, search_ids(key, keyword, fmt, since))
        hits = [v for v in found if has_keyword(v, keyword) and fits_format(v, fmt)]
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

    # 3. 채널 정보 (캐시가 오래된 것만 새로 받음) → 구독자 범위로 거름
    cached = {cid: _read(_channel_path(cid, fmt), now) for cid in hits_by_ch}
    info = fetch_channels(key, [cid for cid, c in cached.items() if c is None])
    sellers = []
    targets = [cid for cid in hits_by_ch
               if (c := cached[cid] or info.get(cid)) and c["subs"] is not None
               and min_subs <= c["subs"] <= max_subs]
    skipped = len(hits_by_ch) - len(targets)
    if skipped:
        log(f"구독자 범위 밖이거나 구독자 수를 숨긴 채널 {skipped}개 제외")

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
        sellers.append({**ch, "hits": hits_by_ch[cid] + recent_hits})
    return sellers
