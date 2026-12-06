"""Search service tests. All provider calls are mocked; no internet needed."""

import logging
from unittest.mock import Mock

import httpx
import pytest
from ddgs.exceptions import DDGSException, TimeoutException

from app.diagnostics import request_id_context
from app.services import search as search_module
from app.services.extraction import ExtractedPage, PageExtractor
from app.services.research import ResearchService, SourceStatus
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


def test_search_logs_counts_without_sensitive_values(caplog: pytest.LogCaptureFixture) -> None:
    sensitive_values = (
        "SENSITIVE_QUERY",
        "SENSITIVE_PAGE_TITLE",
        "SENSITIVE_PAGE_CONTENT",
        "https://example.com/private?token=SENSITIVE_URL",
    )
    raw = [
        {"title": sensitive_values[1], "href": sensitive_values[3], "body": sensitive_values[2]},
        {"title": "Invalid", "href": "javascript:void(0)", "body": ""},
    ]

    with caplog.at_level(logging.INFO, logger="app.services.search"):
        SearchService(text_search=lambda q, n: raw).search(sensitive_values[0])

    assert (
        "event=search_attempt_completed request_id=- attempt=1 "
        "raw_results=2 usable_results=1"
        in caplog.text
    )
    assert all(value not in caplog.text for value in sensitive_values)


def test_provider_failure_logs_exception_class_without_details(
    caplog: pytest.LogCaptureFixture,
) -> None:
    with caplog.at_level(logging.WARNING, logger="app.services.search"):
        with pytest.raises(SearchProviderError):
            SearchService(
                text_search=raising(ConnectionError("SENSITIVE_EXCEPTION_MESSAGE"))
            ).search("SENSITIVE_QUERY")

    assert (
        "event=search_provider_failed request_id=- "
        "exception_class=ConnectionError status_code=None"
    ) in caplog.text
    assert "SENSITIVE_EXCEPTION_MESSAGE" not in caplog.text
    assert "SENSITIVE_QUERY" not in caplog.text
    assert all(record.exc_info is None for record in caplog.records)


def test_provider_http_failure_logs_status_and_request_id_without_details(
    caplog: pytest.LogCaptureFixture,
) -> None:
    request = httpx.Request("GET", "https://search.example/private?token=SENSITIVE")
    response = httpx.Response(503, request=request)
    error = httpx.HTTPStatusError(
        "SENSITIVE_RESPONSE_BODY", request=request, response=response
    )
    token = request_id_context.set("safe-test-request-id")
    try:
        with caplog.at_level(logging.WARNING, logger="app.services.search"):
            with pytest.raises(SearchProviderError):
                SearchService(text_search=raising(error)).search("SENSITIVE_QUERY")
    finally:
        request_id_context.reset(token)

    assert (
        "event=search_provider_failed request_id=safe-test-request-id "
        "exception_class=HTTPStatusError status_code=503"
    ) in caplog.text
    assert "SENSITIVE" not in caplog.text
    assert "SENSITIVE_QUERY" not in caplog.text
    assert "search.example" not in caplog.text
    assert all(record.exc_info is None for record in caplog.records)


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


# --- ad / tracking redirect filtering ----------------------------------------

GOOD_URL = "https://example.com/article"

AD_URLS = [
    "https://www.bing.com/aclick?ld=e8abc&u=aHR0cHM6Ly9zaG9w&rlid=1",
    "https://bing.com/aclick?ld=e8abc",
    "HTTPS://WWW.BING.COM/ACLICK?ld=e8abc",
    "https://www.bing.com/%61click?ld=e8abc",
    "https://www.bing.com/ck/a?!&&p=abc&u=a1aHR0cHM6Ly9leGFtcGxl",
    "https://duckduckgo.com/y.js?ad_domain=shop.com&u3=https%3A%2F%2Fbing.com%2Faclick",
    "https://duckduckgo.com/l/?uddg=https%3A%2F%2Fexample.com",
    "https://www.google.com/aclk?sa=l&ai=abc",
    "https://www.googleadservices.com/pagead/aclk?sa=L",
    "https://ad.doubleclick.net/ddm/clk/123",
]


def raw_for(*urls: str) -> list[dict[str, str]]:
    return [{"title": f"T{i}", "href": url, "body": f"B{i}"} for i, url in enumerate(urls)]


def scripted(*responses):
    """Fake provider: returns or raises each response in turn, then returns [].

    Every call is recorded in `fake.calls` as (query, limit).
    """
    queue = list(responses)
    calls: list[tuple[str, int]] = []

    def fake(query: str, limit: int):
        calls.append((query, limit))
        response = queue.pop(0) if queue else []
        if isinstance(response, Exception):
            raise response
        return response

    fake.calls = calls  # type: ignore[attr-defined]
    return fake


@pytest.mark.parametrize("ad_url", AD_URLS)
def test_ad_and_tracking_redirects_are_rejected(ad_url: str) -> None:
    service = SearchService(text_search=lambda q, n: raw_for(ad_url, GOOD_URL))

    assert [r.url for r in service.search("python")] == [GOOD_URL]


@pytest.mark.parametrize(
    "url",
    [
        "https://example.com/aclick",  # same path on an unrelated host
        "https://notbing.com/aclick?x=1",  # host merely ends with "bing.com"
        "https://www.bing.com.example.org/aclick",  # bing.com is not the real host
        "https://www.bing.com/news/story",  # not a redirect path
        "https://example.com/blog/aclickable-ads",
    ],
)
def test_lookalike_urls_are_not_treated_as_ads(url: str) -> None:
    service = SearchService(text_search=lambda q, n: raw_for(url))

    assert [r.url for r in service.search("python")] == [url]


def test_results_that_are_all_ads_return_empty_list() -> None:
    provider = scripted(raw_for(*AD_URLS))

    assert SearchService(text_search=provider).search("python") == []


# --- URL validation and normalization ----------------------------------------


@pytest.mark.parametrize(
    "bad_url",
    [
        "ftp://example.com/file.txt",
        "javascript:alert(1)",
        "data:text/html,hello",
        "file:///etc/passwd",
        "mailto:someone@example.com",
        "//example.com/no-scheme",
        "example.com/no-scheme",
        "https://",
        "http:///path-only",
        "https://user:secret@example.com/",
        "https://exa mple.com/",
        "https://example.com/pa\nth",
        "https://example.com:notaport/",
    ],
)
def test_invalid_or_unsafe_urls_are_skipped(bad_url: str) -> None:
    service = SearchService(text_search=lambda q, n: raw_for(bad_url, GOOD_URL))

    assert [r.url for r in service.search("python")] == [GOOD_URL]


def test_http_and_https_are_accepted_case_insensitively() -> None:
    urls = ["http://example.com/a", "HTTPS://example.org/b"]
    service = SearchService(text_search=lambda q, n: raw_for(*urls))

    assert [r.url for r in service.search("python")] == urls


def test_fragment_is_removed_from_urls() -> None:
    service = SearchService(
        text_search=lambda q, n: raw_for("https://example.com/page?id=1#section-2")
    )

    assert [r.url for r in service.search("python")] == ["https://example.com/page?id=1"]


# --- duplicate URLs ----------------------------------------------------------


def test_exact_duplicate_urls_are_removed_keeping_first_and_order() -> None:
    raw = raw_for("https://a.com/1", "https://b.com/2", "https://a.com/1")
    service = SearchService(text_search=lambda q, n: raw)

    results = service.search("python")

    assert [(r.url, r.title) for r in results] == [
        ("https://a.com/1", "T0"),
        ("https://b.com/2", "T1"),
    ]


def test_url_variants_count_as_duplicates() -> None:
    raw = raw_for(
        "https://example.com/a",
        "http://example.com/a/",
        "https://www.example.com/a#frag",
        "https://EXAMPLE.com:443/a",
    )
    service = SearchService(text_search=lambda q, n: raw)

    assert [r.url for r in service.search("python")] == ["https://example.com/a"]


def test_urls_with_different_paths_or_queries_are_not_duplicates() -> None:
    urls = ["https://example.com/a?id=1", "https://example.com/a?id=2", "https://example.com/b"]
    service = SearchService(text_search=lambda q, n: raw_for(*urls))

    assert [r.url for r in service.search("python")] == urls


def test_filtered_results_do_not_use_up_the_limit() -> None:
    raw = raw_for(
        AD_URLS[0],
        "https://a.com/1",
        "https://a.com/1",
        "ftp://a.com/x",
        *(f"https://site{i}.com/" for i in range(2, 9)),
    )
    service = SearchService(text_search=lambda q, n: raw)

    results = service.search("python")

    assert len(results) == 5
    assert results[0].url == "https://a.com/1"


# --- fallback queries --------------------------------------------------------


def test_no_fallback_when_first_query_has_results() -> None:
    provider = scripted(make_raw(2))

    results = SearchService(text_search=provider).search("python")

    assert len(results) == 2
    assert provider.calls == [("python", 5)]


def test_fallback_runs_when_first_query_is_empty() -> None:
    provider = scripted([], make_raw(2))

    results = SearchService(text_search=provider).search('  "solid-state batteries" market?  ')

    assert len(results) == 2
    assert provider.calls == [
        ('"solid-state batteries" market?', 5),
        ("solid state batteries market", 5),
    ]


def test_fallback_runs_when_first_query_returns_only_ads() -> None:
    provider = scripted(raw_for(*AD_URLS), raw_for(GOOD_URL))

    results = SearchService(text_search=provider).search("best laptops, 2026?")

    assert [r.url for r in results] == [GOOD_URL]
    assert [q for q, _ in provider.calls] == ["best laptops, 2026?", "best laptops 2026"]


def test_fallback_runs_when_first_query_returns_only_invalid_urls() -> None:
    provider = scripted(raw_for("ftp://a.com/x", "javascript:void(0)"), make_raw(1))

    assert len(SearchService(text_search=provider).search("python, tips")) == 1
    assert len(provider.calls) == 2


def test_fallback_when_provider_reports_no_results_exception() -> None:
    provider = scripted(DDGSException("No results found."), make_raw(1))

    results = SearchService(text_search=provider).search("python, tips")

    assert len(results) == 1
    assert len(provider.calls) == 2


def test_shortened_query_is_the_last_fallback() -> None:
    query = "one, two, three, four, five, six, seven, eight"
    provider = scripted([], [], make_raw(1))

    results = SearchService(text_search=provider).search(query)

    assert len(results) == 1
    assert [q for q, _ in provider.calls] == [
        query,
        "one two three four five six seven eight",
        "one two three four five six",
    ]


def test_long_clean_query_falls_back_to_shortened_only() -> None:
    provider = scripted([], make_raw(1))

    SearchService(text_search=provider).search("a b c d e f g h i j")

    assert [q for q, _ in provider.calls] == ["a b c d e f g h i j", "a b c d e f"]


def test_fallbacks_are_bounded_to_three_provider_calls() -> None:
    provider = scripted()  # always empty

    results = SearchService(text_search=provider).search(
        "one, two, three, four, five, six, seven, eight"
    )

    assert results == []
    assert len(provider.calls) == 3


def test_simple_query_has_no_fallback_so_only_one_call_is_made() -> None:
    provider = scripted()

    assert SearchService(text_search=provider).search("python") == []
    assert provider.calls == [("python", 5)]


def test_fallback_uses_the_same_result_limit() -> None:
    provider = scripted([], make_raw(10))

    results = SearchService(text_search=provider).search("python, tips", max_results=3)

    assert len(results) == 3
    assert [limit for _, limit in provider.calls] == [3, 3]


def test_fallback_queries_are_deterministic_and_unique() -> None:
    fallbacks = SearchService._fallback_queries
    assert fallbacks("python") == []
    assert fallbacks("???") == []
    assert fallbacks("a, b") == ["a b"]
    assert fallbacks("one two three four five six seven") == ["one two three four five six"]
    assert fallbacks("انرژی خورشیدی، آینده؟") == ["انرژی خورشیدی آینده"]
    assert fallbacks("a, b") == fallbacks("a, b")


def test_fallback_keeps_persian_zero_width_non_joiner() -> None:
    zwnj = "\u200c"
    query = f"می{zwnj}شود، آینده"

    assert SearchService._fallback_queries(query) == [f"می{zwnj}شود آینده"]


# --- provider errors are never hidden by the fallback ------------------------


def test_provider_error_on_first_query_raises_without_fallback() -> None:
    provider = scripted(DDGSException("rate limited"), make_raw(1))

    with pytest.raises(SearchProviderError):
        SearchService(text_search=provider).search("python, tips")

    assert len(provider.calls) == 1


def test_timeout_on_first_query_raises_without_fallback() -> None:
    provider = scripted(TimeoutException("slow"), make_raw(1))

    with pytest.raises(SearchTimeoutError):
        SearchService(text_search=provider).search("python, tips")

    assert len(provider.calls) == 1


def test_provider_error_in_fallback_is_raised_not_hidden() -> None:
    provider = scripted([], ConnectionError("down"))

    with pytest.raises(SearchProviderError, match="network"):
        SearchService(text_search=provider).search("python, tips")

    assert len(provider.calls) == 2


def test_timeout_in_fallback_is_raised_not_hidden() -> None:
    provider = scripted([], TimeoutError("slow"))

    with pytest.raises(SearchTimeoutError):
        SearchService(text_search=provider).search("python, tips")


# --- pipeline: ad URLs never reach extraction --------------------------------


def test_research_pipeline_never_extracts_ad_urls() -> None:
    search = SearchService(text_search=lambda q, n: raw_for(AD_URLS[0], GOOD_URL, AD_URLS[4]))
    extractor = Mock(spec=PageExtractor)
    extractor.extract.side_effect = lambda url: ExtractedPage(url=url, title="T", text="text")

    outcome = ResearchService(search_service=search, extractor=extractor).research("python")

    extractor.extract.assert_called_once_with(GOOD_URL)
    assert [s.status for s in outcome.sources] == [SourceStatus.EXTRACTED]
    assert outcome.failed_sources == []


# --- _url_key: default ports are scheme-specific -----------------------------


@pytest.mark.parametrize(
    ("first", "second"),
    [
        ("http://example.com:80/path", "http://example.com/path"),
        ("http://example.com/path", "http://example.com:80/path"),
        ("https://example.com:443/path", "https://example.com/path"),
        ("https://example.com/path", "https://example.com:443/path"),
    ],
)
def test_default_port_of_own_scheme_is_a_duplicate(first: str, second: str) -> None:
    service = SearchService(text_search=lambda q, n: raw_for(first, second))

    assert [r.url for r in service.search("python")] == [first]


@pytest.mark.parametrize(
    ("first", "second"),
    [
        ("http://example.com:443/path", "https://example.com/path"),
        ("https://example.com/path", "http://example.com:443/path"),
        ("https://example.com:80/path", "https://example.com/path"),
        ("https://example.com/path", "https://example.com:80/path"),
    ],
)
def test_other_schemes_default_port_is_not_a_duplicate(first: str, second: str) -> None:
    service = SearchService(text_search=lambda q, n: raw_for(first, second))

    assert [r.url for r in service.search("python")] == [first, second]
