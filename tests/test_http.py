"""The HTTP client: pacing, retries, and refusing to misread a failure as data."""

from __future__ import annotations

import time

import httpx
import pytest

from shortlist.adapters.http import (
    HttpClient,
    HttpError,
    RetryPolicy,
    parse_retry_after,
)
from shortlist.adapters.ratelimit import RateLimiter, RateLimitPolicy
from shortlist.settings import Settings


def _client(handler, settings: Settings, **kwargs) -> HttpClient:  # type: ignore[no-untyped-def]
    return HttpClient(
        source_name=f"test-{time.monotonic_ns()}",
        policy=RateLimitPolicy(min_interval_seconds=0.0, max_concurrency=4),
        settings=settings,
        transport=httpx.MockTransport(handler),
        **kwargs,
    )


async def test_user_agent_carries_a_contact_address(settings: Settings) -> None:
    """A site operator who wants this blocked needs somewhere to write."""
    seen: dict[str, str] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen.update(dict(request.headers))
        return httpx.Response(200, json={"ok": True})

    async with _client(handler, settings) as client:
        await client.get_json("https://example.com/api")

    assert settings.contact_email in seen["user-agent"]
    assert "shortlist" in seen["user-agent"]
    assert seen["from"] == settings.contact_email
    assert "Mozilla" not in seen["user-agent"], "this system never spoofs a browser"


async def test_retries_a_server_error_then_succeeds(settings: Settings) -> None:
    attempts = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        attempts["n"] += 1
        if attempts["n"] < 3:
            return httpx.Response(503)
        return httpx.Response(200, json={"ok": True})

    async with _client(handler, settings, **{}) as client:
        client.retry = RetryPolicy(max_attempts=4, base_delay_seconds=0.001)
        assert await client.get_json("https://example.com/api") == {"ok": True}
    assert attempts["n"] == 3


async def test_a_definite_absence_is_never_retried(settings: Settings) -> None:
    """A company with no Lever board will not grow one by being asked four times."""
    attempts = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        attempts["n"] += 1
        return httpx.Response(404)

    async with _client(handler, settings) as client:
        client.retry = RetryPolicy(max_attempts=4, base_delay_seconds=0.001)
        with pytest.raises(HttpError) as caught:
            await client.get_json("https://example.com/api")

    assert attempts["n"] == 1
    assert caught.value.kind == "absent"
    assert caught.value.retryable is False


async def test_a_sign_in_page_under_a_200_is_rejected_not_read_as_data(
    settings: Settings,
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={"content-type": "text/html; charset=utf-8"},
            content=b"<!doctype html><html><body>Sign in</body></html>",
        )

    async with _client(handler, settings) as client:
        with pytest.raises(HttpError) as caught:
            await client.get_json("https://example.com/api")
    assert caught.value.kind == "unexpected_content_type"
    assert "authentication" in str(caught.value)


async def test_malformed_json_is_reported_not_swallowed(settings: Settings) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, headers={"content-type": "application/json"}, content=b"{oops")

    async with _client(handler, settings) as client:
        with pytest.raises(HttpError) as caught:
            await client.get_json("https://example.com/api")
    assert caught.value.kind == "malformed_json"


def test_retry_after_parsing() -> None:
    assert parse_retry_after("30") == 30.0
    assert parse_retry_after("0") == 0.0
    assert parse_retry_after(None) is None
    # The HTTP-date form is accepted by the spec and sent by almost nobody. A
    # misparse that yields a six hour sleep would stall a run silently.
    assert parse_retry_after("Wed, 21 Oct 2026 07:28:00 GMT") is None


def test_retry_delay_honours_retry_after_over_its_own_curve() -> None:
    policy = RetryPolicy(max_attempts=3, base_delay_seconds=1.0, max_delay_seconds=20.0)
    assert policy.delay_for(1, retry_after=7.0) == 7.0
    assert policy.delay_for(1, retry_after=1000.0) == 20.0
    assert 0 <= policy.delay_for(3) <= 4.0


async def test_rate_limiter_enforces_a_minimum_interval() -> None:
    limiter = RateLimiter(RateLimitPolicy(min_interval_seconds=0.05, max_concurrency=4))
    started = time.monotonic()
    for _ in range(4):
        await limiter.acquire("host")
        limiter.release()
    elapsed = time.monotonic() - started
    assert elapsed >= 0.15, "four requests at 50ms apart cannot finish in under 150ms"


async def test_rate_limiter_paces_per_key_not_globally() -> None:
    limiter = RateLimiter(RateLimitPolicy(min_interval_seconds=0.05, max_concurrency=4))
    started = time.monotonic()
    for key in ("a", "b", "c", "d"):
        await limiter.acquire(key)
        limiter.release()
    assert time.monotonic() - started < 0.05


async def test_penalize_pushes_out_the_next_allowed_time() -> None:
    """Backing off without moving the key's floor restarts the same fight."""
    limiter = RateLimiter(RateLimitPolicy(min_interval_seconds=0.0, max_concurrency=2))
    await limiter.acquire("host")
    limiter.release()
    limiter.penalize("host", 0.12)
    started = time.monotonic()
    await limiter.acquire("host")
    limiter.release()
    assert time.monotonic() - started >= 0.1


def test_pacing_is_only_relaxed_in_ci(settings: Settings) -> None:
    """There is no flag that turns pacing off. Only the CI environment is exempt.

    In CI every request is served by a replay transport and the interval delays
    a dictionary lookup. Everywhere else it delays a request to someone's
    server, which is the entire point of it.
    """
    from shortlist.adapters.http import effective_policy

    declared = RateLimitPolicy(min_interval_seconds=2.0, max_concurrency=1)

    assert (
        effective_policy(declared, settings.model_copy(update={"env": "ci"})).min_interval_seconds
        == 0.0
    )
    for env in ("local", "production"):
        applied = effective_policy(declared, settings.model_copy(update={"env": env}))
        assert applied.min_interval_seconds == 2.0, f"pacing was relaxed in {env}"

    fields = set(Settings.model_fields)
    for forbidden in ("disable_rate_limits", "rate_limit_scale", "no_pacing", "fast_mode"):
        assert forbidden not in fields
