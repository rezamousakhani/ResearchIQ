"""ReportService tests. Research, LLM and quota are all fakes: no network, no real API."""

import logging
from typing import Any

import pytest

from app.config import Settings
from app.diagnostics import request_id_context
from app.services.extraction import ExtractedPage
from app.services.llm import (
    InvalidLLMResponseError,
    LLMAPIError,
    LLMResponse,
    LLMTimeoutError,
    MissingAPIKeyError,
    TokenUsage,
)
from app.services.report import (
    DEFAULT_LANGUAGE,
    MAX_SOURCE_CHARS,
    REPORT_MAX_TOKENS,
    REPORT_TEMPERATURE,
    SECTIONS,
    NoSourcesError,
    ReportService,
    UnsupportedLanguageError,
    normalize_language,
)
from app.services.research import (
    ResearchResult,
    ResearchSource,
    SourceStatus,
)
from app.services.search import (
    InvalidSearchQueryError,
    SearchProviderError,
    SearchResult,
    SearchTimeoutError,
)
from app.services.usage import LLMLimitReachedError, UsageLimiter

# --- helpers ----------------------------------------------------------


def ok_source(n: int, text: str | None = None, title: str | None = None) -> ResearchSource:
    url = f"https://example.com/page-{n}"
    return ResearchSource(
        search_result=SearchResult(title=f"Search title {n}", url=url, snippet="snippet"),
        status=SourceStatus.EXTRACTED,
        page=ExtractedPage(
            url=url,
            title=f"Page title {n}" if title is None else title,
            text=text or f"Body text of source {n}.",
        ),
    )


def failed_source(n: int) -> ResearchSource:
    return ResearchSource(
        search_result=SearchResult(
            title=f"Failed title {n}", url=f"https://failed.example.com/{n}", snippet=""
        ),
        status=SourceStatus.FAILED,
        error_type="PageHTTPError",
        error="The page returned HTTP 500.",
    )


class FakeResearch:
    def __init__(
        self,
        sources: list[ResearchSource] | None = None,
        error: Exception | None = None,
        events: list[str] | None = None,
    ) -> None:
        self.sources = sources or []
        self.error = error
        self.events = events if events is not None else []
        self.queries: list[str] = []

    def research(self, query: str) -> ResearchResult:
        self.events.append("research")
        self.queries.append(query)
        if self.error:
            raise self.error
        return ResearchResult(query=query.strip(), sources=self.sources)


class FakeLLM:
    def __init__(
        self,
        text: str = "# Report\n\nBody [1].",
        usage: TokenUsage | None = None,
        error: Exception | None = None,
        events: list[str] | None = None,
    ) -> None:
        self.text = text
        self.usage = usage
        self.error = error
        self.events = events if events is not None else []
        self.calls: list[dict[str, Any]] = []

    def generate(self, user_prompt: str, **kwargs: Any) -> LLMResponse:
        self.events.append("generate")
        self.calls.append({"user_prompt": user_prompt, **kwargs})
        if self.error:
            raise self.error
        return LLMResponse(text=self.text, usage=self.usage)


class FakeLimiter:
    """Records reservations; optionally refuses them like an exhausted budget."""

    def __init__(self, events: list[str] | None = None, exhausted: bool = False) -> None:
        self.events = events if events is not None else []
        self.exhausted = exhausted
        self.reservations = 0

    def reserve_llm_call(self) -> None:
        self.events.append("reserve")
        if self.exhausted:
            raise LLMLimitReachedError("limit reached", 60)
        self.reservations += 1


def make_service(
    sources: list[ResearchSource] | None = None,
    llm: FakeLLM | None = None,
    limiter: Any = None,
    research: FakeResearch | None = None,
) -> tuple[ReportService, FakeResearch, FakeLLM, Any]:
    research = research or FakeResearch(sources if sources is not None else [ok_source(1)])
    llm = llm or FakeLLM()
    limiter = limiter or FakeLimiter()
    service = ReportService(usage_limiter=limiter, research_service=research, llm_service=llm)
    return service, research, llm, limiter


# --- success ----------------------------------------------------------


def test_generates_report_from_extracted_sources() -> None:
    usage = TokenUsage(prompt_tokens=100, completion_tokens=50, total_tokens=150)
    service, _, _, _ = make_service(
        [ok_source(1), ok_source(2)], llm=FakeLLM(text="# Final report", usage=usage)
    )

    report = service.generate("  solar energy  ")

    assert report.query == "solar energy"
    assert report.language == "English"
    assert report.report_markdown == "# Final report"
    assert report.extracted_sources == 2
    assert report.failed_sources == 0
    assert report.usage == usage


def test_default_language_is_english() -> None:
    service, _, llm, _ = make_service()

    report = service.generate("topic")

    assert DEFAULT_LANGUAGE == "English"
    assert report.language == "English"
    assert "Write the entire report in English." in llm.calls[0]["system_prompt"]


def test_usage_is_none_when_llm_reports_none() -> None:
    service, _, _, _ = make_service()

    assert service.generate("topic").usage is None


def test_llm_receives_configured_generation_parameters() -> None:
    service, _, llm, _ = make_service()

    service.generate("topic")

    assert llm.calls[0]["temperature"] == REPORT_TEMPERATURE
    assert llm.calls[0]["max_tokens"] == REPORT_MAX_TOKENS


# --- language instructions --------------------------------------------


def test_english_instructions() -> None:
    service, _, llm, _ = make_service()

    service.generate("topic", "English")

    call = llm.calls[0]
    assert "Write the entire report in English." in call["system_prompt"]
    assert "Report language: English" in call["user_prompt"]
    assert "Persian" not in call["system_prompt"]


def test_persian_instructions() -> None:
    service, _, llm, _ = make_service()

    report = service.generate("topic", "Persian")

    call = llm.calls[0]
    assert report.language == "Persian"
    assert "Write the entire report in Persian." in call["system_prompt"]
    assert "Persian (Farsi) script" in call["system_prompt"]
    assert "Report language: Persian" in call["user_prompt"]
    assert "translate the headings into Persian" in call["user_prompt"]


@pytest.mark.parametrize(
    ("given", "expected"),
    [("english", "English"), (" PERSIAN ", "Persian"), ("Farsi", "Persian")],
)
def test_language_is_normalized(given: str, expected: str) -> None:
    assert normalize_language(given) == expected


@pytest.mark.parametrize("language", ["", "  ", "Klingon", "fr"])
def test_unsupported_language_is_rejected_before_any_work(language: str) -> None:
    service, research, llm, limiter = make_service()

    with pytest.raises(UnsupportedLanguageError):
        service.generate("topic", language)

    assert research.queries == []
    assert llm.calls == []
    assert limiter.reservations == 0


# --- prompt content: structure, citations, references -----------------


def test_prompt_requests_all_sections_in_order() -> None:
    service, _, llm, _ = make_service()

    service.generate("topic")

    prompt = llm.calls[0]["user_prompt"]
    positions = [prompt.index(f"## {name}") for name in SECTIONS]
    assert positions == sorted(positions)
    assert SECTIONS == (
        "Executive Summary",
        "Key Findings",
        "Opportunities",
        "Risks & Challenges",
        "Future Outlook",
        "Sources & References",
    )


def test_system_prompt_enforces_citation_and_honesty_rules() -> None:
    service, _, llm, _ = make_service()

    service.generate("topic")

    system = llm.calls[0]["system_prompt"]
    assert "[1]" in system  # citation format example
    assert "Never invent" in system
    assert "evidence" in system and "analysis" in system
    assert "disagree" in system and "insufficient" in system
    assert "untrusted" in system  # prompt-injection guard


def test_prompt_contains_topic_and_numbered_sources_with_exact_metadata() -> None:
    service, _, llm, _ = make_service(
        [ok_source(1, text="Alpha content."), ok_source(2, text="Beta content.")]
    )

    service.generate("quantum computing")

    prompt = llm.calls[0]["user_prompt"]
    assert "Topic: quantum computing" in prompt
    assert "[1] Title: Page title 1\nURL: https://example.com/page-1\nContent:\nAlpha content." in prompt
    assert "[2] Title: Page title 2\nURL: https://example.com/page-2\nContent:\nBeta content." in prompt
    assert "`[n] Title - URL`" in prompt  # reference format instruction


def test_title_falls_back_to_search_title_then_url() -> None:
    no_page_title = ok_source(1, title="")
    service, _, llm, _ = make_service([no_page_title])

    report = service.generate("topic")

    assert "[1] Title: Search title 1" in llm.calls[0]["user_prompt"]
    assert report.sources[0].title == "Search title 1"


def test_title_whitespace_is_collapsed() -> None:
    service, _, llm, _ = make_service([ok_source(1, title="Multi\n  line\ttitle")])

    report = service.generate("topic")

    assert "[1] Title: Multi line title" in llm.calls[0]["user_prompt"]
    assert report.sources[0].title == "Multi line title"


def test_failed_sources_are_excluded_from_prompt_and_numbering_is_contiguous() -> None:
    sources = [ok_source(1), failed_source(2), ok_source(3)]
    service, _, llm, _ = make_service(sources)

    report = service.generate("topic")

    prompt = llm.calls[0]["user_prompt"]
    assert "[1] Title: Page title 1" in prompt
    assert "[2] Title: Page title 3\nURL: https://example.com/page-3" in prompt
    assert "[3]" not in prompt
    assert "failed.example.com" not in prompt
    assert [s.number for s in report.sources] == [1, None, 2]
    assert report.extracted_sources == 2
    assert report.failed_sources == 1


def test_source_metadata_has_titles_urls_and_statuses() -> None:
    service, _, _, _ = make_service([ok_source(1), failed_source(2)])

    report = service.generate("topic")

    assert [s.model_dump() for s in report.sources] == [
        {
            "number": 1,
            "title": "Page title 1",
            "url": "https://example.com/page-1",
            "status": "extracted",
        },
        {
            "number": None,
            "title": "Failed title 2",
            "url": "https://failed.example.com/2",
            "status": "failed",
        },
    ]


def test_extracted_text_is_truncated_in_prompt() -> None:
    long_text = "word " * 10_000
    service, _, llm, _ = make_service([ok_source(1, text=long_text)])

    service.generate("topic")

    prompt = llm.calls[0]["user_prompt"]
    assert long_text not in prompt
    assert "[...]" in prompt
    assert len(prompt) < MAX_SOURCE_CHARS + 2_000


def test_short_text_is_not_truncated() -> None:
    service, _, llm, _ = make_service([ok_source(1, text="Short text.")])

    service.generate("topic")

    assert "Short text." in llm.calls[0]["user_prompt"]
    assert "[...]" not in llm.calls[0]["user_prompt"]


def test_report_does_not_contain_extracted_page_text() -> None:
    service, _, _, _ = make_service([ok_source(1, text="SECRET-PAGE-BODY")])

    report = service.generate("topic")

    assert "SECRET-PAGE-BODY" not in report.model_dump_json()


# --- no usable sources ------------------------------------------------


@pytest.mark.parametrize("sources", [[], [failed_source(1), failed_source(2)]])
def test_no_extracted_sources_raises_without_llm_or_quota(
    sources: list[ResearchSource], caplog: pytest.LogCaptureFixture
) -> None:
    service, _, llm, limiter = make_service(sources)

    with caplog.at_level(logging.WARNING, logger="app.services.report"):
        with pytest.raises(NoSourcesError):
            service.generate("SENSITIVE_QUERY")

    assert llm.calls == []
    assert limiter.reservations == 0
    assert (
        f"event=report_generation_aborted reason=no_extracted_sources "
        f"request_id=- "
        f"search_results={len(sources)} extracted_pages=0 "
        f"extraction_failures={len(sources)}"
    ) in caplog.text
    assert "SENSITIVE_QUERY" not in caplog.text
    assert "failed.example.com" not in caplog.text


# --- search errors ----------------------------------------------------


@pytest.mark.parametrize(
    "error",
    [
        SearchTimeoutError("timeout"),
        SearchProviderError("provider"),
        InvalidSearchQueryError("invalid"),
    ],
)
def test_search_errors_propagate_without_llm_or_quota(error: Exception) -> None:
    research = FakeResearch(error=error)
    service, _, llm, limiter = make_service(research=research)

    with pytest.raises(type(error)):
        service.generate("topic")

    assert llm.calls == []
    assert limiter.reservations == 0


# --- LLM errors -------------------------------------------------------


@pytest.mark.parametrize(
    "error",
    [
        LLMTimeoutError("timeout"),
        LLMAPIError("api", status_code=500),
        InvalidLLMResponseError("invalid"),
        MissingAPIKeyError("no key"),
    ],
)
def test_llm_errors_propagate_unchanged(error: Exception) -> None:
    service, _, _, _ = make_service(llm=FakeLLM(error=error))

    with pytest.raises(type(error)):
        service.generate("topic")


def test_llm_failure_after_reservation_is_logged_and_still_counts_the_call(
    caplog: pytest.LogCaptureFixture,
) -> None:
    service, _, _, limiter = make_service(llm=FakeLLM(error=LLMAPIError("api", 500)))

    token = request_id_context.set("safe-test-request-id")
    try:
        with caplog.at_level(logging.INFO, logger="app.services.report"):
            with pytest.raises(LLMAPIError):
                service.generate("SENSITIVE_QUERY")
    finally:
        request_id_context.reset(token)

    assert (
        "event=report_llm_stage_reached request_id=safe-test-request-id"
        in caplog.text
    )
    assert (
        "event=llm_provider_failed request_id=safe-test-request-id "
        "exception_class=LLMAPIError status_code=500"
    ) in caplog.text
    assert "SENSITIVE_QUERY" not in caplog.text
    assert "api" not in caplog.text
    assert all(record.exc_info is None for record in caplog.records)
    assert limiter.reservations == 1


# --- LLM quota ordering -----------------------------------------------


def test_reservation_happens_after_research_and_immediately_before_llm_call() -> None:
    events: list[str] = []
    service, _, _, _ = make_service(
        research=FakeResearch([ok_source(1)], events=events),
        llm=FakeLLM(events=events),
        limiter=FakeLimiter(events=events),
    )

    service.generate("topic")

    assert events == ["research", "reserve", "generate"]


def test_exhausted_budget_blocks_the_llm_call() -> None:
    events: list[str] = []
    service, _, llm, _ = make_service(
        research=FakeResearch([ok_source(1)], events=events),
        llm=FakeLLM(events=events),
        limiter=FakeLimiter(events=events, exhausted=True),
    )

    with pytest.raises(LLMLimitReachedError):
        service.generate("topic")

    assert events == ["research", "reserve"]
    assert llm.calls == []


def test_one_successful_report_reserves_exactly_one_llm_call() -> None:
    limiter = UsageLimiter(Settings(_env_file=None, daily_llm_limit=3))
    service, _, _, _ = make_service([ok_source(1), ok_source(2)], limiter=limiter)

    service.generate("topic")

    assert limiter.llm_calls_remaining == 2
