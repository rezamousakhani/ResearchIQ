"""In-memory usage protection for a public demo (single process only).

Three independent protections live in `UsageLimiter`:

- kill switch (`demo_enabled`),
- per-visitor short-term rate limit and daily quota, tracked per IP address
  *and* per anonymous visitor ID (exceeding either one is enough to be blocked),
- a global daily cap on LLM calls, used via `reserve_llm_call()`.

"Day" means a UTC calendar day. State is lost on restart and is not shared
between processes. The clock is injectable so tests never sleep.
"""

import math
import threading
import time
from collections import deque
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from datetime import time as dt_time

from app.config import Settings, get_settings

Clock = Callable[[], float]  # returns seconds since the Unix epoch


class UsageLimitError(Exception):
    """Base class for protection failures. Carries the HTTP status to answer with."""

    status_code = 429

    def __init__(self, message: str, retry_after: int | None = None) -> None:
        super().__init__(message)
        self.retry_after = retry_after  # seconds; None when unknown


class DemoDisabledError(UsageLimitError):
    """The public demo has been switched off."""

    status_code = 503


class RateLimitExceededError(UsageLimitError):
    """Too many requests in a short time."""


class DailyQuotaExceededError(UsageLimitError):
    """The visitor used up today's request quota."""


class LLMLimitReachedError(UsageLimitError):
    """The global daily LLM call limit has been reached."""

    status_code = 503


class UsageLimiter:
    """Thread-safe in-memory rate limiter, daily quota and LLM call budget."""

    def __init__(
        self, settings: Settings | None = None, clock: Clock = time.time
    ) -> None:
        self._settings = settings or get_settings()
        self._clock = clock
        self._lock = threading.Lock()
        self._hits: dict[str, deque[float]] = {}  # identity -> recent request times
        self._last_sweep = 0.0
        self._day = self._today(self._clock())
        self._daily_counts: dict[str, int] = {}  # identity -> requests today
        self._llm_calls = 0

    # --- visitor protection -------------------------------------------

    def admit(self, ip: str, visitor_id: str) -> None:
        """Admit one visitor request or raise a `UsageLimitError`.

        Order: kill switch, rate limit, daily quota. Nothing is recorded
        unless the request is admitted, so rejected requests cost nothing.
        """
        if not self._settings.demo_enabled:
            raise DemoDisabledError("The demo is currently unavailable.")
        identities = (f"ip:{ip}", f"visitor:{visitor_id}")
        with self._lock:
            now = self._clock()
            self._roll_day(now)
            self._sweep(now)
            for identity in identities:
                self._check_rate(identity, now)
            for identity in identities:
                self._check_quota(identity, now)
            for identity in identities:
                self._hits.setdefault(identity, deque()).append(now)
                self._daily_counts[identity] = self._daily_counts.get(identity, 0) + 1

    # --- global LLM budget --------------------------------------------

    @property
    def llm_calls_remaining(self) -> int:
        """LLM calls still available today (check without recording)."""
        with self._lock:
            self._roll_day(self._clock())
            return max(0, self._settings.daily_llm_limit - self._llm_calls)

    def reserve_llm_call(self) -> None:
        """Record one LLM call, or raise `LLMLimitReachedError` if none are left.

        Call this right before each LLM request. A call that later fails still
        counts, which keeps the budget conservative. Ordinary API requests are
        never counted here.
        """
        with self._lock:
            now = self._clock()
            self._roll_day(now)
            if self._llm_calls >= self._settings.daily_llm_limit:
                raise LLMLimitReachedError(
                    "The daily LLM limit has been reached. Please try again tomorrow.",
                    self._seconds_until_reset(now),
                )
            self._llm_calls += 1

    # --- internals (call with the lock held) --------------------------

    @staticmethod
    def _today(now: float) -> date:
        return datetime.fromtimestamp(now, UTC).date()

    @staticmethod
    def _seconds_until_reset(now: float) -> int:
        current = datetime.fromtimestamp(now, UTC)
        midnight = datetime.combine(
            current.date() + timedelta(days=1), dt_time.min, tzinfo=UTC
        )
        return max(1, math.ceil((midnight - current).total_seconds()))

    def _roll_day(self, now: float) -> None:
        today = self._today(now)
        if today != self._day:
            self._day = today
            self._daily_counts.clear()
            self._llm_calls = 0

    def _check_rate(self, identity: str, now: float) -> None:
        window = self._settings.rate_limit_window_seconds
        hits = self._hits.get(identity)
        if not hits:
            return
        while hits and hits[0] <= now - window:
            hits.popleft()
        if len(hits) >= self._settings.rate_limit_requests:
            retry_after = max(1, math.ceil(hits[0] + window - now))
            raise RateLimitExceededError(
                "Too many requests. Please slow down and try again shortly.",
                retry_after,
            )

    def _check_quota(self, identity: str, now: float) -> None:
        if self._daily_counts.get(identity, 0) >= self._settings.daily_visitor_quota:
            raise DailyQuotaExceededError(
                "Daily request limit reached. Please try again tomorrow.",
                self._seconds_until_reset(now),
            )

    def _sweep(self, now: float) -> None:
        """Drop idle rate-limit entries so memory stays bounded."""
        window = self._settings.rate_limit_window_seconds
        if now - self._last_sweep < window:
            return
        self._last_sweep = now
        idle = [k for k, hits in self._hits.items() if not hits or hits[-1] <= now - window]
        for key in idle:
            del self._hits[key]
