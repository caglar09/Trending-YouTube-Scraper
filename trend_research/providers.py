"""Provider clients; no browser scraping or private endpoints."""
from datetime import datetime, timedelta, timezone
import time
from email.utils import parsedate_to_datetime

from defusedxml import ElementTree
import requests


class ProviderError(RuntimeError):
    pass


class BudgetExhausted(ProviderError):
    pass


def request(session, url, params, *, attempts=3, before_attempt=lambda: None, on_throttle=None, youtube=False):
    # Import lazily: storage depends on provider exceptions.
    from .activity import record
    endpoint=url.rsplit("/",1)[-1]
    details={**params,"provider":"youtube" if youtube else "google_trends","endpoint":endpoint}
    # The logger strictly allowlists metadata; API keys and free-text queries are not persisted.
    for attempt in range(attempts):
        start=time.monotonic()
        try:
            before_attempt()
        except BudgetExhausted:
            record("provider",endpoint,"blocked",start=start,details={**details,"attempt":attempt+1,"reason":"quota"})
            raise
        try:
            response = session.get(url, params=params, timeout=(5, 20))
            status = response.status_code
        except requests.RequestException:
            status = 0
        record("provider",endpoint,"success" if status==200 else "blocked" if status in (403,429) else "error",start=start,http_status=status or None,details={**details,"attempt":attempt+1,**({"reason":"network"} if status==0 else {})})
        if status == 200:
            return response
        # Do not retry explicit quota/rate-limit rejection. Persist a cooldown
        # when configured, and never expose upstream response text or API keys.
        reason=None
        if youtube and status==403:
            try:
                reasons={x.get("reason") for x in response.json().get("error",{}).get("errors",[])}
                if reasons & {"quotaExceeded","dailyLimitExceeded","dailyLimitExceededUnreg"}:
                    reason="daily"
                elif reasons & {"rateLimitExceeded","userRateLimitExceeded"}:
                    reason="rate"
            except (ValueError,AttributeError,TypeError):
                pass
        if status==429 or reason:
            retry_after=0
            try:
                retry_after=int(response.headers.get("Retry-After",0))
            except (ValueError,TypeError):
                try:
                    retry_after=max(0,int((parsedate_to_datetime(response.headers.get('Retry-After'))-datetime.now(timezone.utc)).total_seconds()))
                except (ValueError,TypeError,AttributeError,OverflowError):
                    pass
            if on_throttle: on_throttle(reason or "rate",retry_after)
            raise BudgetExhausted("Provider quota exhausted or rate limited; request stopped")
        if status not in (0, 500, 502, 503, 504) or attempt == attempts - 1:
            raise ProviderError(f"Provider request failed (HTTP {status or 'network error'})")
        time.sleep(2 ** attempt)
    raise ProviderError("Provider request failed")


def count(value):
    # Missing/hidden counts are unknown, not zero.
    try:
        return int(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def video_record(item):
    s, stats = item.get("snippet", {}), item.get("statistics", {})
    thumbs = s.get("thumbnails", {})
    thumbnail = next((thumbs[k].get("url") for k in ("high", "medium", "default") if k in thumbs), None)
    return {
        "video_id": item["id"], "url": "https://www.youtube.com/watch?v=" + item["id"],
        "title": s.get("title"), "description": s.get("description"),
        "published_at": s.get("publishedAt"), "channel_id": s.get("channelId"),
        "channel_title": s.get("channelTitle"), "category_id": s.get("categoryId"),
        "tags": s.get("tags", []), "thumbnail_url": thumbnail,
        "duration": item.get("contentDetails", {}).get("duration"),
        "view_count": count(stats.get("viewCount")), "like_count": count(stats.get("likeCount")),
        "comment_count": count(stats.get("commentCount")),
        "source": "YouTube Data API",
    }


def channel_record(item):
    s, stats = item.get("snippet", {}), item.get("statistics", {})
    return {
        "channel_id": item["id"], "title": s.get("title"),
        "published_at": s.get("publishedAt"), "country": s.get("country"),
        "subscriber_count": None if stats.get("hiddenSubscriberCount") else count(stats.get("subscriberCount")),
        "subscriber_count_hidden": stats.get("hiddenSubscriberCount"),
        "view_count": count(stats.get("viewCount")), "video_count": count(stats.get("videoCount")),
        "source": "YouTube Data API",
    }


class YouTube:
    BASE = "https://www.googleapis.com/youtube/v3/"
    PART = "snippet,statistics,contentDetails"

    def __init__(self, settings, session=None, reserve=None, block=None):
        self.settings = settings
        self.session = session or requests.Session()
        self.reserve = reserve
        self.block = block
        self.calls = {"list": 0, "search": 0}
        self.channel_cache = {}

    def close(self):
        self.session.close()

    def _take(self, method):
        group = "search" if method == "search" else "list"
        cap = self.settings.max_search_requests if group == "search" else self.settings.max_list_requests
        if self.calls[group] >= cap:
            raise BudgetExhausted(f"YouTube {group} request budget exhausted for this run")
        if self.reserve:
            self.reserve(group)
        self.calls[group] += 1

    def get(self, method, **params):
        if not self.settings.api_key:
            raise ProviderError("YOUTUBE_API_KEY is not configured")
        if method not in ("search","videos","channels","i18nRegions","commentThreads","playlistItems"):
            raise ProviderError("Unknown YouTube endpoint quota cost; request blocked")
        group="search" if method=="search" else "list"
        response = request(self.session, self.BASE + method,
                           {**params, "key": self.settings.api_key},
                           before_attempt=lambda: self._take(method), youtube=True,
                           on_throttle=lambda reason,delay: self.block(group if reason=="daily" else "youtube",None if reason=="daily" else max(60,delay)) if self.block else None)
        try:
            data = response.json()
        except ValueError:
            raise ProviderError("Invalid YouTube JSON response") from None
        if not isinstance(data, dict) or "error" in data or not isinstance(data.get("items"), list):
            raise ProviderError("Unexpected YouTube API response")
        return data

    def pages(self, method, **params):
        token = None
        seen = set()
        for _ in range(self.settings.max_pages):
            data = self.get(method, **params, **({"pageToken": token} if token else {}))
            yield from data["items"]
            token = data.get("nextPageToken")
            if not token or token in seen:
                break
            seen.add(token)

    @staticmethod
    def chunks(ids):
        ids = list(dict.fromkeys(x for x in ids if x))
        for index in range(0, len(ids), 50):
            yield ids[index:index + 50]

    def hydrate(self, ids):
        by_id = {}
        for chunk in self.chunks(ids):
            for item in self.get("videos", part=self.PART, id=",".join(chunk))["items"]:
                by_id[item["id"]] = item
        return [by_id[i] for i in dict.fromkeys(ids) if i in by_id]

    def with_channels(self, items):
        rows = [video_record(item) for item in items if item.get("id")]
        missing = [v["channel_id"] for v in rows if v["channel_id"] and v["channel_id"] not in self.channel_cache]
        for chunk in self.chunks(missing):
            data = self.get("channels", part="snippet,statistics", id=",".join(chunk))
            found = {item["id"]: channel_record(item) for item in data["items"]}
            self.channel_cache.update({i: found.get(i) for i in chunk})
        for row in rows:
            row["channel"] = self.channel_cache.get(row["channel_id"])
        return rows

    def chart(self, region, category):
        params = dict(part=self.PART, chart="mostPopular", regionCode=region, maxResults=50)
        if category != "0":
            params["videoCategoryId"] = category
        items = list(self.pages("videos", **params))
        return self.with_channels(items)

    def comments(self, video_id):
        data=self.get("commentThreads",part="snippet",videoId=video_id,maxResults=100,order="relevance",textFormat="plainText")
        return [{"comment_id":x["id"],"text":x["snippet"]["topLevelComment"]["snippet"].get("textDisplay"),"published_at":x["snippet"]["topLevelComment"]["snippet"].get("publishedAt"),"source":"YouTube Data API"} for x in data["items"]]

    def uploads(self, channel_id):
        rows=self.get("channels",part="contentDetails",id=channel_id)["items"]
        if not rows: return []
        playlist=rows[0]["contentDetails"]["relatedPlaylists"]["uploads"]
        items=self.get("playlistItems",part="contentDetails",playlistId=playlist,maxResults=50)["items"]
        return self.with_channels(self.hydrate([x["contentDetails"]["videoId"] for x in items]))

    def search(self, region, keyword, category, *, days=None, order="viewCount", language=None, duration="any"):
        after = datetime.now(timezone.utc) - timedelta(days=days if days is not None else self.settings.search_days)
        params = dict(part="snippet", type="video", q=keyword, regionCode=region,
                      order=order, maxResults=50,
                      publishedAfter=after.isoformat(timespec="seconds").replace("+00:00", "Z"))
        if category != "0":
            params["videoCategoryId"] = category
        if language: params["relevanceLanguage"]=language
        if duration!="any": params["videoDuration"]=duration
        ids = [item.get("id", {}).get("videoId") for item in self.pages("search", **params)]
        return self.with_channels(self.hydrate([i for i in ids if i]))


class GoogleTrends:
    URL = "https://trends.google.com/trending/rss"

    def __init__(self, session=None, reserve=None, block=None):
        self.session = session or requests.Session()
        self.reserve=reserve
        self.block=block
        self.calls=0

    def close(self):
        self.session.close()

    def _take(self):
        if self.reserve: self.reserve("google")
        self.calls+=1

    def trending(self, region):
        response = request(self.session, self.URL, {"geo": region},before_attempt=self._take,
            on_throttle=lambda reason,delay: self.block("google",max(900,delay)) if self.block else None)
        try:
            root = ElementTree.fromstring(response.content)
        except (ElementTree.ParseError, ValueError):
            raise ProviderError("Invalid Google Trends RSS response") from None
        if root.tag != "rss" or root.find("channel") is None:
            raise ProviderError("Unexpected Google Trends RSS response")
        rows = []
        for item in root.findall("./channel/item"):
            title = (item.findtext("title") or "").strip()
            if not title:
                continue
            traffic = next((c.text for c in item if c.tag.split("}")[-1] == "approx_traffic"), None)
            rows.append({
                "keyword": title, "approx_traffic": traffic, "published_at": item.findtext("pubDate"),
                "source": "Google Trends", "source_url": "https://trends.google.com/trending?geo=" + region,
            })
        return rows
