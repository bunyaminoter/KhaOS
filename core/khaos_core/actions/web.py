"""Safe web URL launching and search actions."""

from __future__ import annotations

import json
import re
import urllib.request
from typing import Any, Literal
from urllib.parse import parse_qs, quote, quote_plus, urlparse

from pydantic import Field

from khaos_core.actions.context import ActionContext
from khaos_core.actions.registry import ActionParams, action

SearchEngine = Literal["google", "youtube", "spotify", "wikipedia"]
_YT_VIDEO_ID_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")
_YT_GENERIC_WORDS = {"youtube", "video", "videoyu", "şarkı", "şarkısını", "müzik", "aç", "çal", "oynat"}


class OpenUrlParams(ActionParams):
    """Parameters for web.open_url."""

    url: str = Field(min_length=1, max_length=2000, description="HTTP or HTTPS URL to open.")


class WebSearchParams(ActionParams):
    """Parameters for web.search."""

    query: str = Field(min_length=1, max_length=500, description="Search query text.")
    engine: SearchEngine = Field(
        default="google",
        description="Search engine: google, youtube, spotify, or wikipedia.",
    )


class YouTubePlayParams(ActionParams):
    """Parameters for web.youtube_play."""

    query: str = Field(min_length=1, max_length=500, description="Song or video name to search and play on YouTube.")


def _normalize_http_url(raw_url: str) -> str:
    candidate = raw_url.strip()
    if not candidate:
        raise ValueError("URL cannot be empty")
    if "://" not in candidate:
        if ":" in candidate.split("/", 1)[0]:
            raise ValueError(f"Only http/https URLs are allowed: {raw_url!r}")
        candidate = f"https://{candidate}"
    parsed = urlparse(candidate)
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.netloc:
        raise ValueError(f"Only http/https URLs are allowed: {raw_url!r}")

    host = (parsed.hostname or "").lower()
    if (host == "youtube.com" or host.endswith(".youtube.com")) and parsed.path.rstrip("/") == "/watch":
        vid = (parse_qs(parsed.query).get("v") or [""])[0]
        if not _YT_VIDEO_ID_RE.match(vid):
            raise ValueError("Geçersiz YouTube video linki; şarkı veya video açmak için web.youtube_play kullanın.")
    return candidate


def _youtube_video_from_html(html: str, query: str) -> str | None:
    """Only select a normal search result whose visible title matches the query."""
    marker = re.search(r"(?:var\s+ytInitialData\s*=|window\[\"ytInitialData\"\]\s*=)\s*", html)
    if marker is None:
        return None
    try:
        data, _ = json.JSONDecoder().raw_decode(html[marker.end():])
    except (ValueError, TypeError):
        return None
    query_words = [w for w in re.findall(r"\w+", query.casefold()) if len(w) > 2 and w not in _YT_GENERIC_WORDS]
    if not query_words:
        return None

    def visit(node: Any):
        if isinstance(node, dict):
            renderer = node.get("videoRenderer")
            if isinstance(renderer, dict):
                yield renderer
            for value in node.values():
                yield from visit(value)
        elif isinstance(node, list):
            for value in node:
                yield from visit(value)

    for renderer in visit(data):
        video_id = renderer.get("videoId")
        title = " ".join(
            str(run.get("text") or "") for run in (renderer.get("title", {}).get("runs") or [])
            if isinstance(run, dict)
        )
        title_words = set(re.findall(r"\w+", title.casefold()))
        title_compact = "".join(re.findall(r"\w+", title.casefold()))
        navigation = renderer.get("navigationEndpoint") or {}
        target_url = str((navigation.get("commandMetadata") or {}).get("webCommandMetadata", {}).get("url") or "")
        matched_words = sum(
            (w in title_words or (len(w) >= 4 and w in title_compact))
            for w in query_words
        )
        if (
            isinstance(video_id, str)
            and _YT_VIDEO_ID_RE.fullmatch(video_id)
            and "/shorts/" not in target_url
            and matched_words >= max(1, (len(query_words) + 1) // 2)
        ):
            return video_id
    return None


def _find_first_youtube_video(query: str, *, timeout_s: float = 5.0) -> str | None:
    """Fetch YouTube search results and select only a title matching normal video."""
    search_url = f"https://www.youtube.com/results?search_query={quote_plus(query)}"
    req = urllib.request.Request(
        search_url,
        headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
            "Accept-Language": "tr-TR,tr;q=0.9,en;q=0.8",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            html = resp.read(1_500_000).decode("utf-8", errors="ignore")
    except Exception:
        return None

    return _youtube_video_from_html(html, query)


@action(
    "web.open_url",
    "Open an exact HTTP/HTTPS homepage or user-provided URL. NEVER guess YouTube watch?v= IDs; use web.youtube_play or web.search instead.",
    OpenUrlParams,
)
def web_open_url(ctx: ActionContext, params: OpenUrlParams) -> dict[str, Any]:
    url = _normalize_http_url(params.url)
    return ctx.system.open_url(url)


@action(
    "web.youtube_play",
    "Search YouTube for a song or video and open the first real matching video.",
    YouTubePlayParams,
)
def web_youtube_play(ctx: ActionContext, params: YouTubePlayParams) -> dict[str, Any]:
    query = params.query.strip()
    if not query or not [w for w in re.findall(r"\w+", query.casefold()) if len(w) > 2 and w not in _YT_GENERIC_WORDS]:
        raise ValueError("Video adı belirtilmedi; hangi videoyu açmamı istediğini söyle.")
    video_id = _find_first_youtube_video(query)
    if video_id:
        url = f"https://www.youtube.com/watch?v={video_id}"
        res = ctx.system.open_url(url)
        return {**res, "query": query, "video_id": video_id, "method": "direct_video"}
    url = f"https://www.youtube.com/results?search_query={quote_plus(query)}"
    res = ctx.system.open_url(url)
    return {**res, "query": query, "video_id": None, "method": "search_fallback"}


def _clean_search_query(raw_query: str) -> str:
    """Strip spoken wrapper prefixes/suffixes ('Google'da ... araştır/araçtır') from search query."""
    q = raw_query.strip().strip("\"'“”‘’")
    if not q:
        return ""
    q = re.sub(
        r"^(?:google|gugıl|wikipedia|vikipedi)(?:['’]?(?:da|de|ta|te|a|e|dan|den|tan|ten))?\s+",
        "",
        q,
        flags=re.IGNORECASE,
    )
    stripped_end = re.sub(
        r"\s+(?:(?:diye\s+)?(?:araştırır|aratır|arar|bakar|yazar)\s+m[ıiuü]s[ıiuü]n(?:\s+lütfen)?|"
        r"(?:diye\s+)?(?:araştır|araçtır|araştırın|araştırsana|arat|aratın|aratsana|ara|arayın|arasana|yaz|yazın|yazsana)(?:\s+lütfen)?)"
        r"[\s.!?]*$",
        "",
        q,
        flags=re.IGNORECASE,
    ).strip(" ,.!?:;\"'")
    if stripped_end:
        q = stripped_end
    return q.strip(" ,.!?:;\"'")


@action(
    "web.search",
    "Search on Google, YouTube, Spotify, or Wikipedia in the browser.",
    WebSearchParams,
)
def web_search(ctx: ActionContext, params: WebSearchParams) -> dict[str, Any]:
    query = _clean_search_query(params.query) if params.engine in {"google", "wikipedia"} else params.query.strip()
    if not query:
        raise ValueError("Search query cannot be empty")

    if params.engine == "youtube":
        url = f"https://www.youtube.com/results?search_query={quote_plus(query)}"
    elif params.engine == "spotify":
        url = f"https://open.spotify.com/search/{quote(query)}"
    elif params.engine == "wikipedia":
        url = f"https://tr.wikipedia.org/wiki/Special:Search?search={quote_plus(query)}"
    else:
        url = f"https://www.google.com/search?q={quote_plus(query)}"

    res = ctx.system.open_url(url)
    return {"engine": params.engine, "query": query, **res}
