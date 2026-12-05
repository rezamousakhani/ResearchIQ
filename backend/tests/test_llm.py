"""LLM service tests. HTTP uses httpx.MockTransport; no real API calls are made."""

import json
from collections.abc import Callable
from typing import Any

import httpx
import pytest

from app.config import Settings
from app.services.llm import (
    InvalidLLMRequestError,
    InvalidLLMResponseError,
    LLMAPIError,
    LLMError,
    LLMResponse,
    LLMService,
    LLMTimeoutError,
    MissingAPIKeyError,
    TokenUsage,
)

API_KEY = "sk-test-super-secret"
BASE_URL = "https://llm.example.com/v1"

Handler = Callable[[httpx.Request], httpx.Response]


def make_settings(api_key: str | None = API_KEY, **overrides: Any) -> Settings:
    # _env_file=None keeps a developer's local .env out of the tests.
    return Settings(
        _env_file=None,
        llm_api_key=api_key,
        llm_base_url=overrides.pop("llm_base_url", BASE_URL),
        llm_model=overrides.pop("llm_model", "test-model"),
        **overrides,
    )


def make_service(handler: Handler, settings: Settings | None = None) -> LLMService:
    client = httpx.Client(transport=httpx.MockTransport(handler))
    return LLMService(settings=settings or make_settings(), client=client)


def completion(
    content: Any = "Hello!", usage: dict[str, Any] | None = None
) -> dict[str, Any]:
    body: dict[str, Any] = {"choices": [{"message": {"role": "assistant", "content": content}}]}
    if usage is not None:
        body["usage"] = usage
    return body


def ok_handler(body: Any) -> Handler:
    return lambda request: httpx.Response(200, json=body)


# --- success ----------------------------------------------------------


def test_generate_returns_text() -> None:
    service = make_service(ok_handler(completion("Generated text")))

    result = service.generate("Hi")

    assert isinstance(result, LLMResponse)
    assert result.text == "Generated text"
    assert result.usage is None


def test_request_shape_and_auth_header() -> None:
    captured: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        return httpx.Response(200, json=completion())

    make_service(handler).generate(
        "User question", system_prompt="Be brief.", temperature=0.7, max_tokens=256
    )

    request = captured[0]
    assert request.method == "POST"
    assert str(request.url) == f"{BASE_URL}/chat/completions"
    assert request.headers["Authorization"] == f"Bearer {API_KEY}"
    payload = json.loads(request.content)
    assert payload["model"] == "test-model"
    assert payload["temperature"] == 0.7
    assert payload["max_tokens"] == 256
    assert payload["messages"] == [
        {"role": "system", "content": "Be brief."},
        {"role": "user", "content": "User question"},
    ]


def test_system_prompt_is_optional() -> None:
    captured: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(json.loads(request.content))
        return httpx.Response(200, json=completion())

    make_service(handler).generate("Only user")

    assert captured[0]["messages"] == [{"role": "user", "content": "Only user"}]


def test_default_temperature_and_max_tokens_are_sent() -> None:
    captured: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(json.loads(request.content))
        return httpx.Response(200, json=completion())

    make_service(handler).generate("Hi")

    assert "temperature" in captured[0]
    assert captured[0]["max_tokens"] >= 1


def test_trailing_slash_in_base_url_is_handled() -> None:
    captured: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        return httpx.Response(200, json=completion())

    settings = make_settings(llm_base_url=f"{BASE_URL}/")
    make_service(handler, settings).generate("Hi")

    assert str(captured[0].url) == f"{BASE_URL}/chat/completions"


# --- token usage ------------------------------------------------------


def test_usage_is_returned_when_available() -> None:
    usage = {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15}
    service = make_service(ok_handler(completion(usage=usage)))

    result = service.generate("Hi")

    assert result.usage == TokenUsage(
        prompt_tokens=10, completion_tokens=5, total_tokens=15
    )


def test_usage_total_is_computed_when_missing() -> None:
    usage = {"prompt_tokens": 7, "completion_tokens": 3}
    service = make_service(ok_handler(completion(usage=usage)))

    result = service.generate("Hi")

    assert result.usage is not None
    assert result.usage.total_tokens == 10


@pytest.mark.parametrize("usage", [None, {}, "nope", {"prompt_tokens": "x"}])
def test_usage_is_none_when_absent_or_unusable(usage: Any) -> None:
    body = completion()
    if usage is not None:
        body["usage"] = usage
    service = make_service(ok_handler(body))

    assert service.generate("Hi").usage is None


# --- missing API key --------------------------------------------------


@pytest.mark.parametrize("key", [None, "", "   "])
def test_missing_api_key_raises_without_calling_api(key: str | None) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise AssertionError("the API must not be called without a key")

    service = make_service(handler, make_settings(api_key=key))

    with pytest.raises(MissingAPIKeyError):
        service.generate("Hi")


# --- timeout ----------------------------------------------------------


def test_timeout_raises_llm_timeout_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timed out", request=request)

    with pytest.raises(LLMTimeoutError):
        make_service(handler).generate("Hi")


# --- API errors -------------------------------------------------------


@pytest.mark.parametrize("status", [400, 401, 404, 429, 500, 503])
def test_http_error_status_raises_api_error(status: int) -> None:
    service = make_service(lambda request: httpx.Response(status, json={"error": {}}))

    with pytest.raises(LLMAPIError) as exc_info:
        service.generate("Hi")

    assert exc_info.value.status_code == status
    assert str(status) in str(exc_info.value)


def test_network_error_raises_api_error_without_status() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused", request=request)

    with pytest.raises(LLMAPIError) as exc_info:
        make_service(handler).generate("Hi")

    assert exc_info.value.status_code is None


def test_error_messages_never_contain_api_key() -> None:
    # Some providers echo the credential back in their error body.
    body = {"error": {"message": f"Incorrect API key provided: {API_KEY}"}}
    service = make_service(lambda request: httpx.Response(401, json=body))

    with pytest.raises(LLMAPIError) as exc_info:
        service.generate("Hi")

    assert API_KEY not in str(exc_info.value)
    assert API_KEY not in repr(exc_info.value)


def test_api_key_is_not_exposed_by_settings_repr() -> None:
    assert API_KEY not in repr(make_settings())


# --- malformed responses ----------------------------------------------


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"choices": []},
        {"choices": [{}]},
        {"choices": [{"message": {}}]},
        {"choices": [{"message": {"content": None}}]},
        {"choices": [{"message": {"content": "   "}}]},
        {"choices": [{"message": {"content": 123}}]},
        {"choices": "not-a-list"},
        {"choices": [None]},
        ["unexpected", "list"],
        "just a string",
        None,
    ],
)
def test_malformed_body_raises_invalid_response(body: Any) -> None:
    service = make_service(ok_handler(body))

    with pytest.raises(InvalidLLMResponseError):
        service.generate("Hi")


def test_non_json_body_raises_invalid_response() -> None:
    service = make_service(
        lambda request: httpx.Response(200, content=b"<html>oops</html>")
    )

    with pytest.raises(InvalidLLMResponseError):
        service.generate("Hi")


# --- request validation -----------------------------------------------


@pytest.mark.parametrize("prompt", ["", "   ", "\n"])
def test_empty_user_prompt_is_rejected(prompt: str) -> None:
    service = make_service(lambda request: httpx.Response(200, json=completion()))

    with pytest.raises(InvalidLLMRequestError):
        service.generate(prompt)


@pytest.mark.parametrize("temperature", [-0.1, 2.1])
def test_out_of_range_temperature_is_rejected(temperature: float) -> None:
    service = make_service(lambda request: httpx.Response(200, json=completion()))

    with pytest.raises(InvalidLLMRequestError):
        service.generate("Hi", temperature=temperature)


@pytest.mark.parametrize("max_tokens", [0, -5])
def test_invalid_max_tokens_is_rejected(max_tokens: int) -> None:
    service = make_service(lambda request: httpx.Response(200, json=completion()))

    with pytest.raises(InvalidLLMRequestError):
        service.generate("Hi", max_tokens=max_tokens)


# --- exception hierarchy ----------------------------------------------


def test_all_exceptions_share_a_base_class() -> None:
    for exc in (
        InvalidLLMRequestError,
        MissingAPIKeyError,
        LLMTimeoutError,
        LLMAPIError,
        InvalidLLMResponseError,
    ):
        assert issubclass(exc, LLMError)


# --- reasoning effort -------------------------------------------------


def capture_payloads(**generate_kwargs: Any) -> list[dict[str, Any]]:
    payloads: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        payloads.append(json.loads(request.content))
        return httpx.Response(200, json=completion())

    make_service(handler).generate("Hi", **generate_kwargs)
    return payloads


def test_payload_includes_low_reasoning_effort() -> None:
    payloads = capture_payloads()

    assert payloads[0]["reasoning_effort"] == "low"


def test_reasoning_effort_is_sent_with_custom_parameters_and_system_prompt() -> None:
    payloads = capture_payloads(system_prompt="Be brief.", temperature=0.9, max_tokens=64)

    payload = payloads[0]
    assert payload["reasoning_effort"] == "low"
    assert payload["temperature"] == 0.9
    assert payload["max_tokens"] == 64
    assert [m["role"] for m in payload["messages"]] == ["system", "user"]


def test_payload_keys_are_exactly_the_expected_ones() -> None:
    payloads = capture_payloads()

    assert set(payloads[0]) == {
        "model",
        "messages",
        "temperature",
        "max_tokens",
        "reasoning_effort",
    }
