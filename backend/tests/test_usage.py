"""UsageLimiter tests. A fake clock drives time; nothing sleeps or hits the network."""

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from pydantic import ValidationError

from app.config import Settings
from app.services.usage import (
    DailyQuotaExceededError,
    DemoDisabledError,
    LLMLimitReachedError,
    RateLimitExceededError,
    UsageLimiter,
    UsageLimitError,
)

START = datetime(2026, 12, 4, 12, 0, tzinfo=UTC)


class FakeClock:
    def __init__(self, start: datetime = START) -> None:
        self.now = start.timestamp()

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds

    def set(self, moment: datetime) -> None:
        self.now = moment.timestamp()


def make_settings(**overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "rate_limit_requests": 100,
        "rate_limit_window_seconds": 60,
        "daily_visitor_quota": 100,
        "daily_llm_limit": 100,
    }
    values.update(overrides)
    return Settings(_env_file=None, **values)  # _env_file=None ignores a local .env


def make_limiter(clock: FakeClock | None = None, **overrides: Any) -> UsageLimiter:
    return UsageLimiter(make_settings(**overrides), clock=clock or FakeClock())


# --- settings ---------------------------------------------------------


def test_protection_settings_defaults() -> None:
    settings = Settings(_env_file=None)

    assert settings.demo_enabled is True
    assert settings.rate_limit_requests == 5
    assert settings.rate_limit_window_seconds == 60
    assert settings.daily_visitor_quota == 10
    assert settings.daily_llm_limit == 100
    assert settings.cookie_secure is False


def test_protection_settings_read_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DEMO_ENABLED", "false")
    monkeypatch.setenv("RATE_LIMIT_REQUESTS", "3")
    monkeypatch.setenv("RATE_LIMIT_WINDOW_SECONDS", "30")
    monkeypatch.setenv("DAILY_VISITOR_QUOTA", "7")
    monkeypatch.setenv("DAILY_LLM_LIMIT", "42")
    monkeypatch.setenv("COOKIE_SECURE", "true")

    settings = Settings(_env_file=None)

    assert settings.demo_enabled is False
    assert settings.rate_limit_requests == 3
    assert settings.rate_limit_window_seconds == 30
    assert settings.daily_visitor_quota == 7
    assert settings.daily_llm_limit == 42
    assert settings.cookie_secure is True


@pytest.mark.parametrize(
    "field", ["rate_limit_requests", "rate_limit_window_seconds", "daily_visitor_quota"]
)
def test_zero_limits_are_rejected_by_settings(field: str) -> None:
    with pytest.raises(ValidationError):
        Settings(_env_file=None, **{field: 0})


# --- rate limiting ----------------------------------------------------


def test_rate_limit_blocks_after_max_requests() -> None:
    limiter = make_limiter(rate_limit_requests=3)

    for _ in range(3):
        limiter.admit("1.1.1.1", "a" * 32)

    with pytest.raises(RateLimitExceededError) as exc_info:
        limiter.admit("1.1.1.1", "a" * 32)
    assert exc_info.value.status_code == 429
    assert 1 <= exc_info.value.retry_after <= 60


def test_rate_limit_window_slides() -> None:
    clock = FakeClock()
    limiter = make_limiter(clock, rate_limit_requests=2, rate_limit_window_seconds=60)
    limiter.admit("1.1.1.1", "a" * 32)
    clock.advance(30)
    limiter.admit("1.1.1.1", "a" * 32)

    with pytest.raises(RateLimitExceededError) as exc_info:
        limiter.admit("1.1.1.1", "a" * 32)
    assert exc_info.value.retry_after == 30  # oldest hit expires in 30 s

    clock.advance(30)  # first hit has left the window
    limiter.admit("1.1.1.1", "a" * 32)


def test_rate_limit_is_tracked_per_identity() -> None:
    limiter = make_limiter(rate_limit_requests=1)
    limiter.admit("1.1.1.1", "a" * 32)

    limiter.admit("2.2.2.2", "b" * 32)  # different IP and visitor: unaffected


def test_rate_limit_applies_to_same_ip_with_new_cookie() -> None:
    limiter = make_limiter(rate_limit_requests=1)
    limiter.admit("1.1.1.1", "a" * 32)

    with pytest.raises(RateLimitExceededError):
        limiter.admit("1.1.1.1", "b" * 32)


def test_rate_limit_applies_to_same_cookie_with_new_ip() -> None:
    limiter = make_limiter(rate_limit_requests=1)
    limiter.admit("1.1.1.1", "a" * 32)

    with pytest.raises(RateLimitExceededError):
        limiter.admit("2.2.2.2", "a" * 32)


def test_idle_rate_limit_entries_are_swept() -> None:
    clock = FakeClock()
    limiter = make_limiter(clock, rate_limit_window_seconds=60)
    limiter.admit("1.1.1.1", "a" * 32)
    clock.advance(120)

    limiter.admit("2.2.2.2", "b" * 32)  # triggers a sweep

    assert set(limiter._hits) == {"ip:2.2.2.2", "visitor:" + "b" * 32}


# --- daily quota and identity handling --------------------------------


def test_daily_quota_blocks_after_limit() -> None:
    limiter = make_limiter(daily_visitor_quota=2)
    limiter.admit("1.1.1.1", "a" * 32)
    limiter.admit("1.1.1.1", "a" * 32)

    with pytest.raises(DailyQuotaExceededError) as exc_info:
        limiter.admit("1.1.1.1", "a" * 32)
    assert exc_info.value.status_code == 429
    assert exc_info.value.retry_after == 12 * 3600  # START is 12:00 UTC


def test_quota_is_shared_by_ip_across_cookies() -> None:
    limiter = make_limiter(daily_visitor_quota=2)
    limiter.admit("1.1.1.1", "a" * 32)
    limiter.admit("1.1.1.1", "b" * 32)

    # Clearing cookies does not help: the IP is out of quota.
    with pytest.raises(DailyQuotaExceededError):
        limiter.admit("1.1.1.1", "c" * 32)


def test_quota_is_shared_by_cookie_across_ips() -> None:
    limiter = make_limiter(daily_visitor_quota=2)
    limiter.admit("1.1.1.1", "a" * 32)
    limiter.admit("2.2.2.2", "a" * 32)

    # Switching IP does not help: the cookie is out of quota.
    with pytest.raises(DailyQuotaExceededError):
        limiter.admit("3.3.3.3", "a" * 32)


def test_quota_of_one_visitor_does_not_affect_another() -> None:
    limiter = make_limiter(daily_visitor_quota=1)
    limiter.admit("1.1.1.1", "a" * 32)

    limiter.admit("2.2.2.2", "b" * 32)


def test_rejected_request_does_not_consume_quota() -> None:
    clock = FakeClock()
    limiter = make_limiter(clock, rate_limit_requests=1, daily_visitor_quota=2)
    limiter.admit("1.1.1.1", "a" * 32)
    for _ in range(5):  # all rejected by the rate limit
        with pytest.raises(RateLimitExceededError):
            limiter.admit("1.1.1.1", "a" * 32)

    clock.advance(61)
    limiter.admit("1.1.1.1", "a" * 32)  # second and last request of the day

    clock.advance(61)
    with pytest.raises(DailyQuotaExceededError):
        limiter.admit("1.1.1.1", "a" * 32)


# --- reset when the date changes --------------------------------------


def test_quota_resets_when_utc_date_changes() -> None:
    clock = FakeClock(datetime(2026, 12, 4, 23, 59, tzinfo=UTC))
    limiter = make_limiter(clock, daily_visitor_quota=1)
    limiter.admit("1.1.1.1", "a" * 32)
    with pytest.raises(DailyQuotaExceededError) as exc_info:
        limiter.admit("1.1.1.1", "a" * 32)
    assert exc_info.value.retry_after == 60  # one minute to midnight

    clock.set(datetime(2026, 12, 5, 0, 0, 1, tzinfo=UTC))

    limiter.admit("1.1.1.1", "a" * 32)


def test_quota_does_not_reset_within_the_same_day() -> None:
    clock = FakeClock(datetime(2026, 12, 4, 0, 0, 1, tzinfo=UTC))
    limiter = make_limiter(clock, daily_visitor_quota=1)
    limiter.admit("1.1.1.1", "a" * 32)

    clock.set(datetime(2026, 12, 4, 23, 59, 59, tzinfo=UTC))

    with pytest.raises(DailyQuotaExceededError):
        limiter.admit("1.1.1.1", "a" * 32)


def test_llm_counter_resets_when_utc_date_changes() -> None:
    clock = FakeClock()
    limiter = make_limiter(clock, daily_llm_limit=1)
    limiter.reserve_llm_call()
    with pytest.raises(LLMLimitReachedError):
        limiter.reserve_llm_call()

    clock.set(START + timedelta(days=1))

    assert limiter.llm_calls_remaining == 1
    limiter.reserve_llm_call()


# --- global daily LLM limit -------------------------------------------


def test_llm_limit_allows_calls_until_exhausted() -> None:
    limiter = make_limiter(daily_llm_limit=3)
    assert limiter.llm_calls_remaining == 3

    for expected_remaining in (2, 1, 0):
        limiter.reserve_llm_call()
        assert limiter.llm_calls_remaining == expected_remaining

    with pytest.raises(LLMLimitReachedError) as exc_info:
        limiter.reserve_llm_call()
    assert exc_info.value.status_code == 503
    assert exc_info.value.retry_after == 12 * 3600


def test_rejected_llm_call_is_not_recorded() -> None:
    limiter = make_limiter(daily_llm_limit=1)
    limiter.reserve_llm_call()
    for _ in range(3):
        with pytest.raises(LLMLimitReachedError):
            limiter.reserve_llm_call()

    assert limiter.llm_calls_remaining == 0


def test_llm_limit_of_zero_blocks_every_call() -> None:
    limiter = make_limiter(daily_llm_limit=0)

    with pytest.raises(LLMLimitReachedError):
        limiter.reserve_llm_call()


def test_ordinary_requests_do_not_count_as_llm_calls() -> None:
    limiter = make_limiter(daily_llm_limit=2)

    for _ in range(10):
        limiter.admit("1.1.1.1", "a" * 32)

    assert limiter.llm_calls_remaining == 2


def test_llm_calls_do_not_count_against_visitor_quota() -> None:
    limiter = make_limiter(daily_visitor_quota=1, daily_llm_limit=5)
    limiter.reserve_llm_call()
    limiter.reserve_llm_call()

    limiter.admit("1.1.1.1", "a" * 32)


# --- kill switch ------------------------------------------------------


def test_kill_switch_rejects_requests_with_503() -> None:
    limiter = make_limiter(demo_enabled=False)

    with pytest.raises(DemoDisabledError) as exc_info:
        limiter.admit("1.1.1.1", "a" * 32)
    assert exc_info.value.status_code == 503
    assert exc_info.value.retry_after is None


def test_kill_switch_records_nothing() -> None:
    limiter = make_limiter(demo_enabled=False)
    with pytest.raises(DemoDisabledError):
        limiter.admit("1.1.1.1", "a" * 32)

    assert limiter._hits == {}
    assert limiter._daily_counts == {}


def test_all_errors_share_a_base_class() -> None:
    for exc in (
        DemoDisabledError,
        RateLimitExceededError,
        DailyQuotaExceededError,
        LLMLimitReachedError,
    ):
        assert issubclass(exc, UsageLimitError)
