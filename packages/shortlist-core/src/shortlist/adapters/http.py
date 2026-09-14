"""The one HTTP client every adapter uses.

Everything a well behaved crawler owes a server is implemented here once:
a descriptive user agent carrying a contact address, per source pacing,
bounded retries with exponential backoff and jitter, Retry-After honoured, and
no retry at all on a status that means the server has made a decision.

There is deliberately no user agent override and no proxy support. If a site
does not want automated access, the answer in this system is the email adapter
or a manual application, never a disguise.
"""

from __future__ import annotations

import asyncio
import random
from dataclasses import dataclass, field, replace
from types import TracebackType
from typing import Any, Self
from urllib.parse import urlparse

import httpx

from shortlist.adapters.ratelimit import RateLimiter, RateLimitPolicy, registry
from shortlist.logging_setup import get_logger
from shortlist.schema.raw import AdapterError
from shortlist.settings import Settings, get_settings

log = get_logger(__name__)

# Statuses worth trying again. Everything else is the server telling you
# something it will keep telling you.
RETRYABLE_STATUSES: frozenset[int] = frozenset({408, 425, 429, 500, 502, 503, 504, 522, 524})

# Statuses that mean this target does not exist or is not public. Recorded and
# skipped without a retry, because a company with no Lever board will not grow
# one by being asked four times.
ABSENT_STATUSES: frozenset[int] = frozenset({401, 403, 404, 410, 451})


def effective_policy(policy: RateLimitPolicy, settings: Settings) -> RateLimitPolicy:
    """The pacing actually applied.

    Identical to the declared policy everywhere except the CI environment,
    where every request is served by a replay transport and the only thing the
    interval delays is a dictionary lookup. A test suite that sleeps two real
    seconds per fixture request takes twenty minutes and stops being run.

    This is deliberately keyed on ``env`` rather than on a boolean, so there is
    no ``disable_rate_limits`` flag anywhere that could be set in production.
    The local and production paths cannot reach this branch.
    """
    if settings.env == "ci":
        return replace(policy, min_interval_seconds=0.0)
    return policy


class HttpError(Exception):
    """A request that failed in a way the adapter should record, not raise through."""

    def __init__(
        self,
        message: str,
        *,
        kind: str,
        status_code: int | None = None,
        retryable: bool = False,
        url: str | None = None,
    ) -> None:
        super().__init__(message)
        self.kind = kind
        self.status_code = status_code
        self.retryable = retryable
        self.url = url

    def as_adapter_error(self, adapter: str, target: str | None = None) -> AdapterError:
        return AdapterError(
            adapter=adapter,
            target=target or self.url,
            kind=self.kind,
            message=str(self),
            status_code=self.status_code,
            retryable=self.retryable,
        )


@dataclass(slots=True)
class RetryPolicy:
    """Bounded retries with exponential backoff and full jitter."""

    max_attempts: int = 3
    base_delay_seconds: float = 0.75
    max_delay_seconds: float = 20.0
    retry_on: frozenset[int] = field(default=RETRYABLE_STATUSES)

    def delay_for(self, attempt: int, retry_after: float | None = None) -> float:
        """Delay before attempt ``attempt``, one indexed.

        A server that sent Retry-After has told you what it wants. Honour it,
        capped, rather than applying your own curve on top.
        """
        if retry_after is not None:
            return min(max(retry_after, 0.0), self.max_delay_seconds)
        ceiling = min(self.base_delay_seconds * (2 ** (attempt - 1)), self.max_delay_seconds)
        return random.uniform(0, ceiling)  # noqa: S311


def parse_retry_after(value: str | None) -> float | None:
    """Seconds from a Retry-After header. Handles the numeric form only.

    The HTTP-date form is accepted by the spec and sent by almost nobody, and a
    misparsed date that yields a six hour sleep would silently stall a run.
    """
    if not value:
        return None
    try:
        seconds = float(value.strip())
    except ValueError:
        return None
    return seconds if seconds >= 0 else None


class HttpClient:
    """An httpx client with pacing, retries and request accounting."""

    def __init__(
        self,
        *,
        source_name: str,
        policy: RateLimitPolicy,
        retry: RetryPolicy | None = None,
        settings: Settings | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
        default_headers: dict[str, str] | None = None,
        pace_by_host: bool = False,
    ) -> None:
        self.settings = settings or get_settings()
        self.source_name = source_name
        self.retry = retry or RetryPolicy(max_attempts=self.settings.http_max_retries)
        self.pace_by_host = pace_by_host
        self._limiter: RateLimiter = registry.get(
            source_name, effective_policy(policy, self.settings)
        )
        self.requests_made = 0

        headers = {
            "User-Agent": self.settings.user_agent,
            "Accept": "application/json, text/html;q=0.8, */*;q=0.5",
            "Accept-Language": "en-US,en;q=0.9",
            "From": self.settings.contact_email,
        }
        headers.update(default_headers or {})
        self._client = httpx.AsyncClient(
            headers=headers,
            timeout=httpx.Timeout(self.settings.http_timeout_seconds),
            follow_redirects=True,
            transport=transport,
            limits=httpx.Limits(max_connections=policy.max_concurrency * 2),
        )

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        await self._client.aclose()

    def _pace_key(self, url: str) -> str:
        if self.pace_by_host:
            return urlparse(url).netloc.lower() or self.source_name
        return self.source_name

    async def request(
        self,
        method: str,
        url: str,
        *,
        params: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
        json_body: Any = None,
        expect_json: bool = True,
    ) -> httpx.Response:
        """One request, paced and retried. Raises HttpError on final failure."""
        key = self._pace_key(url)
        last: HttpError | None = None

        for attempt in range(1, self.retry.max_attempts + 1):
            await self._limiter.acquire(key)
            try:
                self.requests_made += 1
                response = await self._client.request(
                    method, url, params=params, headers=headers, json=json_body
                )
            except httpx.TimeoutException as exc:
                last = HttpError(
                    f"timeout after {self.settings.http_timeout_seconds}s",
                    kind="timeout",
                    retryable=True,
                    url=url,
                )
                log.warning("http.timeout", source=self.source_name, url=url, attempt=attempt)
                _ = exc
            except httpx.HTTPError as exc:
                last = HttpError(
                    f"{type(exc).__name__}: {exc}", kind="connection", retryable=True, url=url
                )
                log.warning(
                    "http.connection_error",
                    source=self.source_name,
                    url=url,
                    attempt=attempt,
                    error=str(exc),
                )
            else:
                if response.status_code < 400:
                    if expect_json:
                        self._guard_content_type(response)
                    return response

                status = response.status_code
                if status in ABSENT_STATUSES:
                    raise HttpError(
                        f"{status} {response.reason_phrase}",
                        kind="absent",
                        status_code=status,
                        retryable=False,
                        url=url,
                    )
                if status not in self.retry.retry_on:
                    raise HttpError(
                        f"{status} {response.reason_phrase}",
                        kind="http_error",
                        status_code=status,
                        retryable=False,
                        url=url,
                    )
                retry_after = parse_retry_after(response.headers.get("Retry-After"))
                if status == 429 and retry_after:
                    self._limiter.penalize(key, retry_after)
                last = HttpError(
                    f"{status} {response.reason_phrase}",
                    kind="rate_limited" if status == 429 else "server_error",
                    status_code=status,
                    retryable=True,
                    url=url,
                )
                log.warning(
                    "http.retryable_status",
                    source=self.source_name,
                    url=url,
                    status=status,
                    attempt=attempt,
                )
                if attempt < self.retry.max_attempts:
                    await asyncio.sleep(self.retry.delay_for(attempt, retry_after))
                continue
            finally:
                self._limiter.release()

            if attempt < self.retry.max_attempts:
                await asyncio.sleep(self.retry.delay_for(attempt))

        raise last or HttpError("request failed", kind="unknown", retryable=True, url=url)

    async def get_json(
        self,
        url: str,
        *,
        params: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
    ) -> Any:
        response = await self.request("GET", url, params=params, headers=headers)
        return self._decode_json(response)

    async def get_text(
        self,
        url: str,
        *,
        params: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
    ) -> httpx.Response:
        return await self.request("GET", url, params=params, headers=headers, expect_json=False)

    def _guard_content_type(self, response: httpx.Response) -> None:
        """Catch the sign-in page that arrives with a 200.

        An API that has started requiring auth often answers with an HTML login
        page and a success status. Treating that as an empty result would make
        the source look healthy while returning nothing, which is the worst
        failure mode a pipeline can have.
        """
        content_type = response.headers.get("content-type", "").lower()
        if "json" in content_type:
            return
        body = response.text.lstrip()[:200].lower()
        if body.startswith(("{", "[")):
            return
        raise HttpError(
            f"expected JSON, got {content_type or 'no content type'} "
            f"starting {body[:60]!r}. The endpoint has most likely started "
            "requiring authentication or moved.",
            kind="unexpected_content_type",
            status_code=response.status_code,
            retryable=False,
            url=str(response.request.url),
        )

    @staticmethod
    def _decode_json(response: httpx.Response) -> Any:
        try:
            return response.json()
        except ValueError as exc:
            raise HttpError(
                f"malformed JSON: {exc}",
                kind="malformed_json",
                status_code=response.status_code,
                retryable=False,
                url=str(response.request.url),
            ) from exc
