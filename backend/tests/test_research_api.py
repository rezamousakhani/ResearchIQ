"""POST /research tests. The real app factory is used with an isolated limiter and
fake research/LLM collaborators injected via dependency overrides.

No real web searches or LLM API calls are made.
"""

from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.api.research import MAX_QUERY_LENGTH, get_report_service
from app.config import Settings
from app.main import create_app
from app.services.extraction import ExtractedPage
from app.services.llm import (
    InvalidLLMResponseError,
    LLMAPIError,
    LLMResponse,
    LLMTimeoutError,
    MissingAPIKeyError,
    TokenUsage,
)
from app.services.report import ReportService
from app.services.research import ResearchResult, ResearchSource, SourceStatus
from app.services.search import (
    SearchProviderError,
    SearchResult,
    SearchTimeoutError,
)
from app.services.usage import UsageLimiter

# --- fakes ------------------------------------------------------------


def ok_source(n: int) -> ResearchSource:
    url = f"https://example.com/page-{n}"
    return ResearchSource(
        search_result=SearchResult(title=f"Search title {n}", url=url, snippet=""),
        status=SourceStatus.EXTRACTED,
        page=ExtractedPage(url=url, title=f"Page title {n}", text=f"EXTRACTED-BODY-{n}"),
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
        self, sources: list[ResearchSource] | None = None, error: Exception | None = None
    ) -> None:
        self.sources = sources if sources is not None else [ok_source(1)]
        self.error = error
        self.queries: list[str] = []

    def research(self, query: str) -> ResearchResult:
        self.queries.append(query)
        if self.error:
            raise self.error
        return ResearchResult(query=query.strip(), sources=self.sources)


class FakeLLM:
    def __init__(self, error: Exception | None = None, usage: TokenUsage | None = None) -> None:
        self.error = error
        self.usage = usage
        self.calls: list[dict[str, Any]] = []

    def generate(self, user_prompt: str, **kwargs: Any) -> LLMResponse:
        self.calls.append({"user_prompt": user_prompt, **kwargs})
        if self.error:
            raise self.error
        return LLMResponse(text="## Executive Summary\n\nText [1].", usage=self.usage)


class Harness:
    def __init__(
        self,
        research: FakeResearch | None = None,
        llm: FakeLLM | None = None,
        **settings_overrides: Any,
    ) -> None:
        values: dict[str, Any] = {
            "rate_limit_requests": 100,
            "daily_visitor_quota": 100,
            "daily_llm_limit": 10,
        }
        values.update(settings_overrides)
        settings = Settings(_env_file=None, **values)  # ignore a local .env
        self.research = research or FakeResearch()
        self.llm = llm or FakeLLM()
        self.limiter = UsageLimiter(settings)
        app = create_app(settings, self.limiter)
        app.dependency_overrides[get_report_service] = lambda: ReportService(
            usage_limiter=self.limiter,
            research_service=self.research,  # type: ignore[arg-type]
            llm_service=self.llm,  # type: ignore[arg-type]
        )
        self.client = TestClient(app)

    def post(self, **json: Any):  # type: ignore[no-untyped-def]
        return self.client.post("/research", json=json)


# --- success and response structure -----------------------------------


def test_success_response_structure() -> None:
    usage = TokenUsage(prompt_tokens=10, completion_tokens=5, total_tokens=15)
    h = Harness(
        research=FakeResearch([ok_source(1), failed_source(2), ok_source(3)]),
        llm=FakeLLM(usage=usage),
    )

    response = h.post(query="  solar energy  ", language="English")

    assert response.status_code == 200
    body = response.json()
    assert set(body) == {
        "query",
        "language",
        "report_markdown",
        "extracted_sources",
        "failed_sources",
        "sources",
        "usage",
    }
    assert body["query"] == "solar energy"
    assert body["language"] == "English"
    assert body["report_markdown"].startswith("## Executive Summary")
    assert body["extracted_sources"] == 2
    assert body["failed_sources"] == 1
    assert body["usage"] == {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15}
    assert body["sources"] == [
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
        {
            "number": 2,
            "title": "Page title 3",
            "url": "https://example.com/page-3",
            "status": "extracted",
        },
    ]


def test_usage_is_null_when_not_reported() -> None:
    h = Harness()

    assert h.post(query="topic").json()["usage"] is None


def test_response_never_contains_extracted_page_text() -> None:
    h = Harness(research=FakeResearch([ok_source(1), ok_source(2)]))

    response = h.post(query="topic")

    assert response.status_code == 200
    assert "EXTRACTED-BODY" not in response.text


def test_default_language_is_english() -> None:
    h = Harness()

    body = h.post(query="topic").json()

    assert body["language"] == "English"
    assert "Write the entire report in English." in h.llm.calls[0]["system_prompt"]


def test_persian_language_is_passed_to_the_llm() -> None:
    h = Harness()

    response = h.post(query="topic", language="Persian")

    assert response.status_code == 200
    assert response.json()["language"] == "Persian"
    assert "Write the entire report in Persian." in h.llm.calls[0]["system_prompt"]


def test_language_is_case_insensitive_and_accepts_farsi() -> None:
    h = Harness()

    assert h.post(query="topic", language="farsi").json()["language"] == "Persian"
    assert h.post(query="topic", language="ENGLISH").json()["language"] == "English"


def test_prompt_sent_to_llm_has_citation_metadata() -> None:
    h = Harness(research=FakeResearch([ok_source(1), ok_source(2)]))

    h.post(query="topic")

    prompt = h.llm.calls[0]["user_prompt"]
    assert "[1] Title: Page title 1\nURL: https://example.com/page-1" in prompt
    assert "[2] Title: Page title 2\nURL: https://example.com/page-2" in prompt


def test_successful_request_reserves_exactly_one_llm_call() -> None:
    h = Harness(daily_llm_limit=5)

    h.post(query="topic")

    assert h.limiter.llm_calls_remaining == 4


# --- request validation -----------------------------------------------


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"language": "English"},
        {"query": ""},
        {"query": "   "},
        {"query": "x" * (MAX_QUERY_LENGTH + 1)},
        {"query": "topic", "language": "Klingon"},
        {"query": "topic", "language": ""},
        {"query": None},
    ],
)
def test_invalid_requests_are_rejected_with_422(payload: dict[str, Any]) -> None:
    h = Harness()

    response = h.post(**payload)

    assert response.status_code == 422
    assert h.research.queries == []  # no research for invalid input
    assert h.llm.calls == []
    assert h.limiter.llm_calls_remaining == 10


def test_query_of_maximum_length_is_accepted() -> None:
    h = Harness()

    response = h.post(query="x" * MAX_QUERY_LENGTH)

    assert response.status_code == 200


def test_unicode_persian_query_is_accepted() -> None:
    h = Harness()

    response = h.post(query="انرژی خورشیدی در ایران", language="Persian")

    assert response.status_code == 200
    assert response.json()["query"] == "انرژی خورشیدی در ایران"


# --- no sources / search errors: no LLM quota -------------------------


@pytest.mark.parametrize("sources", [[], [failed_source(1), failed_source(2)]])
def test_no_extracted_sources_returns_422_and_uses_no_quota(
    sources: list[ResearchSource],
) -> None:
    h = Harness(research=FakeResearch(sources))

    response = h.post(query="topic")

    assert response.status_code == 422
    assert "sources" in response.json()["detail"].lower()
    assert h.llm.calls == []
    assert h.limiter.llm_calls_remaining == 10


@pytest.mark.parametrize(
    ("error", "status"),
    [(SearchTimeoutError("timeout"), 504), (SearchProviderError("provider"), 502)],
)
def test_search_errors_map_to_http_errors_and_use_no_quota(
    error: Exception, status: int
) -> None:
    h = Harness(research=FakeResearch(error=error))

    response = h.post(query="topic")

    assert response.status_code == status
    assert h.llm.calls == []
    assert h.limiter.llm_calls_remaining == 10


# --- LLM errors -------------------------------------------------------


@pytest.mark.parametrize(
    ("error", "status"),
    [
        (LLMTimeoutError("timeout"), 504),
        (LLMAPIError("api", status_code=500), 502),
        (InvalidLLMResponseError("invalid"), 502),
        (MissingAPIKeyError("no key"), 503),
    ],
)
def test_llm_errors_map_to_http_errors(error: Exception, status: int) -> None:
    h = Harness(llm=FakeLLM(error=error))

    response = h.post(query="topic")

    assert response.status_code == status
    assert "detail" in response.json()


def test_llm_error_detail_is_generic() -> None:
    h = Harness(llm=FakeLLM(error=LLMAPIError("internal secret detail", 500)))

    response = h.post(query="topic")

    assert "internal secret detail" not in response.text


def test_llm_failure_consumes_the_reserved_call() -> None:
    h = Harness(llm=FakeLLM(error=LLMAPIError("api", 500)))

    h.post(query="topic")

    assert h.limiter.llm_calls_remaining == 9


# --- usage protection integration -------------------------------------


def test_exhausted_llm_budget_returns_503_with_retry_after() -> None:
    h = Harness(daily_llm_limit=1)
    assert h.post(query="topic").status_code == 200

    response = h.post(query="topic")

    assert response.status_code == 503
    assert int(response.headers["retry-after"]) >= 1
    assert len(h.llm.calls) == 1  # the second request never reached the LLM


def test_zero_llm_budget_returns_503_without_calling_llm() -> None:
    h = Harness(daily_llm_limit=0)

    response = h.post(query="topic")

    assert response.status_code == 503
    assert h.llm.calls == []


def test_kill_switch_returns_503_before_any_research() -> None:
    h = Harness(demo_enabled=False)

    response = h.post(query="topic")

    assert response.status_code == 503
    assert h.research.queries == []
    assert h.llm.calls == []


def test_visitor_rate_limit_applies_to_research_endpoint() -> None:
    h = Harness(rate_limit_requests=1)
    assert h.post(query="topic").status_code == 200

    response = h.post(query="topic")

    assert response.status_code == 429
    assert len(h.research.queries) == 1


def test_ordinary_requests_do_not_consume_llm_budget() -> None:
    h = Harness(daily_llm_limit=2)

    for _ in range(5):
        assert h.client.get("/health").status_code == 200
        assert h.client.get("/").status_code == 200
    h.post(query="")  # rejected by validation

    assert h.limiter.llm_calls_remaining == 2
