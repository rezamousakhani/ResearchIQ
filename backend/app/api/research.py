"""POST /research: generate a cited report for a topic.

Visitor protection (rate limit, daily quota, kill switch) is handled by the
middleware in `app.api.protection`. `LLMLimitReachedError` raised while
generating is *not* caught here: the app-wide handler turns it into a 503.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, StringConstraints, field_validator

from app.api.protection import get_usage_limiter
from app.services.llm import (
    InvalidLLMRequestError,
    LLMError,
    LLMTimeoutError,
    MissingAPIKeyError,
)
from app.services.report import (
    DEFAULT_LANGUAGE,
    NoSourcesError,
    ReportError,
    ReportService,
    ResearchReport,
    UnsupportedLanguageError,
    normalize_language,
)
from app.services.search import (
    InvalidSearchQueryError,
    SearchError,
    SearchTimeoutError,
)
from app.services.usage import UsageLimiter

MAX_QUERY_LENGTH = 300

router = APIRouter()


class ResearchRequest(BaseModel):
    query: Annotated[
        str,
        StringConstraints(strip_whitespace=True, min_length=1, max_length=MAX_QUERY_LENGTH),
    ]
    language: str = DEFAULT_LANGUAGE

    @field_validator("language")
    @classmethod
    def _supported_language(cls, value: str) -> str:
        return normalize_language(value)


def get_report_service(
    limiter: UsageLimiter = Depends(get_usage_limiter),
) -> ReportService:
    """Dependency: a report service wired to the app's shared usage limiter."""
    return ReportService(usage_limiter=limiter)


# Most specific exception types first. Messages are generic on purpose.
_ERROR_RESPONSES: tuple[tuple[type[Exception], int, str], ...] = (
    (InvalidSearchQueryError, 422, "The research query is invalid."),
    (UnsupportedLanguageError, 422, "The requested language is not supported."),
    (NoSourcesError, 422, "No usable web sources could be extracted for this topic."),
    (SearchTimeoutError, 504, "The web search timed out. Please try again."),
    (SearchError, 502, "The web search failed. Please try again later."),
    (MissingAPIKeyError, 503, "The report generator is not configured."),
    (LLMTimeoutError, 504, "The report generator timed out. Please try again."),
    (InvalidLLMRequestError, 500, "The report request could not be built."),
    (LLMError, 502, "The report generator failed. Please try again later."),
)


@router.post("/research", response_model=ResearchReport)
def create_research_report(
    request: ResearchRequest,
    service: ReportService = Depends(get_report_service),
) -> ResearchReport:
    """Search the web, extract up to 5 sources and generate a cited Markdown report."""
    try:
        return service.generate(request.query, request.language)
    except (SearchError, ReportError, LLMError) as exc:
        status_code, detail = next(
            ((code, text) for kind, code, text in _ERROR_RESPONSES if isinstance(exc, kind)),
            (500, "Report generation failed."),
        )
        raise HTTPException(status_code=status_code, detail=detail) from exc
