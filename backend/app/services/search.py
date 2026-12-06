"""Web search service backed by DuckDuckGo via the `ddgs` package."""

import logging
import re
from collections.abc import Callable
from typing import Any
from urllib.parse import unquote, urlsplit, urlunsplit

from ddgs import DDGS
from ddgs.exceptions import DDGSException, TimeoutException
from pydantic import BaseModel, ConfigDict

from app.diagnostics import get_http_status_code, request_id_context

logger = logging.getLogger(__name__)

DEFAULT_MAX_RESULTS = 5
MAX_RESULTS_LIMIT = 5
DEFAULT_TIMEOUT_SECONDS = 30
ALLOWED_SCHEMES = frozenset({"http", "https"})
FALLBACK_MAX_WORDS = 6

# (host, path): ad and click-tracking redirects. They never lead to a real
# source page, so they are dropped. Hosts match subdomains; paths match the
# exact path or anything below it.
AD_REDIRECTS = (
    ("bing.com", "/aclick"),
    ("bing.com", "/ck"),
    ("duckduckgo.com", "/y.js"),
    ("duckduckgo.com", "/l"),
    ("google.com", "/aclk"),
    ("google.com", "/url"),
    ("googleadservices.com", ""),
    ("doubleclick.net", ""),
)

RawResult = dict[str, Any]
TextSearchFn = Callable[[str, int], list[RawResult]]


class SearchError(Exception):
    """Base class for search failures."""


class InvalidSearchQueryError(SearchError):
    """The query or result count supplied by the caller is invalid."""


class SearchTimeoutError(SearchError):
    """The search provider did not respond in time."""


class SearchProviderError(SearchError):
    """The provider failed: network problem, rate limit, or unexpected error."""


class SearchResult(BaseModel):
    """A normalized web search result."""

    model_config = ConfigDict(frozen=True)

    title: str
    url: str
    snippet: str


class SearchService:
    """Run web searches and return normalized results.

    The provider call is injectable (`text_search`) so tests can mock it
    without touching the network.
    """

    def __init__(
        self,
        text_search: TextSearchFn | None = None,
        timeout: int = DEFAULT_TIMEOUT_SECONDS,
    ) -> None:
        self._timeout = timeout
        self._text_search = text_search or self._ddgs_text_search

    def search(
        self, query: str, max_results: int = DEFAULT_MAX_RESULTS
    ) -> list[SearchResult]:
        """Search the web for `query`, returning at most 5 usable results.

        Ads, non-HTTP(S) and duplicate URLs are dropped. If the query yields no
        usable result, up to two simplified fallback queries are tried in order
        (at most 3 provider calls). Provider errors are never swallowed: they
        raise immediately, including from a fallback call.
        """
        clean_query = self._validate_query(query)
        limit = self._validate_limit(max_results)
        for attempt_number, attempt_query in enumerate(
            [clean_query, *self._fallback_queries(clean_query)], start=1
        ):
            raw_results = self._fetch(attempt_query, limit)
            results = self._normalize_all(raw_results, limit)
            logger.info(
                "event=search_attempt_completed request_id=%s attempt=%d "
                "raw_results=%d usable_results=%d",
                request_id_context.get(),
                attempt_number,
                len(raw_results),
                len(results),
            )
            if results:
                return results
        return []

    def _ddgs_text_search(self, query: str, limit: int) -> list[RawResult]:
        return DDGS(timeout=self._timeout).text(query, max_results=limit)

    def _fetch(self, query: str, limit: int) -> list[RawResult]:
        try:
            return self._text_search(query, limit) or []
        except (TimeoutException, TimeoutError) as exc:
            logger.warning(
                "event=search_provider_failed request_id=%s exception_class=%s "
                "status_code=%s",
                request_id_context.get(),
                type(exc).__name__,
                get_http_status_code(exc),
            )
            raise SearchTimeoutError("The search provider timed out.") from exc
        except DDGSException as exc:
            if "no results" in str(exc).lower():
                logger.warning(
                    "event=search_provider_empty exception_class=%s",
                    type(exc).__name__,
                )
                return []
            logger.warning(
                "event=search_provider_failed request_id=%s exception_class=%s "
                "status_code=%s",
                request_id_context.get(),
                type(exc).__name__,
                get_http_status_code(exc),
            )
            raise SearchProviderError("The search provider returned an error.") from exc
        except OSError as exc:
            logger.warning(
                "event=search_provider_failed request_id=%s exception_class=%s "
                "status_code=%s",
                request_id_context.get(),
                type(exc).__name__,
                get_http_status_code(exc),
            )
            raise SearchProviderError("A network error occurred during search.") from exc
        except Exception as exc:
            logger.warning(
                "event=search_provider_failed request_id=%s exception_class=%s "
                "status_code=%s",
                request_id_context.get(),
                type(exc).__name__,
                get_http_status_code(exc),
            )
            raise SearchProviderError("An unexpected search error occurred.") from exc

    @staticmethod
    def _fallback_queries(query: str) -> list[str]:
        """Deterministic simpler variants: punctuation removed, then first 6 words."""
        cleaned = " ".join(re.sub(r"[^\w\s\u200c]", " ", query).split())
        shortened = " ".join(cleaned.split()[:FALLBACK_MAX_WORDS])
        fallbacks: list[str] = []
        for candidate in (cleaned, shortened):
            if candidate and candidate != query and candidate not in fallbacks:
                fallbacks.append(candidate)
        return fallbacks

    @staticmethod
    def _validate_query(query: str) -> str:
        clean_query = (query or "").strip()
        if not clean_query:
            raise InvalidSearchQueryError("Search query must not be empty.")
        return clean_query

    @staticmethod
    def _validate_limit(max_results: int) -> int:
        if max_results < 1:
            raise InvalidSearchQueryError("max_results must be at least 1.")
        return min(max_results, MAX_RESULTS_LIMIT)

    @classmethod
    def _normalize_all(
        cls, raw_results: list[RawResult], limit: int
    ) -> list[SearchResult]:
        results: list[SearchResult] = []
        seen: set[tuple[str, int | None, str, str]] = set()
        for item in raw_results:
            result = cls._normalize(item)
            if result is None:
                continue
            key = _url_key(result.url)
            if key in seen:
                continue
            seen.add(key)
            results.append(result)
            if len(results) == limit:
                break
        return results

    @staticmethod
    def _normalize(item: object) -> SearchResult | None:
        if not isinstance(item, dict):
            return None
        url = _clean_url(str(item.get("href") or item.get("url") or ""))
        if url is None:
            return None
        return SearchResult(
            title=str(item.get("title") or "").strip(),
            url=url,
            snippet=str(item.get("body") or item.get("snippet") or "").strip(),
        )


def _clean_url(raw: str) -> str | None:
    """Return a safe http(s) URL without fragment, or None if it must be dropped."""
    url = raw.strip()
    if not url or any(ch.isspace() or ch < " " or ch == "\x7f" for ch in url):
        return None
    try:
        parts = urlsplit(url)
        host = parts.hostname
        _ = parts.port  # raises ValueError for an invalid port
    except ValueError:
        return None
    if parts.scheme not in ALLOWED_SCHEMES or not host:
        return None
    if parts.username is not None or parts.password is not None:
        return None
    if _is_ad_redirect(host, parts.path):
        return None
    if parts.fragment:
        url = urlunsplit(parts._replace(fragment=""))
    return url


def _is_ad_redirect(host: str, path: str) -> bool:
    host = host.lower().rstrip(".")
    path = unquote(path).lower()
    return any(
        (host == ad_host or host.endswith("." + ad_host))
        and (path == ad_path or path.startswith(ad_path + "/"))
        for ad_host, ad_path in AD_REDIRECTS
    )


def _url_key(url: str) -> tuple[str, int | None, str, str]:
    """Identity for de-duplication: ignores scheme, 'www.', default port, trailing slash.

    A port is only dropped when it is the default of the URL's own scheme
    (http:80, https:443); `http://x:443` and `https://x:80` keep their port.
    """
    parts = urlsplit(url)
    host = (parts.hostname or "").removeprefix("www.")
    default_port = {"http": 80, "https": 443}.get(parts.scheme)
    port = None if parts.port == default_port else parts.port
    return host, port, parts.path.rstrip("/"), parts.query
