"""Enriching partial postings.

An alert email carries a title, a company, a location and at best two lines of
snippet. Scoring that as if it were a job description produces a confident
number built on nothing, so a partial posting is enriched before it is scored
properly, or it is scored as partial and capped.

Where the full description comes from, in order:

1. The employer's ATS board, through the resolver. This is the good path: it
   returns the same description the employer wrote, and it costs one request
   against an API built for the purpose.
2. The employer's careers page, through the JSON-LD adapter, robots respected.

Where it never comes from: the listing URL the email carried. LinkedIn, Indeed,
Wellfound, Dice, Built In, ZipRecruiter and Glassdoor are never fetched by this
system, and the guard below is what makes that true in code rather than only in
the README. The hosts come from the parsers themselves, so adding a parser
automatically extends the block list.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from urllib.parse import urlparse

import httpx
from sqlalchemy.ext.asyncio import AsyncSession

from shortlist.adapters.ats import (
    AshbyAdapter,
    AtsAdapter,
    AtsTarget,
    GreenhouseAdapter,
    LeverAdapter,
    RecruiteeAdapter,
    SmartRecruitersAdapter,
    WorkableAdapter,
)
from shortlist.adapters.email.parsers import LISTING_HOSTS
from shortlist.adapters.jsonld import CareersTarget, JsonLdCareersAdapter
from shortlist.logging_setup import get_logger
from shortlist.normalize.text import to_plain_text
from shortlist.normalize.title import title_key as build_title_key
from shortlist.resolver import AtsResolver
from shortlist.schema.canonical import MIN_DESCRIPTION_CHARS, JobPosting, content_hash
from shortlist.schema.enums import AtsVendor, SourceConfidence
from shortlist.schema.raw import RawPosting
from shortlist.settings import Settings, get_settings

log = get_logger(__name__)

# Typed as a factory rather than as ``type[AtsAdapter]``: every value is a
# concrete subclass, and the base class is abstract, so the class form does not
# type check even though it is exactly what these are.
AtsAdapterFactory = Callable[..., AtsAdapter]

_ATS_ADAPTERS: dict[AtsVendor, AtsAdapterFactory] = {
    AtsVendor.GREENHOUSE: GreenhouseAdapter,
    AtsVendor.LEVER: LeverAdapter,
    AtsVendor.ASHBY: AshbyAdapter,
    AtsVendor.WORKABLE: WorkableAdapter,
    AtsVendor.SMARTRECRUITERS: SmartRecruitersAdapter,
    AtsVendor.RECRUITEE: RecruiteeAdapter,
}


class ForbiddenFetchError(RuntimeError):
    """Raised if anything ever tries to fetch a listing host."""


def guard_url(url: str) -> str:
    """Refuse a URL on a site this system does not fetch.

    Called on every URL the enricher is about to request. It raises rather than
    returning False, because a silent skip here would look like "nothing to
    enrich" instead of "we nearly broke the rule".
    """
    host = (urlparse(url).netloc or "").casefold().removeprefix("www.")
    for blocked in LISTING_HOSTS:
        if host == blocked or host.endswith("." + blocked):
            msg = (
                f"refusing to fetch {url}. {blocked} is covered through the user's own "
                "job alert emails and is never requested by this system."
            )
            raise ForbiddenFetchError(msg)
    return url


@dataclass(slots=True)
class EnrichmentStats:
    considered: int = 0
    enriched_via_ats: int = 0
    enriched_via_careers: int = 0
    enriched_via_subset_title: int = 0
    unresolvable: int = 0
    no_match_on_board: int = 0
    ambiguous_title: int = 0
    blocked_hosts: list[str] = field(default_factory=list)


def match_on_board(title: str, board: dict[str, RawPosting]) -> tuple[RawPosting | None, str]:
    """Find the board posting an alert email was describing.

    Exact title key first. Failing that, a board title whose words are a strict
    superset of the alert's words, which is the common case: an alert email says
    "MLOps Engineer" and the board says "MLOps Engineer, Feature Platform".

    A subset match that hits two board postings is refused. "Machine Learning
    Engineer" is a subset of both the fraud role and the pricing role at the
    same company, and copying one of their descriptions onto the other would put
    a confidently wrong requirement list in front of the user.
    """
    key = build_title_key(title)
    if key in board:
        return board[key], "exact"

    words = set(key.split())
    if len(words) < 2:
        return None, "title too short to match on"

    candidates = [posting for board_key, posting in board.items() if words < set(board_key.split())]
    if len(candidates) == 1:
        return candidates[0], "subset"
    if len(candidates) > 1:
        return None, "ambiguous"
    return None, "no match"


class PartialEnricher:
    """Fetches full descriptions for partial postings worth the request."""

    def __init__(
        self,
        session: AsyncSession,
        *,
        settings: Settings | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
        max_companies: int = 25,
    ) -> None:
        self.settings = settings or get_settings()
        self.session = session
        self.transport = transport
        self.max_companies = max_companies
        self.stats = EnrichmentStats()
        self._board_cache: dict[tuple[str, str], dict[str, RawPosting]] = {}

    async def enrich(self, postings: list[JobPosting]) -> list[JobPosting]:
        """Fill in descriptions for partial postings, in place, returning the list."""
        # Partial confidence is what decides this, not the length of the text.
        # A source that says its description is truncated is telling you the
        # text is a summary, and a 300 character summary is no more scoreable
        # than a 60 character one.
        candidates = [p for p in postings if p.source_confidence is SourceConfidence.PARTIAL]
        if not candidates:
            return postings

        by_company: dict[str, list[JobPosting]] = {}
        for posting in candidates:
            by_company.setdefault(posting.company, []).append(posting)

        resolver = AtsResolver(self.session, settings=self.settings, transport=self.transport)
        try:
            for company in list(by_company)[: self.max_companies]:
                group = by_company[company]
                self.stats.considered += len(group)
                await self._enrich_company(resolver, company, group)
        finally:
            await resolver.aclose()

        log.info(
            "enrich.finished",
            considered=self.stats.considered,
            via_ats=self.stats.enriched_via_ats,
            via_careers=self.stats.enriched_via_careers,
            unresolvable=self.stats.unresolvable,
        )
        return postings

    async def _enrich_company(
        self, resolver: AtsResolver, company: str, group: list[JobPosting]
    ) -> None:
        sample = group[0]
        resolution = await resolver.resolve(sample.company_raw, domain=sample.company_domain)

        if resolution.resolved and resolution.vendor and resolution.token:
            board = await self._board_postings(resolution.vendor, resolution.token, company)
            matched = 0
            for posting in group:
                candidate, how = match_on_board(posting.title, board)
                if candidate is None:
                    if how == "ambiguous":
                        self.stats.ambiguous_title += 1
                        log.info(
                            "enrich.ambiguous_title",
                            company=posting.company_raw,
                            title=posting.title,
                        )
                    continue
                _apply(posting, candidate)
                matched += 1
                if how == "subset":
                    self.stats.enriched_via_subset_title += 1
            self.stats.enriched_via_ats += matched
            self.stats.no_match_on_board += len(group) - matched
            return

        careers_url = _careers_url_for(sample)
        if careers_url is None:
            self.stats.unresolvable += len(group)
            return

        try:
            guard_url(careers_url)
        except ForbiddenFetchError as exc:
            self.stats.blocked_hosts.append(str(exc))
            self.stats.unresolvable += len(group)
            return

        adapter = JsonLdCareersAdapter(
            [
                CareersTarget(
                    company=sample.company_raw,
                    careers_url=careers_url,
                    domain=sample.company_domain,
                )
            ],
            self.session,
            settings=self.settings,
            transport=self.transport,
        )
        result = await adapter.fetch()
        index = {build_title_key(p.title): p for p in result.postings}
        matched = 0
        for posting in group:
            candidate, _how = match_on_board(posting.title, index)
            if candidate is None:
                continue
            _apply(posting, candidate)
            matched += 1
        self.stats.enriched_via_careers += matched
        if matched == 0:
            self.stats.unresolvable += len(group)

    async def _board_postings(
        self, vendor: AtsVendor, token: str, company: str
    ) -> dict[str, RawPosting]:
        cache_key = (vendor.value, token)
        if cache_key in self._board_cache:
            return self._board_cache[cache_key]

        adapter_factory = _ATS_ADAPTERS.get(vendor)
        if adapter_factory is None:
            self._board_cache[cache_key] = {}
            return {}

        adapter = adapter_factory(
            [AtsTarget(company=company, token=token)],
            settings=self.settings,
            transport=self.transport,
        )
        result = await adapter.fetch()
        index = {build_title_key(p.title): p for p in result.postings}
        self._board_cache[cache_key] = index
        return index


def _apply(posting: JobPosting, source: RawPosting) -> None:
    """Copy a full description onto a partial posting.

    Refuses a replacement that is not substantially longer than what is already
    there, so that a board summary never overwrites a better snippet.
    """
    text = to_plain_text(source.description_raw, is_html=source.description_is_html)
    if len(text) < MIN_DESCRIPTION_CHARS or len(text) <= len(posting.description_raw):
        return
    posting.description_raw = text
    posting.description_hash = content_hash(text)
    posting.source_confidence = SourceConfidence.FULL
    posting.requirements = None
    posting.score = None
    if source.posted_at and posting.posted_at is None:
        posting.posted_at = source.posted_at
    # The apply URL from the board beats the alert email's listing link, which
    # is both a tracking redirect and a page this system will not fetch.
    posting.source_url = source.apply_url
    log.debug("enrich.applied", company=posting.company_raw, title=posting.title)


def _careers_url_for(posting: JobPosting) -> str | None:
    if not posting.company_domain:
        return None
    return f"https://{posting.company_domain}/careers"
