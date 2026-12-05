"""ResearchIQ Streamlit frontend."""

import os
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from math import ceil
from typing import Any

import httpx
import streamlit as st

DEFAULT_API_BASE_URL = "http://127.0.0.1:8000"
API_CLIENT_STATE_KEY = "researchiq_api_client"
API_BASE_URL_STATE_KEY = "researchiq_api_base_url"
RESULT_STATE_KEY = "researchiq_last_result"
API_TIMEOUT = httpx.Timeout(120.0, connect=10.0)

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


def _render_rtl_styles(input_language: str, report_language: str | None) -> None:
    rules = []
    if input_language == "Persian":
        rules.append(
            """
            .st-key-research-query input {
                direction: rtl;
                text-align: right;
            }
            """
        )
    if report_language == "Persian":
        rules.append(
            """
            .st-key-report-output,
            .st-key-source-list {
                direction: rtl;
                text-align: right;
            }
            .st-key-report-output [data-testid="stMarkdownContainer"] {
                direction: rtl;
                text-align: right;
            }
            """
        )
    if not rules:
        return
    st.markdown(
        f"""
        <style>
        {"".join(rules)}
        </style>
        """,
        unsafe_allow_html=True,
    )


def _render_result(result: dict[str, Any]) -> None:
    st.subheader("Research report")
    with st.container(key="report-output"):
        st.markdown(result["report_markdown"])

    extracted, failed = st.columns(2)
    extracted.metric("Sources extracted", result["extracted_sources"])
    failed.metric("Sources failed", result["failed_sources"])

    st.subheader("Sources")
    with st.container(key="source-list"):
        for source in result["sources"]:
            number = source["number"]
            prefix = f"[{number}] " if number is not None else ""
            st.text(f"{prefix}{source['title']}")
            st.caption(f"Status: {source['status']}")
            if source["url"]:
                st.link_button("Open source", source["url"])
            else:
                st.caption("Source URL unavailable.")

    st.subheader("Token usage")
    st.write(format_token_usage(result.get("usage")))


def main() -> None:
    st.set_page_config(page_title="ResearchIQ", page_icon="🔎")
    st.title("ResearchIQ")
    st.write(
        "Research a topic using web sources and generate a cited report."
    )

    with st.form("research-form"):
        query = st.text_input(
            "Research topic",
            placeholder="e.g. Solid-state batteries",
            max_chars=300,
            key="research-query",
        )
        language = st.selectbox(
            "Report language",
            options=("English", "Persian"),
            index=0,
            key="research-language",
        )
        submitted = st.form_submit_button("Research", type="primary")

    if submitted:
        st.session_state.pop(RESULT_STATE_KEY, None)
        if not query.strip():
            st.error("Enter a research topic before submitting.")
            return

        try:
            with st.spinner("Researching your topic..."):
                result = request_research(get_api_client(), query.strip(), language)
        except ResearchAPIError as exc:
            st.error(exc.user_message())
        else:
            st.session_state[RESULT_STATE_KEY] = result

    result = st.session_state.get(RESULT_STATE_KEY)
    _render_rtl_styles(
        language,
        result.get("language") if result is not None else None,
    )
    if result is not None:
        _render_result(result)


if __name__ == "__main__":
    main()
