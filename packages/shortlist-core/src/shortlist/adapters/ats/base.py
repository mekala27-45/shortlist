"""Shared shape for the six direct ATS APIs.

These are the highest value sources in the system. They are free, public,
documented, and they return a posting the same hour it goes live, which is the
single biggest advantage this has over refreshing a job board by hand.

Each one needs a board token per employer. Tokens come from the resolver cache
or from the seed list, and an adapter is handed its targets rather than
discovering them, so that a resolver bug cannot make six adapters misbehave at
once.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

import httpx

from shortlist.adapters.base import MultiTargetAdapter
from shortlist.adapters.ratelimit import RateLimitPolicy
from shortlist.schema.enums import AtsVendor, SourceTier
from shortlist.settings import Settings


@dataclass(frozen=True, slots=True)
class AtsTarget:
    """One employer's board on one ATS."""

    company: str
    token: str
    domain: str | None = None

    def __str__(self) -> str:
        return f"{self.company}:{self.token}"


class AtsAdapter(MultiTargetAdapter):
    """Base for the direct ATS adapters."""

    vendor: AtsVendor = AtsVendor.UNKNOWN
    source_tier = SourceTier.ATS
    # These are public read APIs on large infrastructure. Two per second is
    # polite and keeps a forty board pull inside a reasonable run time.
    rate_limit = RateLimitPolicy(min_interval_seconds=0.5, max_concurrency=4)

    def __init__(
        self,
        targets: Sequence[AtsTarget],
        *,
        settings: Settings | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        super().__init__(settings=settings, transport=transport)
        self._targets = list(targets)
        self._by_token = {t.token: t for t in self._targets}

    def targets(self) -> Sequence[str]:
        return [t.token for t in self._targets]

    def target_for(self, token: str) -> AtsTarget:
        return self._by_token[token]

    def disabled_reason(self) -> str | None:
        if not self._targets:
            return (
                f"no {self.vendor.value} board tokens configured. Seed them with "
                "'shortlist resolve-ats' or add them to config/companies.yaml."
            )
        return None
