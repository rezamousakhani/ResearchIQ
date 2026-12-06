"""HTTP-level protection tests using the real app factory with isolated limiters.

Test-only routes (`/protected`, `/llm`) are added to each test app; the real app
has no research endpoint yet. A fake clock drives time; nothing touches the network.
"""

import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextvars import Context
from datetime import UTC, datetime, timedelta
from threading import Barrier
from typing import Any

import httpx
from fastapi import Depends
from fastapi.testclient import TestClient

from app.api.protection import VISITOR_COOKIE, get_usage_limiter
from app.config import Settings
from app.diagnostics import request_id_context
from app.main import create_app
from app.services.usage import UsageLimiter

START = datetime(2026, 12, 4, 12, 0, tzinfo=UTC)


class FakeClock:
    def __init__(self) -> None:
        self.now = START.timestamp()

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


def make_app(clock: FakeClock, **overrides: Any):  # type: ignore[no-untyped-def]
    values: dict[str, Any] = {
        "rate_limit_requests": 100,
        "daily_visitor_quota": 100,
        "daily_llm_limit": 100,
    }
    values.update(overrides)
    settings = Settings(_env_file=None, **values)  # _env_file=None ignores a local .env
    limiter = UsageLimiter(settings, clock=clock)
    app = create_app(settings, limiter)

    @app.get("/protected")
    def protected() -> dict[str, bool]:
        return {"ok": True}

    @app.get("/llm")
    def llm(usage: UsageLimiter = Depends(get_usage_limiter)) -> dict[str, bool]:
        usage.reserve_llm_call()
        return {"ok": True}

    @app.get("/request-id")
    def request_id() -> dict[str, str]:
        return {"request_id": request_id_context.get()}

    return app, limiter


def make_client(
    clock: FakeClock | None = None, ip: str = "10.0.0.1", **overrides: Any
) -> TestClient:
    app, _ = make_app(clock or FakeClock(), **overrides)
    return TestClient(app, client=(ip, 50000))


# --- exempt endpoints -------------------------------------------------


def test_root_and_health_are_exempt_from_rate_limit_and_quota() -> None:
    client = make_client(rate_limit_requests=1, daily_visitor_quota=1)

    for _ in range(10):
        assert client.get("/").status_code == 200
        assert client.get("/health").status_code == 200


def test_root_and_health_do_not_set_the_visitor_cookie() -> None:
    client = make_client()

    for path in ("/", "/health"):
        assert "set-cookie" not in client.get(path).headers


def test_root_and_health_work_when_demo_is_disabled() -> None:
    client = make_client(demo_enabled=False)

    assert client.get("/").status_code == 200
    assert client.get("/health").status_code == 200


def test_exempt_requests_do_not_consume_the_quota() -> None:
    client = make_client(daily_visitor_quota=1)
    for _ in range(5):
        client.get("/health")

    assert client.get("/protected").status_code == 200


def test_protected_request_has_a_correlated_generated_request_id() -> None:
    response = make_client().get(
        "/request-id", headers={"X-Request-ID": "untrusted-client-value"}
    )

    request_id = response.headers["x-request-id"]
    assert len(request_id) == 32
    assert request_id != "untrusted-client-value"
    assert response.json() == {"request_id": request_id}


def test_concurrent_requests_keep_request_ids_isolated() -> None:
    app, _ = make_app(FakeClock())
    rendezvous = Barrier(2)

    @app.get("/concurrent-request-id")
    def concurrent_request_id() -> dict[str, str]:
        rendezvous.wait(timeout=5)
        return {"request_id": request_id_context.get()}

    def request_id() -> tuple[str, str]:
        with TestClient(app) as client:
            response = client.get("/concurrent-request-id")
            return response.headers["x-request-id"], response.json()["request_id"]

    with ThreadPoolExecutor(max_workers=2) as executor:
        first = executor.submit(request_id)
        second = executor.submit(request_id)
        first_header, first_context = first.result(timeout=10)
        second_header, second_context = second.result(timeout=10)

    assert first_header != second_header
    assert first_context == first_header
    assert second_context == second_header


def test_request_id_context_resets_after_request_exception() -> None:
    app, _ = make_app(FakeClock())

    @app.get("/explode")
    async def explode() -> None:
        raise RuntimeError("expected test exception")

    async def exercise_requests() -> None:
        transport = httpx.ASGITransport(app=app, raise_app_exceptions=True)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test"
        ) as client:
            try:
                await client.get("/explode")
            except RuntimeError as exc:
                assert str(exc) == "expected test exception"
            else:
                raise AssertionError("The test endpoint should raise.")

            assert request_id_context.get() == "-"
            response = await client.get("/request-id")
            assert response.json()["request_id"] == response.headers["x-request-id"]
            assert request_id_context.get() == "-"

    asyncio.run(exercise_requests())
    assert Context().run(request_id_context.get) == "-"


# --- rate limiting ----------------------------------------------------


def test_rate_limit_returns_429_with_retry_after() -> None:
    client = make_client(rate_limit_requests=2)
    assert client.get("/protected").status_code == 200
    assert client.get("/protected").status_code == 200

    response = client.get("/protected")

    assert response.status_code == 429
    assert "detail" in response.json()
    assert int(response.headers["retry-after"]) >= 1


def test_rate_limit_recovers_after_window() -> None:
    clock = FakeClock()
    client = make_client(clock, rate_limit_requests=1, rate_limit_window_seconds=60)
    assert client.get("/protected").status_code == 200
    assert client.get("/protected").status_code == 429

    clock.advance(61)

    assert client.get("/protected").status_code == 200


# --- daily quota ------------------------------------------------------


def test_daily_quota_returns_429() -> None:
    client = make_client(daily_visitor_quota=2)
    assert client.get("/protected").status_code == 200
    assert client.get("/protected").status_code == 200

    response = client.get("/protected")

    assert response.status_code == 429
    assert int(response.headers["retry-after"]) == 12 * 3600


def test_quota_resets_when_date_changes() -> None:
    clock = FakeClock()
    client = make_client(clock, daily_visitor_quota=1)
    assert client.get("/protected").status_code == 200
    assert client.get("/protected").status_code == 429

    clock.advance(timedelta(days=1).total_seconds())

    assert client.get("/protected").status_code == 200


# --- identity: IP and cookie ------------------------------------------


def test_cookie_identity_follows_visitor_across_ips() -> None:
    clock = FakeClock()
    app, _ = make_app(clock, daily_visitor_quota=1)
    first = TestClient(app, client=("10.0.0.1", 50000))
    assert first.get("/protected").status_code == 200
    cookie = first.cookies.get(VISITOR_COOKIE)
    assert cookie

    second = TestClient(app, client=("10.0.0.2", 50000), cookies={VISITOR_COOKIE: cookie})

    assert second.get("/protected").status_code == 429


def test_ip_identity_blocks_visitor_who_drops_the_cookie() -> None:
    clock = FakeClock()
    app, _ = make_app(clock, daily_visitor_quota=1)
    first = TestClient(app, client=("10.0.0.1", 50000))
    assert first.get("/protected").status_code == 200

    fresh_browser = TestClient(app, client=("10.0.0.1", 50000))

    assert fresh_browser.get("/protected").status_code == 429


def test_different_ip_and_cookie_are_independent() -> None:
    clock = FakeClock()
    app, _ = make_app(clock, daily_visitor_quota=1)
    first = TestClient(app, client=("10.0.0.1", 50000))
    assert first.get("/protected").status_code == 200

    other = TestClient(app, client=("10.0.0.2", 50000))

    assert other.get("/protected").status_code == 200


def test_x_forwarded_for_is_ignored() -> None:
    clock = FakeClock()
    app, _ = make_app(clock, daily_visitor_quota=1)
    first = TestClient(app, client=("10.0.0.1", 50000))
    assert first.get("/protected", headers={"X-Forwarded-For": "1.1.1.1"}).status_code == 200

    spoofer = TestClient(app, client=("10.0.0.1", 50000))
    response = spoofer.get("/protected", headers={"X-Forwarded-For": "9.9.9.9"})

    assert response.status_code == 429


def test_malformed_cookie_is_replaced_with_a_new_id() -> None:
    client = make_client()
    client.cookies.set(VISITOR_COOKIE, "not-a-valid-id")

    response = client.get("/protected")

    assert response.status_code == 200
    new_id = response.cookies.get(VISITOR_COOKIE)
    assert new_id and new_id != "not-a-valid-id"
    assert len(new_id) == 32


# --- cookie creation and attributes -----------------------------------


def test_cookie_is_created_on_first_protected_request() -> None:
    client = make_client()

    response = client.get("/protected")

    assert response.status_code == 200
    assert response.cookies.get(VISITOR_COOKIE)


def test_cookie_has_security_attributes() -> None:
    client = make_client()

    header = client.get("/protected").headers["set-cookie"].lower()

    assert header.startswith(f"{VISITOR_COOKIE}=")
    assert "httponly" in header
    assert "samesite=lax" in header
    assert "path=/" in header
    assert "max-age=" in header
    assert "secure" not in header  # default: plain-HTTP local development


def test_cookie_secure_flag_is_configurable() -> None:
    client = make_client(cookie_secure=True)

    header = client.get("/protected").headers["set-cookie"].lower()

    assert "secure" in header


def test_existing_cookie_is_reused_not_reissued() -> None:
    client = make_client()
    first = client.get("/protected")
    visitor_id = first.cookies.get(VISITOR_COOKIE)

    second = client.get("/protected")

    assert second.status_code == 200
    assert "set-cookie" not in second.headers
    assert client.cookies.get(VISITOR_COOKIE) == visitor_id


def test_rate_limited_response_still_sets_the_cookie() -> None:
    client = make_client(rate_limit_requests=1)
    client.get("/protected")
    other_browser = TestClient(client.app, client=("10.0.0.1", 50000))

    response = other_browser.get("/protected")  # same IP: blocked, but gets an ID

    assert response.status_code == 429
    assert response.cookies.get(VISITOR_COOKIE)


# --- kill switch ------------------------------------------------------


def test_kill_switch_returns_503() -> None:
    client = make_client(demo_enabled=False)

    response = client.get("/protected")

    assert response.status_code == 503
    assert "unavailable" in response.json()["detail"].lower()


def test_kill_switch_does_not_consume_quota() -> None:
    clock = FakeClock()
    app, limiter = make_app(clock, demo_enabled=False, daily_visitor_quota=1)
    client = TestClient(app, client=("10.0.0.1", 50000))
    for _ in range(3):
        assert client.get("/protected").status_code == 503

    assert limiter._daily_counts == {}


# --- global LLM limit through an endpoint -----------------------------


def test_llm_limit_returns_503_when_reached() -> None:
    client = make_client(daily_llm_limit=2)
    assert client.get("/llm").status_code == 200
    assert client.get("/llm").status_code == 200

    response = client.get("/llm")

    assert response.status_code == 503
    assert int(response.headers["retry-after"]) == 12 * 3600


def test_ordinary_requests_still_work_after_llm_limit_is_reached() -> None:
    client = make_client(daily_llm_limit=1)
    assert client.get("/llm").status_code == 200
    assert client.get("/llm").status_code == 503

    assert client.get("/protected").status_code == 200


def test_ordinary_requests_do_not_consume_llm_calls() -> None:
    app, limiter = make_app(FakeClock(), daily_llm_limit=1)
    client = TestClient(app, client=("10.0.0.1", 50000))
    for _ in range(5):
        assert client.get("/protected").status_code == 200

    assert limiter.llm_calls_remaining == 1
    assert client.get("/llm").status_code == 200


def test_llm_limit_resets_when_date_changes() -> None:
    clock = FakeClock()
    client = make_client(clock, daily_llm_limit=1)
    assert client.get("/llm").status_code == 200
    assert client.get("/llm").status_code == 503

    clock.advance(timedelta(days=1).total_seconds())

    assert client.get("/llm").status_code == 200
