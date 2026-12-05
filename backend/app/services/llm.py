"""Minimal LLM service for any OpenAI-compatible `/chat/completions` API.

Security: the API key is only ever sent in the `Authorization` header. It is
never logged, and no exception message contains the key or the provider's
response body (some providers echo credentials in error messages).
"""

from contextlib import AbstractContextManager, nullcontext
from typing import Any

import httpx
from pydantic import BaseModel, ConfigDict

from app.config import Settings, get_settings

DEFAULT_TEMPERATURE = 0.2
DEFAULT_MAX_TOKENS = 1024
DEFAULT_TIMEOUT_SECONDS = 60
CONNECT_TIMEOUT_SECONDS = 10
MIN_TEMPERATURE = 0.0
MAX_TEMPERATURE = 2.0
# Without this, reasoning models can spend all of max_tokens on reasoning and
# return empty content.
REASONING_EFFORT = "low"


class LLMError(Exception):
    """Base class for LLM service failures."""


class InvalidLLMRequestError(LLMError):
    """The prompt or generation parameters supplied by the caller are invalid."""


class MissingAPIKeyError(LLMError):
    """No LLM API key is configured (set LLM_API_KEY)."""


class LLMTimeoutError(LLMError):
    """The LLM provider did not respond in time."""


class LLMAPIError(LLMError):
    """The request failed: HTTP error status or network problem.

    `status_code` is None when no HTTP response was received.
    """

    def __init__(self, message: str, status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code


class InvalidLLMResponseError(LLMError):
    """The provider answered 2xx but the body is not a usable chat completion."""


class TokenUsage(BaseModel):
    """Token counts reported by the provider; each field may be missing."""

    model_config = ConfigDict(frozen=True)

    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    total_tokens: int | None = None


class LLMResponse(BaseModel):
    """Generated text plus token usage when the provider reports it."""

    model_config = ConfigDict(frozen=True)

    text: str
    usage: TokenUsage | None = None


class LLMService:
    """Call an OpenAI-compatible chat completions endpoint with httpx.

    Settings are reused from `app.config`. The HTTP client is injectable
    (e.g. `httpx.Client(transport=httpx.MockTransport(...))`) so tests never
    touch the network. The URL and auth header are set per request, so an
    injected client needs no special configuration.
    """

    def __init__(
        self,
        settings: Settings | None = None,
        client: httpx.Client | None = None,
        timeout: float = DEFAULT_TIMEOUT_SECONDS,
    ) -> None:
        self._settings = settings or get_settings()
        self._client = client
        self._timeout = timeout

    def generate(
        self,
        user_prompt: str,
        system_prompt: str | None = None,
        temperature: float = DEFAULT_TEMPERATURE,
        max_tokens: int = DEFAULT_MAX_TOKENS,
    ) -> LLMResponse:
        """Generate a completion for `user_prompt`, optionally with a system prompt."""
        messages = self._build_messages(user_prompt, system_prompt)
        self._validate_params(temperature, max_tokens)
        api_key = self._require_api_key()
        payload = {
            "model": self._settings.llm_model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "reasoning_effort": REASONING_EFFORT,
        }
        response = self._post(payload, api_key)
        return self._parse(response)

    # --- request ------------------------------------------------------

    @staticmethod
    def _build_messages(
        user_prompt: str, system_prompt: str | None
    ) -> list[dict[str, str]]:
        if not (user_prompt or "").strip():
            raise InvalidLLMRequestError("The user prompt must not be empty.")
        messages: list[dict[str, str]] = []
        if system_prompt and system_prompt.strip():
            messages.append({"role": "system", "content": system_prompt})
        messages.append({"role": "user", "content": user_prompt})
        return messages

    @staticmethod
    def _validate_params(temperature: float, max_tokens: int) -> None:
        if not MIN_TEMPERATURE <= temperature <= MAX_TEMPERATURE:
            raise InvalidLLMRequestError(
                f"temperature must be between {MIN_TEMPERATURE} and {MAX_TEMPERATURE}."
            )
        if max_tokens < 1:
            raise InvalidLLMRequestError("max_tokens must be at least 1.")

    def _require_api_key(self) -> str:
        secret = self._settings.llm_api_key
        key = secret.get_secret_value().strip() if secret is not None else ""
        if not key:
            raise MissingAPIKeyError("LLM_API_KEY is not configured.")
        return key

    @property
    def _endpoint(self) -> str:
        return f"{self._settings.llm_base_url.rstrip('/')}/chat/completions"

    def _open_client(self) -> AbstractContextManager[httpx.Client]:
        if self._client is not None:
            return nullcontext(self._client)
        timeout = httpx.Timeout(self._timeout, connect=CONNECT_TIMEOUT_SECONDS)
        return httpx.Client(timeout=timeout)

    def _post(self, payload: dict[str, Any], api_key: str) -> httpx.Response:
        headers = {"Authorization": f"Bearer {api_key}"}
        try:
            with self._open_client() as client:
                response = client.post(self._endpoint, json=payload, headers=headers)
        except httpx.TimeoutException:
            raise LLMTimeoutError("The LLM request timed out.") from None
        except httpx.HTTPError:
            raise LLMAPIError("A network error occurred calling the LLM API.") from None
        if response.status_code >= 400:
            raise LLMAPIError(
                f"The LLM API returned HTTP {response.status_code}.",
                status_code=response.status_code,
            )
        return response

    # --- response -----------------------------------------------------

    @classmethod
    def _parse(cls, response: httpx.Response) -> LLMResponse:
        try:
            body = response.json()
        except ValueError:
            raise InvalidLLMResponseError("The LLM response is not valid JSON.") from None
        text = cls._extract_text(body)
        return LLMResponse(text=text, usage=cls._extract_usage(body))

    @staticmethod
    def _extract_text(body: object) -> str:
        try:
            content = body["choices"][0]["message"]["content"]  # type: ignore[index]
        except (KeyError, IndexError, TypeError):
            raise InvalidLLMResponseError(
                "The LLM response has no message content."
            ) from None
        if not isinstance(content, str) or not content.strip():
            raise InvalidLLMResponseError("The LLM response content is empty.")
        return content

    @classmethod
    def _extract_usage(cls, body: object) -> TokenUsage | None:
        raw = body.get("usage") if isinstance(body, dict) else None
        if not isinstance(raw, dict):
            return None
        prompt = cls._as_count(raw.get("prompt_tokens"))
        completion = cls._as_count(raw.get("completion_tokens"))
        total = cls._as_count(raw.get("total_tokens"))
        if total is None and prompt is not None and completion is not None:
            total = prompt + completion
        if prompt is None and completion is None and total is None:
            return None
        return TokenUsage(
            prompt_tokens=prompt, completion_tokens=completion, total_tokens=total
        )

    @staticmethod
    def _as_count(value: object) -> int | None:
        # bool is a subclass of int; reject it explicitly.
        if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
            return value
        return None
