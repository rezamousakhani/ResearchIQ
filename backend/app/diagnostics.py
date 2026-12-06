"""Safe request-scoped diagnostic context."""

from contextvars import ContextVar

request_id_context: ContextVar[str] = ContextVar("request_id", default="-")


def get_http_status_code(exc: Exception) -> int | None:
    """Return an exception's HTTP status code without exposing its contents."""
    status_code = getattr(exc, "status_code", None)
    if isinstance(status_code, int) and not isinstance(status_code, bool):
        return status_code

    response = getattr(exc, "response", None)
    status_code = getattr(response, "status_code", None)
    if isinstance(status_code, int) and not isinstance(status_code, bool):
        return status_code
    return None
