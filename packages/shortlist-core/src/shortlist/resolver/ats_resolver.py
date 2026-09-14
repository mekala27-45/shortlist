"""Company name to ATS board token.

Given "Anthropic", produce ("greenhouse", "anthropic"). The method is blunt and
works: slugify the name several ways, probe each ATS board endpoint in turn,
and cache the answer.

Three outcomes, and keeping them distinct is the whole design.

``resolved``      the board exists. Cached for a long TTL; boards do not move
                  often, and re-probing six endpoints for a company that has
                  been on Greenhouse for four years is pure waste.

``miss``          every endpoint answered with a definite absence. Cached for a
                  shorter TTL, because a company can adopt an ATS next month.

``inconclusive``  something went wrong: a timeout, a 500, a rate limit. Never
                  cached. Caching a network blip as a miss would silently drop
                  a target company for a month, and nobody would notice.
"""

from __future__ import annotations

import asyncio
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col

from shortlist.adapters.http import HttpClient, HttpError
from shortlist.adapters.ratelimit import RateLimitPolicy
from shortlist.db.models import UQ_COMPANY_ATS, CompanyAtsRow, utcnow
from shortlist.logging_setup import get_logger
from shortlist.normalize.company import candidate_slugs, normalize_company, normalize_domain
from shortlist.schema.enums import AtsVendor
from shortlist.settings import Settings, get_settings

log = get_logger(__name__)

RESOLVER_RATE_LIMIT = RateLimitPolicy(min_interval_seconds=0.4, max_concurrency=3)


@dataclass(frozen=True, slots=True)
class Probe:
    """One ATS board endpoint and how to tell a real board from a stray 200."""

    vendor: AtsVendor
    url_template: str
    board_url_template: str

    def url(self, slug: str) -> str:
        return self.url_template.format(slug=slug)

    def board_url(self, slug: str) -> str:
        return self.board_url_template.format(slug=slug)

    def looks_like_a_board(self, payload: Any) -> bool:  # noqa: PLR0911
        """Whether the payload is this vendor's board shape.

        An empty board is still a board. A company with no open roles today has
        an ATS, and the resolver's job is to record which one.
        """
        if self.vendor is AtsVendor.GREENHOUSE:
            return isinstance(payload, dict) and isinstance(payload.get("jobs"), list)
        if self.vendor is AtsVendor.LEVER:
            return isinstance(payload, list)
        if self.vendor is AtsVendor.ASHBY:
            return isinstance(payload, dict) and isinstance(payload.get("jobs"), list)
        if self.vendor is AtsVendor.WORKABLE:
            return isinstance(payload, dict) and (
                isinstance(payload.get("jobs"), list) or "name" in payload
            )
        if self.vendor is AtsVendor.SMARTRECRUITERS:
            return isinstance(payload, dict) and isinstance(payload.get("content"), list)
        if self.vendor is AtsVendor.RECRUITEE:
            return isinstance(payload, dict) and isinstance(payload.get("offers"), list)
        return False


PROBES: tuple[Probe, ...] = (
    Probe(
        AtsVendor.GREENHOUSE,
        "https://boards-api.greenhouse.io/v1/boards/{slug}/jobs",
        "https://boards.greenhouse.io/{slug}",
    ),
    Probe(
        AtsVendor.LEVER,
        "https://api.lever.co/v0/postings/{slug}?mode=json",
        "https://jobs.lever.co/{slug}",
    ),
    Probe(
        AtsVendor.ASHBY,
        "https://api.ashbyhq.com/posting-api/job-board/{slug}",
        "https://jobs.ashbyhq.com/{slug}",
    ),
    Probe(
        AtsVendor.WORKABLE,
        "https://apply.workable.com/api/v1/widget/accounts/{slug}",
        "https://apply.workable.com/{slug}",
    ),
    Probe(
        AtsVendor.SMARTRECRUITERS,
        "https://api.smartrecruiters.com/v1/companies/{slug}/postings?limit=1",
        "https://jobs.smartrecruiters.com/{slug}",
    ),
    Probe(
        AtsVendor.RECRUITEE,
        "https://{slug}.recruitee.com/api/offers/",
        "https://{slug}.recruitee.com/",
    ),
)


@dataclass(slots=True)
class Resolution:
    """What the resolver concluded about one company."""

    company_raw: str
    company_normalized: str
    resolved: bool
    vendor: AtsVendor | None = None
    token: str | None = None
    board_url: str | None = None
    domain: str | None = None
    inconclusive: bool = False
    attempts: dict[str, Any] = field(default_factory=dict)

    @property
    def cacheable(self) -> bool:
        """An inconclusive probe is never written to the cache."""
        return self.resolved or not self.inconclusive


class AtsResolver:
    """Probes ATS endpoints and maintains the ``company_ats`` cache."""

    def __init__(
        self,
        session: AsyncSession,
        *,
        settings: Settings | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
        probes: Sequence[Probe] = PROBES,
        max_slugs_per_company: int = 3,
    ) -> None:
        self.session = session
        self.settings = settings or get_settings()
        self.probes = list(probes)
        self.max_slugs = max_slugs_per_company
        self._client = HttpClient(
            source_name="ats_resolver",
            policy=RESOLVER_RATE_LIMIT,
            settings=self.settings,
            transport=transport,
            pace_by_host=True,
        )

    async def aclose(self) -> None:
        await self._client.aclose()

    @property
    def requests_made(self) -> int:
        return self._client.requests_made

    # --- Cache ------------------------------------------------------------

    async def cached(self, company: str) -> CompanyAtsRow | None:
        normalized = normalize_company(company)
        row = (
            await self.session.execute(
                select(CompanyAtsRow).where(col(CompanyAtsRow.company_normalized) == normalized)
            )
        ).scalar_one_or_none()
        if row is None:
            return None
        expires = row.expires_at if row.expires_at.tzinfo else row.expires_at.replace(tzinfo=UTC)
        if expires <= datetime.now(UTC):
            return None
        return row

    async def _store(self, resolution: Resolution, careers_url: str | None) -> None:
        if not resolution.cacheable:
            return
        ttl_days = (
            self.settings.ats_resolver_positive_ttl_days
            if resolution.resolved
            else self.settings.ats_resolver_negative_ttl_days
        )
        now = utcnow()
        statement = pg_insert(CompanyAtsRow).values(
            company_normalized=resolution.company_normalized,
            company_raw=resolution.company_raw,
            company_domain=resolution.domain,
            ats_vendor=resolution.vendor.value if resolution.vendor else None,
            board_token=resolution.token,
            board_url=resolution.board_url,
            resolved=resolution.resolved,
            attempts=resolution.attempts,
            careers_url=careers_url,
            checked_at=now,
            expires_at=now + timedelta(days=ttl_days),
        )
        await self.session.execute(
            statement.on_conflict_do_update(
                constraint=UQ_COMPANY_ATS,
                set_={
                    "company_raw": statement.excluded.company_raw,
                    "company_domain": statement.excluded.company_domain,
                    "ats_vendor": statement.excluded.ats_vendor,
                    "board_token": statement.excluded.board_token,
                    "board_url": statement.excluded.board_url,
                    "resolved": statement.excluded.resolved,
                    "attempts": statement.excluded.attempts,
                    "careers_url": statement.excluded.careers_url,
                    "checked_at": statement.excluded.checked_at,
                    "expires_at": statement.excluded.expires_at,
                },
            )
        )

    # --- Probing ----------------------------------------------------------

    async def resolve(
        self,
        company: str,
        *,
        domain: str | None = None,
        careers_url: str | None = None,
        force: bool = False,
    ) -> Resolution:
        """Resolve one company, consulting the cache unless ``force``."""
        normalized = normalize_company(company)
        if not normalized:
            return Resolution(company, "", resolved=False, attempts={"error": "empty company name"})

        if not force and (row := await self.cached(company)) is not None:
            return Resolution(
                company_raw=row.company_raw,
                company_normalized=row.company_normalized,
                resolved=row.resolved,
                vendor=AtsVendor(row.ats_vendor) if row.ats_vendor else None,
                token=row.board_token,
                board_url=row.board_url,
                domain=row.company_domain,
                attempts=dict(row.attempts or {}),
            )

        slugs = candidate_slugs(company)[: self.max_slugs]
        attempts: dict[str, Any] = {}
        inconclusive = False

        for probe in self.probes:
            for slug in slugs:
                if not slug:
                    continue
                label = f"{probe.vendor.value}:{slug}"
                try:
                    payload = await self._client.get_json(probe.url(slug))
                except HttpError as exc:
                    attempts[label] = exc.kind if exc.kind != "absent" else "absent"
                    if exc.kind not in {"absent", "unexpected_content_type", "malformed_json"}:
                        inconclusive = True
                    continue
                except Exception as exc:  # noqa: BLE001
                    attempts[label] = f"error:{type(exc).__name__}"
                    inconclusive = True
                    continue

                if probe.looks_like_a_board(payload):
                    attempts[label] = "resolved"
                    resolution = Resolution(
                        company_raw=company,
                        company_normalized=normalized,
                        resolved=True,
                        vendor=probe.vendor,
                        token=slug,
                        board_url=probe.board_url(slug),
                        domain=normalize_domain(domain),
                        attempts=attempts,
                    )
                    await self._store(resolution, careers_url)
                    log.info("resolver.hit", company=company, vendor=probe.vendor.value, token=slug)
                    return resolution
                attempts[label] = "wrong_shape"

        resolution = Resolution(
            company_raw=company,
            company_normalized=normalized,
            resolved=False,
            domain=normalize_domain(domain),
            inconclusive=inconclusive,
            attempts=attempts,
        )
        await self._store(resolution, careers_url)
        log.info(
            "resolver.miss",
            company=company,
            inconclusive=inconclusive,
            tried=len(attempts),
        )
        return resolution

    async def resolve_many(
        self, companies: Sequence[tuple[str, str | None, str | None]], *, concurrency: int = 3
    ) -> list[Resolution]:
        """Resolve a batch. Tuples are (company, domain, careers_url)."""
        semaphore = asyncio.Semaphore(concurrency)

        async def one(item: tuple[str, str | None, str | None]) -> Resolution:
            company, domain, careers = item
            async with semaphore:
                return await self.resolve(company, domain=domain, careers_url=careers)

        return list(await asyncio.gather(*(one(c) for c in companies)))

    # --- Reading the cache for adapter targets ----------------------------

    async def targets_for_vendor(self, vendor: AtsVendor) -> list[tuple[str, str, str | None]]:
        """Resolved (company, token, domain) triples for one ATS."""
        rows = (
            (
                await self.session.execute(
                    select(CompanyAtsRow).where(
                        col(CompanyAtsRow.resolved).is_(True),
                        col(CompanyAtsRow.ats_vendor) == vendor.value,
                    )
                )
            )
            .scalars()
            .all()
        )
        return [
            (row.company_raw, row.board_token, row.company_domain)
            for row in rows
            if row.board_token
        ]

    async def unresolved_with_careers_url(self) -> list[tuple[str, str]]:
        """Companies with no ATS but a careers page, for the JSON-LD adapter."""
        rows = (
            (
                await self.session.execute(
                    select(CompanyAtsRow).where(
                        col(CompanyAtsRow.resolved).is_(False),
                        col(CompanyAtsRow.careers_url).is_not(None),
                    )
                )
            )
            .scalars()
            .all()
        )
        return [(row.company_raw, row.careers_url) for row in rows if row.careers_url]
