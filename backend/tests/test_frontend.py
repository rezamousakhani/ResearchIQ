import json

import httpx
import pytest

from frontend.app import (
    DEFAULT_API_BASE_URL,
    ResearchAPIError,
    format_token_usage,
    get_api_base_url,
    request_research,
)


def success_payload() -> dict[str, object]:
    return {
        "query": "battery research",
        "language": "English",
        "report_markdown": "## Executive Summary\nExample report.",
        "extracted_sources": 1,
        "failed_sources": 0,
        "sources": [
            {
                "number": 1,
                "title": "Example source",
                "url": "https://example.com/source",
                "status": "extracted",
            }
        ],
        "usage": {
            "prompt_tokens": 10,
            "completion_tokens": 5,
            "total_tokens": 15,
        },
    }


def test_api_base_url_defaults_and_reads_environment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("API_BASE_URL", raising=False)
    assert get_api_base_url() == DEFAULT_API_BASE_URL

    monkeypatch.setenv("API_BASE_URL", "http://backend.test/")
    assert get_api_base_url() == "http://backend.test"


def test_request_sends_exact_payload_and_preserves_visitor_cookie() -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        headers = (
            {"set-cookie": "researchiq_visitor=visitor123; Path=/; HttpOnly"}
            if len(requests) == 1
            else {}
        )
        return httpx.Response(200, headers=headers, json=success_payload())

    with httpx.Client(
        base_url="http://backend.test",
        transport=httpx.MockTransport(handler),
    ) as client:
        request_research(client, "battery research", "English")
        request_research(client, "battery research", "English")

    assert [request.url.path for request in requests] == ["/research", "/research"]
    assert [json.loads(request.content) for request in requests] == [
        {"query": "battery research", "language": "English"},
        {"query": "battery research", "language": "English"},
    ]
    assert "researchiq_visitor=visitor123" in requests[1].headers["cookie"]


@pytest.mark.parametrize(
    ("status_code", "message"),
    [
        (422, "The request was invalid or no usable sources were found."),
        (
            429,
            "The research request limit has been reached. "
            "The request was not retried automatically.",
        ),
        (500, "The backend could not prepare the report."),
        (502, "The search or report provider failed."),
        (503, "The report service is unavailable or not configured."),
        (504, "The search or report provider timed out."),
    ],
)
def test_http_errors_are_clear_and_not_retried(
    status_code: int, message: str
) -> None:
    request_count = 0

    def handler(_: httpx.Request) -> httpx.Response:
        nonlocal request_count
        request_count += 1
        return httpx.Response(status_code, json={"detail": "backend detail"})

    with httpx.Client(
        base_url="http://backend.test",
        transport=httpx.MockTransport(handler),
    ) as client:
        with pytest.raises(ResearchAPIError) as error:
            request_research(client, "battery research", "English")

    assert error.value.user_message() == message
    assert request_count == 1


def test_retry_after_is_reported_without_retrying() -> None:
    request_count = 0

    def handler(_: httpx.Request) -> httpx.Response:
        nonlocal request_count
        request_count += 1
        return httpx.Response(429, headers={"Retry-After": "12"})

    with httpx.Client(
        base_url="http://backend.test",
        transport=httpx.MockTransport(handler),
    ) as client:
        with pytest.raises(ResearchAPIError) as error:
            request_research(client, "battery research", "English")

    assert "Wait at least 12 seconds before retrying." in error.value.user_message()
    assert request_count == 1


def test_token_usage_handles_null_usage_and_null_fields() -> None:
    assert format_token_usage(None) == "Token usage is unavailable."
    assert format_token_usage(
        {"prompt_tokens": None, "completion_tokens": 5, "total_tokens": None}
    ) == "Prompt: not reported | Completion: 5 | Total: not reported"
