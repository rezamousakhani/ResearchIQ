"""Search service tests. All provider calls are mocked; no internet needed."""

import pytest
from ddgs.exceptions import DDGSException, TimeoutException

from app.services import search as search_module
from app.services.search import (
    InvalidSearchQueryError,
    SearchProviderError,
    SearchResult,
    SearchService,
    SearchTimeoutError,
)


def make_raw(count: int) -> list[dict[str, str]]:
    return [
        {"title": f"Title {i}", "href": f"https://example.com/{i}", "body": f"Body {i}"}
        for i in range(count)
    ]


def raising(exc: Exception):
    def fake(query: str, limit: int):
        raise exc

    return fake


def test_normalizes_provider_fields() -> None:
    service = SearchService(text_search=lambda q, n: make_raw(1))

    results = service.search("python")

    assert results == [
        SearchResult(title="Title 0", url="https://example.com/0", snippet="Body 0")
    ]


def test_accepts_alternate_field_names_and_strips_whitespace() -> None:
    raw = [{"title": "  T  ", "url": " https://a.io ", "snippet": " S "}]
    service = SearchService(text_search=lambda q, n: raw)

    assert service.search("x") == [SearchResult(title="T", url="https://a.io", snippet="S")]


def test_default_max_results_is_five() -> None:
    calls: list[tuple[str, int]] = []

    def fake(query: str, limit: int):
        calls.append((query, limit))
        return make_raw(5)

    results = SearchService(text_search=fake).search("  python  ")

    assert calls == [("python", 5)]
    assert len(results) == 5


def test_max_results_is_capped_at_five() -> None:
    calls: list[int] = []

    def fake(query: str, limit: int):
        calls.append(limit)
        return make_raw(10)

    results = SearchService(text_search=fake).search("python", max_results=50)

    assert calls == [5]
    assert len(results) == 5


def test_lower_max_results_is_respected() -> None:
    service = SearchService(text_search=lambda q, n: make_raw(5))

    assert len(service.search("python", max_results=2)) == 2


@pytest.mark.parametrize("bad", [0, -1])
def test_invalid_max_results_raises(bad: int) -> None:
    service = SearchService(text_search=lambda q, n: make_raw(1))

    with pytest.raises(InvalidSearchQueryError):
        service.search("python", max_results=bad)


@pytest.mark.parametrize("query", ["", "   ", "\n\t"])
def test_empty_query_raises_without_calling_provider(query: str) -> None:
    called = False

    def fake(q: str, n: int):
        nonlocal called
        called = True
        return []

    with pytest.raises(InvalidSearchQueryError):
        SearchService(text_search=fake).search(query)

    assert called is False


def test_skips_malformed_results() -> None:
    raw = [{"title": "No URL", "body": "x"}, "not-a-dict", *make_raw(1)]
    service = SearchService(text_search=lambda q, n: raw)

    results = service.search("python")

    assert [r.url for r in results] == ["https://example.com/0"]


def test_no_results_returns_empty_list() -> None:
    assert SearchService(text_search=lambda q, n: []).search("python") == []
    assert SearchService(text_search=lambda q, n: None).search("python") == []


def test_provider_no_results_exception_returns_empty_list() -> None:
    service = SearchService(text_search=raising(DDGSException("No results found.")))

    assert service.search("python") == []


@pytest.mark.parametrize("exc", [TimeoutException("slow"), TimeoutError("slow")])
def test_timeout_maps_to_search_timeout_error(exc: Exception) -> None:
    service = SearchService(text_search=raising(exc))

    with pytest.raises(SearchTimeoutError):
        service.search("python")


def test_network_error_maps_to_provider_error() -> None:
    service = SearchService(text_search=raising(ConnectionError("down")))

    with pytest.raises(SearchProviderError, match="network"):
        service.search("python")


def test_provider_exception_maps_to_provider_error() -> None:
    service = SearchService(text_search=raising(DDGSException("rate limited")))

    with pytest.raises(SearchProviderError):
        service.search("python")


def test_unexpected_error_is_wrapped_and_chained() -> None:
    original = RuntimeError("boom")
    service = SearchService(text_search=raising(original))

    with pytest.raises(SearchProviderError, match="unexpected") as info:
        service.search("python")

    assert info.value.__cause__ is original


def test_default_provider_uses_ddgs_with_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict[str, object] = {}

    class FakeDDGS:
        def __init__(self, timeout: int) -> None:
            seen["timeout"] = timeout

        def text(self, query: str, max_results: int):
            seen["query"] = query
            seen["max_results"] = max_results
            return make_raw(2)

    monkeypatch.setattr(search_module, "DDGS", FakeDDGS)

    results = SearchService(timeout=7).search("python", max_results=3)

    assert seen == {"timeout": 7, "query": "python", "max_results": 3}
    assert len(results) == 2


def test_default_timeout_is_thirty_seconds(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict[str, object] = {}

    class FakeDDGS:
        def __init__(self, timeout: int) -> None:
            seen["timeout"] = timeout

        def text(self, query: str, max_results: int):
            return make_raw(1)

    monkeypatch.setattr(search_module, "DDGS", FakeDDGS)

    SearchService().search("python")

    assert search_module.DEFAULT_TIMEOUT_SECONDS == 30
    assert seen["timeout"] == 30
