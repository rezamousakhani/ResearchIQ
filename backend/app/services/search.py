"""Web search service backed by DuckDuckGo via the `ddgs` package."""

from collections.abc import Callable
from typing import Any

from ddgs import DDGS
from ddgs.exceptions import DDGSException, TimeoutException
from pydantic import BaseModel, ConfigDict

DEFAULT_MAX_RESULTS = 5
MAX_RESULTS_LIMIT = 5
DEFAULT_TIMEOUT_SECONDS = 30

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
        """Search the web for `query`, returning at most 5 results."""
        clean_query = self._validate_query(query)
        limit = self._validate_limit(max_results)
        raw_results = self._fetch(clean_query, limit)
        return self._normalize_all(raw_results, limit)

    def _ddgs_text_search(self, query: str, limit: int) -> list[RawResult]:
        return DDGS(timeout=self._timeout).text(query, max_results=limit)

    def _fetch(self, query: str, limit: int) -> list[RawResult]:
        try:
            return self._text_search(query, limit) or []
        except (TimeoutException, TimeoutError) as exc:
            raise SearchTimeoutError("The search provider timed out.") from exc
        except DDGSException as exc:
            if "no results" in str(exc).lower():
                return []
            raise SearchProviderError("The search provider returned an error.") from exc
        except OSError as exc:
            raise SearchProviderError("A network error occurred during search.") from exc
        except Exception as exc:
            raise SearchProviderError("An unexpected search error occurred.") from exc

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
        results = (cls._normalize(item) for item in raw_results)
        return [r for r in results if r is not None][:limit]

    @staticmethod
    def _normalize(item: object) -> SearchResult | None:
        if not isinstance(item, dict):
            return None
        url = str(item.get("href") or item.get("url") or "").strip()
        if not url:
            return None
        return SearchResult(
            title=str(item.get("title") or "").strip(),
            url=url,
            snippet=str(item.get("body") or item.get("snippet") or "").strip(),
        )
