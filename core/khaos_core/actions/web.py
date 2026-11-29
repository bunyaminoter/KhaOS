"""Safe web URL launching and search actions."""

from __future__ import annotations

import re
import urllib.request
from typing import Any, Literal
from urllib.parse import parse_qs, quote, quote_plus, urlparse

from pydantic import Field

from khaos_core.actions.context import ActionContext
from khaos_core.actions.registry import ActionParams, action

SearchEngine = Literal["google", "youtube", "spotify", "wikipedia"]
_YT_VIDEO_ID_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")
_YT_RENDERER_ID_RE = re.compile(r'"videoRenderer"\s*:\s*\{\s*"videoId"\s*:\s*"([A-Za-z0-9_-]{11})"')
_YT_ANY_ID_RE = re.compile(r'"videoId"\s*:\s*"([A-Za-z0-9_-]{11})"')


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
    if host.endswith("youtube.com") and parsed.path.rstrip("/") == "/watch":
        vid = (parse_qs(parsed.query).get("v") or [""])[0]
        if not _YT_VIDEO_ID_RE.match(vid):
            raise ValueError("Geçersiz YouTube video linki; şarkı veya video açmak için web.youtube_play kullanın.")
    return candidate


def _find_first_youtube_video(query: str, *, timeout_s: float = 5.0) -> str | None:
    """Fetch YouTube search results page and extract the top real 11-char videoId."""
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

    m = _YT_RENDERER_ID_RE.search(html)
    if m:
        return m.group(1)
    m2 = _YT_ANY_ID_RE.search(html)
    return m2.group(1) if m2 else None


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
    if not query:
        raise ValueError("Search query cannot be empty")
    video_id = _find_first_youtube_video(query)
    if video_id:
        url = f"https://www.youtube.com/watch?v={video_id}"
        res = ctx.system.open_url(url)
        return {**res, "query": query, "video_id": video_id, "method": "direct_video"}
    url = f"https://www.youtube.com/results?search_query={quote_plus(query)}"
    res = ctx.system.open_url(url)
    return {**res, "query": query, "video_id": None, "method": "search_fallback"}


@action(
    "web.search",
    "Search on Google, YouTube, Spotify, or Wikipedia in the browser.",
    WebSearchParams,
)
def web_search(ctx: ActionContext, params: WebSearchParams) -> dict[str, Any]:
    query = params.query.strip()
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
