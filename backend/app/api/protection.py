"""FastAPI wiring for `UsageLimiter`: middleware, visitor cookie, error mapping.

Every route except `EXEMPT_PATHS` is protected. A future research endpoint
only needs to call `limiter.reserve_llm_call()` (see `get_usage_limiter`) right
before its LLM call; a `LLMLimitReachedError` raised there is turned into a 503.
"""

import re
from uuid import uuid4

from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse

from app.config import Settings
from app.diagnostics import request_id_context
from app.services.usage import UsageLimiter, UsageLimitError

VISITOR_COOKIE = "researchiq_visitor"
COOKIE_MAX_AGE_SECONDS = 365 * 24 * 3600
EXEMPT_PATHS = frozenset(
    {"/", "/health", "/docs", "/redoc", "/openapi.json", "/docs/oauth2-redirect"}
)
_VISITOR_ID_PATTERN = re.compile(r"[0-9a-f]{32}")


def get_usage_limiter(request: Request) -> UsageLimiter:
    """FastAPI dependency returning the app's limiter."""
    return request.app.state.usage_limiter


def client_ip(request: Request) -> str:
    """The direct peer address.

    `X-Forwarded-For` is deliberately ignored here: any client can forge it.
    (Uvicorn itself only rewrites the peer address for proxies listed in
    FORWARDED_ALLOW_IPS, which defaults to 127.0.0.1.)
    """
    return request.client.host if request.client else "unknown"


def error_response(exc: UsageLimitError) -> JSONResponse:
    headers = {"Retry-After": str(exc.retry_after)} if exc.retry_after else None
    return JSONResponse({"detail": str(exc)}, status_code=exc.status_code, headers=headers)


def _usage_limit_handler(request: Request, exc: Exception) -> Response:
    assert isinstance(exc, UsageLimitError)
    return error_response(exc)


def install_protection(app: FastAPI, limiter: UsageLimiter, settings: Settings) -> None:
    """Attach the limiter, the error handler and the visitor middleware to `app`."""
    app.state.usage_limiter = limiter
    app.add_exception_handler(UsageLimitError, _usage_limit_handler)

    @app.middleware("http")
    async def visitor_protection(request: Request, call_next):  # type: ignore[no-untyped-def]
        if request.url.path in EXEMPT_PATHS:
            return await call_next(request)

        request_id = uuid4().hex
        request_id_token = request_id_context.set(request_id)
        try:
            cookie_value = request.cookies.get(VISITOR_COOKIE, "")
            is_new_visitor = _VISITOR_ID_PATTERN.fullmatch(cookie_value) is None
            visitor_id = uuid4().hex if is_new_visitor else cookie_value

            try:
                limiter.admit(client_ip(request), visitor_id)
            except UsageLimitError as exc:
                response: Response = error_response(exc)
            else:
                response = await call_next(request)

            response.headers["X-Request-ID"] = request_id
            if is_new_visitor:
                response.set_cookie(
                    VISITOR_COOKIE,
                    visitor_id,
                    max_age=COOKIE_MAX_AGE_SECONDS,
                    httponly=True,
                    samesite="lax",
                    secure=settings.cookie_secure,
                    path="/",
                )
            return response
        finally:
            request_id_context.reset(request_id_token)
