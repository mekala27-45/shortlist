"""Y Combinator company list, resolved through the ATS resolver.

    GET https://api.ycombinator.com/v0.1/companies?page=N

This adapter returns no postings of its own. It produces target companies.

The alternative would be scraping Work at a Startup, and this is better on both
counts that matter: it uses a documented API, and it yields the full job
description, because the roles come back through the company's own ATS in
Tier 1 rather than through a listing page summary.

The same pattern applies to any other startup ecosystem: get a company list,
resolve it to ATS boards, pull Tier 1.
"""

from __future__ import annotations

import asyncio
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

import httpx

from shortlist.adapters.http import HttpClient, HttpError
from shortlist.adapters.ratelimit import RateLimitPolicy
from shortlist.logging_setup import get_logger
from shortlist.normalize.company import normalize_domain
from shortlist.settings import Settings, get_settings

log = get_logger(__name__)

BASE_URL = "https://api.ycombinator.com/v0.1/companies"
YC_RATE_LIMIT = RateLimitPolicy(min_interval_seconds=1.0, max_concurrency=1)
MAX_PAGES = 40

# Tags that mark a company as worth resolving. A YC batch is mostly consumer
# apps and fintech; the ones that hire ML engineers cluster tightly.
DEFAULT_TAG_FILTER: frozenset[str] = frozenset(
    {
        "artificial-intelligence",
        "ai",
        "ai-assistant",
        "aiops",
        "machine-learning",
        "ml",
        "generative-ai",
        "ai-powered-drug-discovery",
        "data-engineering",
        "data-science",
        "databases",
        "developer-tools",
        "infrastructure",
        "devops",
        "analytics",
        "big-data",
        "nlp",
        "computer-vision",
        "robotics",
        "llm",
        "agents",
    }
)

# Companies that shut down or were acquired still appear in the list.
ACTIVE_STATUSES: frozenset[str] = frozenset({"active", "public", ""})


@dataclass(frozen=True, slots=True)
class StartupCompany:
    """A company worth running through the ATS resolver."""

    name: str
    domain: str | None
    batch: str | None
    tags: tuple[str, ...]
    team_size: int | None
    source: str = "ycombinator"


class YCombinatorCompanyAdapter:
    """Produces target companies rather than postings.

    Deliberately not an ``Adapter``. It contributes nothing to the posting count
    and everything to the target list, and giving it the same interface as a
    posting source would make every count in the run report wrong.
    """

    name = "ycombinator"

    def __init__(
        self,
        *,
        settings: Settings | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
        tag_filter: frozenset[str] = DEFAULT_TAG_FILTER,
        max_pages: int = MAX_PAGES,
        min_team_size: int = 5,
    ) -> None:
        self.settings = settings or get_settings()
        self._transport = transport
        self.tag_filter = tag_filter
        self.max_pages = max_pages
        self.min_team_size = min_team_size
        self.errors: list[str] = []

    async def companies(self) -> list[StartupCompany]:
        """Every matching company across the paginated list."""
        client = HttpClient(
            source_name=self.name,
            policy=YC_RATE_LIMIT,
            settings=self.settings,
            transport=self._transport,
        )
        out: list[StartupCompany] = []
        seen: set[str] = set()
        try:
            page = 1
            while page <= self.max_pages:
                try:
                    payload = await client.get_json(BASE_URL, params={"page": page})
                except HttpError as exc:
                    self.errors.append(f"page {page}: {exc}")
                    log.warning("ycombinator.page_failed", page=page, error=str(exc))
                    break

                companies = payload.get("companies") if isinstance(payload, dict) else None
                if not isinstance(companies, list) or not companies:
                    break

                for entry in companies:
                    if not isinstance(entry, dict):
                        continue
                    company = self._to_company(entry)
                    if company is None:
                        continue
                    key = company.domain or company.name.casefold()
                    if key in seen:
                        continue
                    seen.add(key)
                    out.append(company)

                total_pages = payload.get("totalPages")
                next_page = payload.get("nextPage")
                if isinstance(next_page, int) and next_page > page:
                    page = next_page
                elif isinstance(total_pages, int) and page >= total_pages:
                    break
                else:
                    page += 1
                await asyncio.sleep(0)
        finally:
            await client.aclose()

        log.info("ycombinator.companies", matched=len(out), pages_read=min(page, self.max_pages))
        return out

    def _to_company(self, entry: dict[str, Any]) -> StartupCompany | None:
        name = str(entry.get("name") or "").strip()
        if not name:
            return None

        status = str(entry.get("status") or "").strip().casefold()
        if status and status not in ACTIVE_STATUSES:
            return None

        tags = tuple(
            str(t).strip().casefold().replace(" ", "-")
            for t in (entry.get("tags") or entry.get("industries") or [])
            if t
        )
        if self.tag_filter and not (set(tags) & self.tag_filter):
            return None

        team_size = entry.get("teamSize")
        size = int(team_size) if isinstance(team_size, int | float) and team_size else None
        # A three person company does not have an ATS board and resolving it
        # burns six requests to learn nothing.
        if size is not None and size < self.min_team_size:
            return None

        return StartupCompany(
            name=name,
            domain=normalize_domain(entry.get("website")),
            batch=str(entry.get("batch") or "") or None,
            tags=tags,
            team_size=size,
        )


def companies_to_resolver_input(
    companies: Sequence[StartupCompany],
) -> list[tuple[str, str | None, str | None]]:
    """Shape the resolver expects: (company, domain, careers_url)."""
    return [
        (c.name, c.domain, f"https://{c.domain}/careers" if c.domain else None) for c in companies
    ]
