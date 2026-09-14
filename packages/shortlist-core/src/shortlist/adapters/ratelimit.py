"""Per-host request pacing.

One limiter instance per process, keyed by whatever the caller chooses to pace
on. Adapters pace on their own name, so Greenhouse pulling forty boards is
paced as one source. The generic career page adapter paces on the host, because
forty career pages on forty domains are forty different people's servers.

The limiter is a minimum interval rather than a token bucket. A token bucket
allows a burst, and a burst against a small company's careers page is exactly
the behaviour that gets a crawler blocked.
"""

from __future__ import annotations

import asyncio
import time
from collections import defaultdict
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class RateLimitPolicy:
    """How fast one source may be called.

    ``min_interval_seconds`` is the floor between two requests on the same key.
    ``max_concurrency`` bounds parallel requests across all keys for this
    policy, which matters for adapters that fan out over many company tokens.
    """

    min_interval_seconds: float
    max_concurrency: int = 4

    def __post_init__(self) -> None:
        if self.min_interval_seconds < 0:
            msg = "min_interval_seconds cannot be negative"
            raise ValueError(msg)
        if self.max_concurrency < 1:
            msg = "max_concurrency must be at least 1"
            raise ValueError(msg)


class RateLimiter:
    """Enforces a minimum interval per key and a concurrency ceiling."""

    def __init__(self, policy: RateLimitPolicy) -> None:
        self.policy = policy
        self._next_allowed: dict[str, float] = defaultdict(float)
        self._locks: dict[str, asyncio.Lock] = {}
        self._semaphore = asyncio.Semaphore(policy.max_concurrency)

    def _lock_for(self, key: str) -> asyncio.Lock:
        lock = self._locks.get(key)
        if lock is None:
            lock = asyncio.Lock()
            self._locks[key] = lock
        return lock

    async def acquire(self, key: str) -> None:
        """Block until a request against ``key`` is allowed."""
        await self._semaphore.acquire()
        try:
            async with self._lock_for(key):
                now = time.monotonic()
                wait = self._next_allowed[key] - now
                if wait > 0:
                    await asyncio.sleep(wait)
                    now = time.monotonic()
                self._next_allowed[key] = now + self.policy.min_interval_seconds
        except BaseException:
            self._semaphore.release()
            raise

    def release(self) -> None:
        self._semaphore.release()

    def penalize(self, key: str, seconds: float) -> None:
        """Push the next allowed time out, after a 429 or a Retry-After header.

        Backing off is not enough on its own: without moving the key's own
        floor, the next request in the same run starts the same fight again.
        """
        self._next_allowed[key] = max(self._next_allowed[key], time.monotonic() + seconds)


class LimiterRegistry:
    """Process wide limiters, so two adapters on one host still pace together."""

    def __init__(self) -> None:
        self._limiters: dict[str, RateLimiter] = {}

    def get(self, name: str, policy: RateLimitPolicy) -> RateLimiter:
        limiter = self._limiters.get(name)
        if limiter is None:
            limiter = RateLimiter(policy)
            self._limiters[name] = limiter
        return limiter

    def clear(self) -> None:
        self._limiters.clear()


registry = LimiterRegistry()
