"""Safe web URL launching and search actions."""

from __future__ import annotations

from typing import Any, Literal
from urllib.parse import quote, quote_plus, urlparse

from pydantic import Field

from khaos_core.actions.context import ActionContext
from khaos_core.actions.registry import ActionParams, action

SearchEngine = Literal["google", "youtube", "spotify", "wikipedia"]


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
    return candidate


@action("web.open_url", "Open an HTTP or HTTPS URL in the default browser.", OpenUrlParams)
def web_open_url(ctx: ActionContext, params: OpenUrlParams) -> dict[str, Any]:
    url = _normalize_http_url(params.url)
    return ctx.system.open_url(url)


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
