"""Research pipeline: search the web, then extract each result page.

Failure semantics:
- Search-level failures (invalid query, provider timeout or error) raise the
  existing `SearchError` subclasses unchanged.
- Page-level failures never raise; they are recorded on the affected source
  with status `FAILED`, and the pipeline continues with the remaining pages.
"""

import logging
from enum import StrEnum

from pydantic import BaseModel, ConfigDict

from app.diagnostics import get_http_status_code, request_id_context
from app.services.extraction import ExtractedPage, PageExtractor
from app.services.search import (
    MAX_RESULTS_LIMIT,
    InvalidSearchQueryError,
    SearchResult,
    SearchService,
)

logger = logging.getLogger(__name__)


class SourceStatus(StrEnum):
    """Outcome of extracting one search result."""

    EXTRACTED = "extracted"
    FAILED = "failed"


class ResearchSource(BaseModel):
    """A search result together with its extraction outcome."""

    model_config = ConfigDict(frozen=True)

    search_result: SearchResult
    status: SourceStatus
    page: ExtractedPage | None = None
    error_type: str | None = None
    error: str | None = None


class ResearchResult(BaseModel):
    """Output of one research run."""

    model_config = ConfigDict(frozen=True)

    query: str
    sources: list[ResearchSource]

    @property
    def extracted_sources(self) -> list[ResearchSource]:
        return [s for s in self.sources if s.status is SourceStatus.EXTRACTED]

    @property
    def failed_sources(self) -> list[ResearchSource]:
        return [s for s in self.sources if s.status is SourceStatus.FAILED]


class ResearchService:
    """Search for a topic and extract the content of each result.

    Both collaborators are injectable so tests can mock them.
    """

    def __init__(
        self,
        search_service: SearchService | None = None,
        extractor: PageExtractor | None = None,
    ) -> None:
        self._search_service = search_service or SearchService()
        self._extractor = extractor or PageExtractor()

    def research(self, query: str) -> ResearchResult:
        """Run the pipeline for `query` (at most 5 sources)."""
        clean_query = self._validate_query(query)
        results = self._search_service.search(clean_query, max_results=MAX_RESULTS_LIMIT)
        sources = [self._extract_source(r) for r in results[:MAX_RESULTS_LIMIT]]
        extracted_count = sum(s.status is SourceStatus.EXTRACTED for s in sources)
        failed_count = sum(s.status is SourceStatus.FAILED for s in sources)
        logger.info(
            "event=research_extraction_completed request_id=%s "
            "search_results=%d extracted_pages=%d extraction_failures=%d",
            request_id_context.get(),
            len(sources),
            extracted_count,
            failed_count,
        )
        return ResearchResult(query=clean_query, sources=sources)

    def _extract_source(self, result: SearchResult) -> ResearchSource:
        try:
            page = self._extractor.extract(result.url)
        except Exception as exc:  # one bad page must not abort the whole run
            logger.warning(
                "event=page_extraction_failed request_id=%s exception_class=%s "
                "status_code=%s",
                request_id_context.get(),
                type(exc).__name__,
                get_http_status_code(exc),
            )
            return ResearchSource(
                search_result=result,
                status=SourceStatus.FAILED,
                error_type=type(exc).__name__,
                error=str(exc),
            )
        return ResearchSource(
            search_result=result, status=SourceStatus.EXTRACTED, page=page
        )

    @staticmethod
    def _validate_query(query: str) -> str:
        clean_query = (query or "").strip()
        if not clean_query:
            raise InvalidSearchQueryError("Research query must not be empty.")
        return clean_query
