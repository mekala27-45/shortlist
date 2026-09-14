"""The adapter contract.

Every source implements ``fetch() -> AdapterResult``, owns its rate limit and
its retry policy, and is tested against a recorded fixture. When a source
changes shape, exactly one adapter breaks and one test names it.

An adapter never raises through ``fetch``. A source that is down, rate limiting,
or has quietly started requiring a key is a recorded error on the result, not a
failed run. Forty sources means forty chances to take down a cron job, and the
run has to survive all of them.
"""

from __future__ import annotations

import abc
import time
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any

import httpx

from shortlist.adapters.http import HttpClient, HttpError, RetryPolicy
from shortlist.adapters.ratelimit import RateLimitPolicy
from shortlist.logging_setup import get_logger
from shortlist.schema.enums import SourceTier
from shortlist.schema.raw import AdapterError, AdapterResult, RawPosting
from shortlist.settings import Settings, get_settings

log = get_logger(__name__)


class Adapter(abc.ABC):
    """One source of postings."""

    #: Stable identifier. Appears on every sighting and in every log line, and
    #: is the key the closer uses to decide whether silence means closed.
    name: str = ""

    #: Where this source sits when two sightings disagree about an apply URL.
    source_tier: SourceTier = SourceTier.AGGREGATOR

    #: Whether this source returns the complete current listing on every run.
    #:
    #: True for an ATS board or an aggregator feed: what it does not return this
    #: run is gone, and that is evidence a posting closed. False for an event
    #: stream such as parsed alert emails or a monthly forum thread, where a
    #: posting is observed once and never mentioned again. Treating silence from
    #: an event stream as a closure would close every posting it ever produced,
    #: two runs after it produced them.
    enumerates_full_listing: bool = True

    #: Defaults; an adapter overrides what its source actually allows.
    rate_limit = RateLimitPolicy(min_interval_seconds=0.5, max_concurrency=4)
    retry_policy = RetryPolicy()

    def __init__(
        self,
        *,
        settings: Settings | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        if not self.name:
            msg = f"{type(self).__name__} must set a class level name"
            raise ValueError(msg)
        self.settings = settings or get_settings()
        self._transport = transport
        self._errors: list[AdapterError] = []
        self._enumerated_fully = True
        self._targets_attempted = 0
        self._targets_failed = 0

    # --- Subclass surface -------------------------------------------------

    def disabled_reason(self) -> str | None:
        """Why this adapter cannot run, or None.

        A missing API key returns a reason here rather than raising. The run
        records the adapter as disabled, the dashboard shows it, and nothing
        pretends the source returned zero postings.
        """
        return None

    @abc.abstractmethod
    async def collect(self, client: HttpClient) -> list[RawPosting]:
        """Do the work. Free to raise; ``fetch`` converts to a recorded error."""

    # --- Framework --------------------------------------------------------

    def client(self, **kwargs: Any) -> HttpClient:
        return HttpClient(
            source_name=self.name,
            policy=self.rate_limit,
            retry=self.retry_policy,
            settings=self.settings,
            transport=self._transport,
            **kwargs,
        )

    def record_error(
        self,
        kind: str,
        message: str,
        *,
        target: str | None = None,
        status_code: int | None = None,
        retryable: bool = False,
    ) -> None:
        self._errors.append(
            AdapterError(
                adapter=self.name,
                target=target,
                kind=kind,
                message=message,
                status_code=status_code,
                retryable=retryable,
            )
        )

    def mark_partial_enumeration(self, reason: str, target: str | None = None) -> None:
        """Declare that this run did not observe the adapter's full listing."""
        self._enumerated_fully = False
        self.record_error("partial_enumeration", reason, target=target)

    def record_http_error(self, exc: HttpError, target: str | None = None) -> None:
        self._errors.append(exc.as_adapter_error(self.name, target))

    async def fetch(self) -> AdapterResult:
        """Run the adapter. Never raises."""
        started = time.perf_counter()
        self._errors = []
        self._enumerated_fully = True
        self._targets_attempted = 0
        self._targets_failed = 0

        reason = self.disabled_reason()
        if reason:
            log.info("adapter.disabled", adapter=self.name, reason=reason)
            return AdapterResult(
                adapter=self.name,
                disabled_reason=reason,
                duration_seconds=time.perf_counter() - started,
            )

        client = self.client()
        postings: list[RawPosting] = []
        try:
            postings = await self.collect(client)
        except HttpError as exc:
            log.error("adapter.http_failed", adapter=self.name, error=str(exc), kind=exc.kind)
            self._errors.append(exc.as_adapter_error(self.name))
            self.record_error("adapter_failed", f"{exc.kind}: {exc}", retryable=exc.retryable)
        except Exception as exc:
            log.exception("adapter.failed", adapter=self.name)
            self.record_error("adapter_failed", f"{type(exc).__name__}: {exc}")
        finally:
            requests = client.requests_made
            await client.aclose()

        result = AdapterResult(
            adapter=self.name,
            postings=postings,
            errors=list(self._errors),
            requests_made=requests,
            duration_seconds=time.perf_counter() - started,
            enumerated_fully=self._enumerated_fully,
            targets_attempted=self._targets_attempted,
            targets_failed=self._targets_failed,
        )
        log.info(
            "adapter.finished",
            adapter=self.name,
            postings=len(result.postings),
            errors=len(result.errors),
            requests=result.requests_made,
            seconds=round(result.duration_seconds, 2),
        )
        return result

    # --- Helpers shared by most adapters ----------------------------------

    def now(self) -> datetime:
        return datetime.now(UTC)

    def build(self, **kwargs: Any) -> RawPosting:
        """Construct a RawPosting with this adapter's provenance already filled."""
        kwargs.setdefault("adapter", self.name)
        kwargs.setdefault("source_tier", self.source_tier)
        kwargs.setdefault("fetched_at", self.now())
        return RawPosting(**kwargs)

    def safe_build(self, target: str | None = None, **kwargs: Any) -> RawPosting | None:
        """Build a posting, recording and skipping one that fails validation.

        A single malformed record in a payload of four hundred should cost that
        record, not the other three hundred and ninety nine.
        """
        try:
            return self.build(**kwargs)
        except Exception as exc:  # noqa: BLE001
            self.record_error(
                "malformed_posting",
                f"{type(exc).__name__}: {exc}",
                target=target,
            )
            return None


class MultiTargetAdapter(Adapter):
    """An adapter that queries many boards under one source.

    Greenhouse with forty company tokens is one adapter and forty targets. A
    target that 404s is a recorded absence, not an adapter failure, because a
    company can perfectly well not have a board on that ATS.
    """

    @abc.abstractmethod
    def targets(self) -> Sequence[str]:
        """The boards, companies or queries to pull."""

    @abc.abstractmethod
    async def collect_target(self, client: HttpClient, target: str) -> list[RawPosting]:
        """Pull one target."""

    #: Error kinds that mean a target was not observed, as opposed to observed
    #: and gone. A 404 on a board that used to exist is real information: the
    #: board was taken down and its postings with it. A timeout is not
    #: information about anything, and must never close a requisition.
    TRANSPORT_FAILURES = frozenset(
        {"timeout", "connection", "server_error", "rate_limited", "unexpected_content_type"}
    )

    async def collect(self, client: HttpClient) -> list[RawPosting]:
        out: list[RawPosting] = []
        targets = list(self.targets())
        if not targets:
            log.info("adapter.no_targets", adapter=self.name)
            return out

        for target in targets:
            self._targets_attempted += 1
            try:
                out.extend(await self.collect_target(client, target))
            except HttpError as exc:
                # An absence is an observation: the board is not there. Only a
                # target this adapter could not see counts as a failure, which
                # is what distinguishes "no board" from "the network is down".
                if exc.kind != "absent":
                    self._targets_failed += 1
                if exc.kind == "absent":
                    log.debug("adapter.target_absent", adapter=self.name, target=target)
                else:
                    log.warning(
                        "adapter.target_failed",
                        adapter=self.name,
                        target=target,
                        error=str(exc),
                    )
                if exc.kind in self.TRANSPORT_FAILURES:
                    self.mark_partial_enumeration(
                        f"{target} failed with {exc.kind}, so its postings were not "
                        "observed this run and cannot be closed by it",
                        target=target,
                    )
                self.record_http_error(exc, target)
            except Exception as exc:  # noqa: BLE001
                self._targets_failed += 1
                log.warning(
                    "adapter.target_error", adapter=self.name, target=target, error=str(exc)
                )
                self.mark_partial_enumeration(
                    f"{target} raised {type(exc).__name__}, so its postings were not "
                    "observed this run",
                    target=target,
                )
                self.record_error("target_failed", f"{type(exc).__name__}: {exc}", target=target)
        return out
