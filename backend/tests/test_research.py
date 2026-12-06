"""Research pipeline tests. Search and extraction are mocked; no network."""

import logging
from unittest.mock import Mock, call

import pytest

from app.diagnostics import request_id_context
from app.services import research as research_module
from app.services.extraction import (
    BlockedURLError,
    ExtractedPage,
    ExtractionError,
    ExtractionTimeoutError,
    PageExtractor,
    PageHTTPError,
)
from app.services.research import (
    ResearchResult,
    ResearchService,
    SourceStatus,
)
from app.services.search import (
    InvalidSearchQueryError,
    SearchError,
    SearchProviderError,
    SearchResult,
    SearchService,
    SearchTimeoutError,
)


def make_result(i: int) -> SearchResult:
    return SearchResult(
        title=f"Title {i}", url=f"https://example.com/{i}", snippet=f"Snippet {i}"
    )


def make_page(url: str) -> ExtractedPage:
    return ExtractedPage(url=url, title=f"Page at {url}", text=f"Text of {url}")


def build(
    results: list[SearchResult],
    failures: dict[str, Exception] | None = None,
) -> tuple[ResearchService, Mock, Mock]:
    """Build a service with a mocked search and an extractor that fails per URL."""
    failures = failures or {}
    search = Mock(spec=SearchService)
    search.search.return_value = results
    extractor = Mock(spec=PageExtractor)

    def extract(url: str) -> ExtractedPage:
        if url in failures:
            raise failures[url]
        return make_page(url)

    extractor.extract.side_effect = extract
    return ResearchService(search_service=search, extractor=extractor), search, extractor


# --- success -----------------------------------------------------------------


def test_successful_run_extracts_every_source_in_order() -> None:
    results = [make_result(i) for i in range(3)]
    service, search, extractor = build(results)

    outcome = service.research("solid-state batteries")

    assert isinstance(outcome, ResearchResult)
    assert outcome.query == "solid-state batteries"
    assert [s.search_result for s in outcome.sources] == results
    assert all(s.status is SourceStatus.EXTRACTED for s in outcome.sources)
    assert [s.page for s in outcome.sources] == [make_page(r.url) for r in results]
    assert all(s.error is None and s.error_type is None for s in outcome.sources)
    assert outcome.failed_sources == []
    assert outcome.extracted_sources == outcome.sources
    search.search.assert_called_once_with("solid-state batteries", max_results=5)
    assert extractor.extract.call_args_list == [call(r.url) for r in results]


def test_query_is_stripped_before_searching() -> None:
    service, search, _ = build([])

    outcome = service.research("  quantum computing \n")

    assert outcome.query == "quantum computing"
    search.search.assert_called_once_with("quantum computing", max_results=5)


def test_never_processes_more_than_five_sources() -> None:
    service, _, extractor = build([make_result(i) for i in range(8)])

    outcome = service.research("topic")

    assert len(outcome.sources) == 5
    assert extractor.extract.call_count == 5


# --- extraction failures -----------------------------------------------------


def test_partial_failures_do_not_stop_the_pipeline() -> None:
    results = [make_result(i) for i in range(4)]
    failures = {
        results[1].url: PageHTTPError(404),
        results[2].url: ExtractionTimeoutError("The request timed out."),
    }
    service, _, extractor = build(results, failures)

    outcome = service.research("topic")

    assert [s.status for s in outcome.sources] == [
        SourceStatus.EXTRACTED,
        SourceStatus.FAILED,
        SourceStatus.FAILED,
        SourceStatus.EXTRACTED,
    ]
    assert extractor.extract.call_count == 4
    assert len(outcome.extracted_sources) == 2
    assert len(outcome.failed_sources) == 2

    http_failure, timeout_failure = outcome.failed_sources
    assert http_failure.error_type == "PageHTTPError"
    assert http_failure.error == "The page returned HTTP 404."
    assert timeout_failure.error_type == "ExtractionTimeoutError"
    assert timeout_failure.error == "The request timed out."


def test_failed_sources_keep_search_metadata_and_have_no_page() -> None:
    results = [make_result(0), make_result(1)]
    service, _, _ = build(results, {results[0].url: BlockedURLError("blocked")})

    outcome = service.research("topic")

    failed = outcome.failed_sources[0]
    assert failed.search_result == results[0]
    assert failed.page is None
    assert outcome.sources[1].page == make_page(results[1].url)


def test_all_extractions_failing_returns_result_without_raising() -> None:
    results = [make_result(i) for i in range(3)]
    failures = {r.url: PageHTTPError(500) for r in results}
    service, _, extractor = build(results, failures)

    outcome = service.research("topic")

    assert outcome.extracted_sources == []
    assert len(outcome.failed_sources) == 3
    assert [s.search_result for s in outcome.sources] == results
    assert extractor.extract.call_count == 3


def test_unexpected_extractor_error_is_recorded_not_raised() -> None:
    results = [make_result(0), make_result(1)]
    service, _, _ = build(results, {results[0].url: RuntimeError("boom")})

    outcome = service.research("topic")

    assert outcome.sources[0].status is SourceStatus.FAILED
    assert outcome.sources[0].error_type == "RuntimeError"
    assert outcome.sources[0].error == "boom"
    assert outcome.sources[1].status is SourceStatus.EXTRACTED


# --- empty search ------------------------------------------------------------


def test_empty_search_results_return_empty_sources() -> None:
    service, _, extractor = build([])

    outcome = service.research("obscure topic")

    assert outcome.query == "obscure topic"
    assert outcome.sources == []
    assert outcome.extracted_sources == []
    assert outcome.failed_sources == []
    extractor.extract.assert_not_called()


def test_extraction_logs_counts_and_exception_classes_without_sensitive_values(
    caplog: pytest.LogCaptureFixture,
) -> None:
    result = make_result(0)
    service, _, _ = build([result], {result.url: PageHTTPError(403)})

    token = request_id_context.set("safe-test-request-id")
    try:
        with caplog.at_level(logging.INFO, logger="app.services.research"):
            outcome = service.research("SENSITIVE_QUERY")
    finally:
        request_id_context.reset(token)

    assert len(outcome.failed_sources) == 1
    assert (
        "event=page_extraction_failed request_id=safe-test-request-id "
        "exception_class=PageHTTPError status_code=403"
    ) in caplog.text
    assert (
        "event=research_extraction_completed request_id=safe-test-request-id "
        "search_results=1 "
        "extracted_pages=0 extraction_failures=1"
    ) in caplog.text
    assert "SENSITIVE_QUERY" not in caplog.text
    assert result.url not in caplog.text
    assert all(record.exc_info is None for record in caplog.records)


def test_empty_search_logs_zero_extraction_failures(
    caplog: pytest.LogCaptureFixture,
) -> None:
    service, _, _ = build([])

    with caplog.at_level(logging.INFO, logger="app.services.research"):
        outcome = service.research("SENSITIVE_QUERY")

    assert outcome.sources == []
    assert (
        "event=research_extraction_completed request_id=- search_results=0 "
        "extracted_pages=0 extraction_failures=0"
    ) in caplog.text
    assert "SENSITIVE_QUERY" not in caplog.text


# --- invalid input -----------------------------------------------------------


@pytest.mark.parametrize("query", ["", "   ", "\n\t"])
def test_blank_query_is_rejected_before_any_work(query: str) -> None:
    service, search, extractor = build([make_result(0)])

    with pytest.raises(InvalidSearchQueryError):
        service.research(query)

    search.search.assert_not_called()
    extractor.extract.assert_not_called()


# --- search-level errors -----------------------------------------------------


@pytest.mark.parametrize(
    "error",
    [
        InvalidSearchQueryError("bad query"),
        SearchTimeoutError("timed out"),
        SearchProviderError("provider down"),
    ],
)
def test_search_errors_propagate_unchanged(error: SearchError) -> None:
    service, search, extractor = build([])
    search.search.side_effect = error

    with pytest.raises(SearchError) as info:
        service.research("topic")

    assert info.value is error
    extractor.extract.assert_not_called()


def test_search_and_extraction_errors_are_distinct_types() -> None:
    assert not issubclass(SearchError, ExtractionError)
    assert not issubclass(ExtractionError, SearchError)


# --- dependency injection ----------------------------------------------------


def test_default_dependencies_are_created_when_not_injected(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake_search = Mock(spec=SearchService)
    fake_search.search.return_value = [make_result(0)]
    fake_extractor = Mock(spec=PageExtractor)
    fake_extractor.extract.return_value = make_page("https://example.com/0")
    monkeypatch.setattr(research_module, "SearchService", lambda: fake_search)
    monkeypatch.setattr(research_module, "PageExtractor", lambda: fake_extractor)

    outcome = ResearchService().research("topic")

    assert len(outcome.extracted_sources) == 1
    fake_search.search.assert_called_once_with("topic", max_results=5)
