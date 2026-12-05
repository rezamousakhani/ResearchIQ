"""ResearchIQ Streamlit frontend."""

import os
import sys
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from math import ceil
from pathlib import Path
from typing import Any

import httpx
import streamlit as st
import streamlit.components.v1 as components

# `streamlit run frontend/app.py` puts frontend/ (not the repo root) on sys.path.
_REPO_ROOT = str(Path(__file__).resolve().parents[1])
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

from frontend import globe, report_view, theme  # noqa: E402

PRODUCT_NAME = "ResearchIQ"
REPORT_LANGUAGE = "English"
DEFAULT_API_BASE_URL = "http://127.0.0.1:8000"
API_CLIENT_STATE_KEY = "researchiq_api_client"
API_BASE_URL_STATE_KEY = "researchiq_api_base_url"
RESULT_STATE_KEY = "researchiq_last_result"
ERROR_STATE_KEY = "researchiq_last_error"
QUERY_KEY = "research-query"
STARTER_KEY = "riq-starter"
API_TIMEOUT = httpx.Timeout(120.0, connect=10.0)

STARTER_TOPICS = (
    "Solid-state batteries",
    "Global semiconductor supply chain",
    "CRISPR gene therapy advances",
    "Offshore wind energy outlook",
)
LOADING_MESSAGE = "Reading sources and writing your report. This can take up to a minute."
SEARCH_PLACEHOLDER = "Enter a topic, e.g. solid-state batteries"

HTTP_ERROR_MESSAGES = {
    422: "The request was invalid or no usable sources were found.",
    429: "The research request limit has been reached.",
    500: "The backend could not prepare the report.",
    502: "The search or report provider failed.",
    503: "The report service is unavailable or not configured.",
    504: "The search or report provider timed out.",
}


class ResearchAPIError(Exception):
    def __init__(
        self,
        status_code: int | None,
        message: str,
        retry_after_seconds: int | None = None,
        retry_after_provided: bool = False,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.retry_after_seconds = retry_after_seconds
        self.retry_after_provided = retry_after_provided

    def user_message(self) -> str:
        if self.status_code is None:
            return str(self)

        message = HTTP_ERROR_MESSAGES.get(
            self.status_code, f"The backend returned HTTP {self.status_code}."
        )
        if self.retry_after_seconds is not None:
            unit = "second" if self.retry_after_seconds == 1 else "seconds"
            message += (
                f" Wait at least {self.retry_after_seconds} {unit} before retrying."
            )
        elif self.retry_after_provided:
            message += " Follow the server's Retry-After instruction before retrying."
        if self.status_code == 429:
            message += " The request was not retried automatically."
        return message


def get_api_base_url() -> str:
    """Read the backend URL without exposing it in the UI or logs."""
    configured_url = os.environ.get("API_BASE_URL", DEFAULT_API_BASE_URL).strip()
    return configured_url.rstrip("/") or DEFAULT_API_BASE_URL


def get_api_client() -> httpx.Client:
    """Return a persistent, per-Streamlit-session client and cookie jar."""
    base_url = get_api_base_url()
    client = st.session_state.get(API_CLIENT_STATE_KEY)
    if (
        isinstance(client, httpx.Client)
        and st.session_state.get(API_BASE_URL_STATE_KEY) == base_url
    ):
        return client

    if isinstance(client, httpx.Client):
        client.close()

    try:
        client = httpx.Client(base_url=base_url, timeout=API_TIMEOUT)
    except (httpx.InvalidURL, ValueError) as exc:
        raise ResearchAPIError(
            None, "API_BASE_URL is not a valid backend URL."
        ) from exc

    st.session_state[API_CLIENT_STATE_KEY] = client
    st.session_state[API_BASE_URL_STATE_KEY] = base_url
    return client


def _parse_retry_after(value: str | None) -> int | None:
    if not value:
        return None

    try:
        return max(0, int(value.strip()))
    except ValueError:
        pass

    try:
        retry_at = parsedate_to_datetime(value)
    except (TypeError, ValueError, OverflowError):
        return None
    if retry_at is None:
        return None
    if retry_at.tzinfo is None:
        retry_at = retry_at.replace(tzinfo=UTC)
    return max(0, ceil((retry_at - datetime.now(UTC)).total_seconds()))


def _validate_response(payload: object) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise ResearchAPIError(200, "The backend returned an unexpected response.")

    string_fields = ("query", "language", "report_markdown")
    if any(not isinstance(payload.get(field), str) for field in string_fields):
        raise ResearchAPIError(200, "The backend returned an unexpected response.")

    count_fields = ("extracted_sources", "failed_sources")
    if any(
        not isinstance(payload.get(field), int)
        or isinstance(payload.get(field), bool)
        for field in count_fields
    ):
        raise ResearchAPIError(200, "The backend returned an unexpected response.")

    sources = payload.get("sources")
    if not isinstance(sources, list):
        raise ResearchAPIError(200, "The backend returned an unexpected response.")
    for source in sources:
        if (
            not isinstance(source, dict)
            or not isinstance(source.get("title"), str)
            or not isinstance(source.get("url"), str)
            or not isinstance(source.get("status"), str)
            or source.get("status") not in {"extracted", "failed"}
            or (
                source.get("number") is not None
                and (
                    not isinstance(source.get("number"), int)
                    or isinstance(source.get("number"), bool)
                )
            )
        ):
            raise ResearchAPIError(200, "The backend returned an unexpected response.")

    usage = payload.get("usage")
    if usage is not None:
        if not isinstance(usage, dict) or any(
            value is not None
            and (not isinstance(value, int) or isinstance(value, bool))
            for value in (
                usage.get("prompt_tokens"),
                usage.get("completion_tokens"),
                usage.get("total_tokens"),
            )
        ):
            raise ResearchAPIError(200, "The backend returned an unexpected response.")

    return payload


def request_research(
    client: httpx.Client, query: str, language: str
) -> dict[str, Any]:
    """Submit exactly one research request; the client retains visitor cookies."""
    try:
        response = client.post(
            "/research",
            json={"query": query, "language": language},
        )
    except httpx.RequestError as exc:
        raise ResearchAPIError(
            None, "Could not connect to the ResearchIQ backend."
        ) from exc

    if not response.is_success:
        retry_after = response.headers.get("Retry-After")
        raise ResearchAPIError(
            response.status_code,
            "The backend request failed.",
            retry_after_seconds=_parse_retry_after(retry_after),
            retry_after_provided=retry_after is not None,
        )

    try:
        payload = response.json()
    except ValueError as exc:
        raise ResearchAPIError(
            response.status_code, "The backend returned an unreadable response."
        ) from exc
    return _validate_response(payload)


def format_token_usage(usage: object) -> str:
    if usage is None or not isinstance(usage, dict):
        return "Token usage is unavailable."

    labels = (
        ("prompt_tokens", "Prompt"),
        ("completion_tokens", "Completion"),
        ("total_tokens", "Total"),
    )
    values = []
    for field, label in labels:
        value = usage.get(field)
        rendered = (
            str(value)
            if isinstance(value, int) and not isinstance(value, bool)
            else "not reported"
        )
        values.append(f"{label}: {rendered}")
    return " | ".join(values)


# --- presentation ---------------------------------------------------------
# Everything below only presents data. Dynamic text is either rendered by
# st.markdown *without* unsafe_allow_html (report body) or passed through the
# escaping helpers in report_view before being placed in our own static markup.


def _html(fragment: str) -> None:
    st.markdown(fragment, unsafe_allow_html=True)


def _is_mobile() -> bool:
    try:
        return report_view.looks_mobile(st.context.headers.get("user-agent", ""))
    except Exception:  # headers unavailable (older Streamlit, tests)
        return False


def _apply_starter_topic() -> None:
    """Pill callback: fill the input only. Never submits (saves quota)."""
    topic = st.session_state.get(STARTER_KEY)
    if topic:
        st.session_state[QUERY_KEY] = topic
        st.session_state[STARTER_KEY] = None


def _render_topbar() -> None:
    _html(
        '<div class="riq-top"><span class="riq-wm">Research<b>IQ</b></span>'
        '<span class="riq-demo">Public demo</span></div>'
    )


def _search_form(variant: str) -> tuple[bool, str]:
    """The research form; `variant` is "hero" (landing) or "compact" (report)."""
    with st.container(key=f"riq-search-{variant}"):
        with st.form("research-form"):
            field, action = st.columns([6, 1.4])
            with field:
                query = st.text_input(
                    "Research topic",
                    placeholder=SEARCH_PLACEHOLDER,
                    max_chars=300,
                    key=QUERY_KEY,
                    label_visibility="collapsed",
                )
            with action:
                submitted = st.form_submit_button(
                    "Research", type="primary", use_container_width=True
                )
    return submitted, query


def _handle_submission(query: str, status: Any) -> None:
    """Run one research request, store the outcome, then rerun to switch views."""
    st.session_state.pop(RESULT_STATE_KEY, None)
    st.session_state.pop(ERROR_STATE_KEY, None)

    if not query.strip():
        st.session_state[ERROR_STATE_KEY] = {
            "message": "Enter a research topic before submitting.",
            "hint": "Try one of the starter topics below.",
        }
        st.rerun()

    try:
        with status:
            with st.spinner(LOADING_MESSAGE):
                result = request_research(get_api_client(), query.strip(), REPORT_LANGUAGE)
    except ResearchAPIError as exc:
        st.session_state[ERROR_STATE_KEY] = {
            "message": exc.user_message(),
            "hint": report_view.error_hint(exc.status_code),
        }
    else:
        st.session_state[RESULT_STATE_KEY] = result
    st.rerun()


def _show_error(error: dict[str, str]) -> None:
    _html(report_view.notice_html(error["message"], error.get("hint", "")))


def _render_landing(error: dict[str, str] | None) -> None:
    _render_topbar()
    copy_column, globe_column = st.columns([1.12, 0.88], gap="medium")
    with copy_column:
        with st.container(key="riq-hero"):
            _html(
                '<div class="riq-eyebrow">Web research · Cited reports</div>'
                '<h1 class="riq-hero-h1">Research any topic.<br>Get a cited brief.</h1>'
                '<p class="riq-hero-p">ResearchIQ searches the web, reads up to five sources, '
                "and writes a structured report where every claim points back to its source.</p>"
            )
            submitted, query = _search_form("hero")
            status = st.container()
            if error and not submitted:
                with status:
                    _show_error(error)
            with st.container(key="riq-pills"):
                st.pills(
                    "Starter topics",
                    STARTER_TOPICS,
                    selection_mode="single",
                    key=STARTER_KEY,
                    label_visibility="collapsed",
                    on_change=_apply_starter_topic,
                )
            _html(
                '<div class="riq-trust"><span>Up to 5 web sources</span>'
                "<span>Inline citations</span><span>Usage limits apply</span></div>"
            )
    with globe_column:
        with st.container(key="riq-globe"):
            components.html(
                globe.interactive_globe_html(),
                height=500,
                scrolling=False,
                tab_index=-1,
            )
    if submitted:
        _handle_submission(query, status)


def _render_report_body(result: dict[str, Any]) -> None:
    numbers = report_view.cited_numbers(result["sources"])
    markdown = result["report_markdown"]
    parts = report_view.split_report(markdown)
    summary_index = next(
        (i for i, s in enumerate(parts.sections) if report_view.is_summary(s.title)), None
    )

    def linked(text: str) -> str:
        return report_view.link_citations(text, numbers)

    with st.container(key="riq-report"):
        if summary_index is None:  # unexpected shape: show everything, split nothing
            st.markdown(linked(markdown))
            return
        if parts.preamble:
            st.markdown(linked(parts.preamble))
        number = 0
        last = len(parts.sections) - 1
        for index, section in enumerate(parts.sections):
            if index == summary_index:
                with st.container(key="riq-summary"):
                    _html('<div class="riq-eyebrow">Executive Summary</div>')
                    st.markdown(linked(section.body))
            elif index == last and report_view.is_references(section.title):
                with st.expander("Reference list (as written by the model)"):
                    st.markdown(section.body)
            else:
                number += 1
                _html(report_view.section_heading_html(number, section.title))
                st.markdown(linked(section.body))
    _html(
        '<div class="riq-foot">AI-generated from the sources shown. '
        "Verify important claims against the original pages.</div>"
    )


def _render_sources(result: dict[str, Any], mobile: bool) -> None:
    sources = result["sources"]
    cards = report_view.source_cards_html(sources) + report_view.failed_sources_html(sources)
    extracted, failed = result["extracted_sources"], result["failed_sources"]
    if mobile:
        with st.expander(f"Sources · {extracted} read · {failed} failed", expanded=False):
            _html(cards)
    else:
        _html(
            '<div class="riq-rail-head"><span class="riq-eyebrow">Sources</span>'
            f'<span class="riq-rail-count">{extracted} read</span></div>{cards}'
        )
    with st.expander("Run details"):
        _html(
            report_view.run_details_html(
                extracted,
                failed,
                str(result["language"]),
                format_token_usage(result.get("usage")),
            )
        )


def _render_report(result: dict[str, Any]) -> None:
    _render_topbar()
    submitted, query = _search_form("compact")
    status = st.container()

    extracted, failed = result["extracted_sources"], result["failed_sources"]
    heading, action = st.columns([4, 1], vertical_alignment="bottom")
    with heading:
        _html(
            '<div class="riq-eyebrow" style="margin-top:40px">Research brief · '
            f"{report_view.esc(report_view.coverage_label(extracted, failed))}</div>"
        )
    with action:
        with st.container(key="riq-download"):
            st.download_button(
                "Download Markdown",
                data=report_view.build_markdown_export(result["query"], result["report_markdown"]),
                file_name=report_view.report_filename(result["query"]),
                mime="text/markdown",
                icon=":material/download:",
                key="riq-download-button",
            )
    _html(f'<h1 class="riq-h1">{report_view.esc(result["query"])}</h1>')

    main_col, rail_col = st.columns([7, 3], gap="large")
    with main_col:
        _render_report_body(result)
    with rail_col:
        _render_sources(result, _is_mobile())

    if submitted:
        _handle_submission(query, status)


def main() -> None:
    st.set_page_config(
        page_title=PRODUCT_NAME,
        page_icon=":material/travel_explore:",
        layout="wide",
    )
    _html(f"<style>{theme.build_css()}</style>")

    result = st.session_state.get(RESULT_STATE_KEY)
    if result is not None:
        _render_report(result)
    else:
        _render_landing(st.session_state.get(ERROR_STATE_KEY))


if __name__ == "__main__":
    main()
