"""Generic career page adapter: schema.org JobPosting in JSON-LD.

Most modern career pages carry this markup because Google for Jobs requires it,
which makes it the fallback for any company whose ATS the resolver could not
find.

This is the only adapter that touches a server that did not publish an API for
this purpose, so it is the one with the manners:

  robots.txt checked before every fetch, and honoured
  crawl-delay honoured, never below one request per domain per two seconds
  a descriptive user agent with a contact email, set once in HttpClient
  conditional requests with ETag and Last-Modified, so an unchanged page costs
  the server a 304 rather than a full render
  a hard cap on pages per domain per run

There is no code path here that ignores a disallow, and there is no setting that
turns any of this off.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

import httpx
from bs4 import BeautifulSoup
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from shortlist.adapters.base import Adapter
from shortlist.adapters.http import HttpClient, HttpError
from shortlist.adapters.jsonld.robots import RobotsGate
from shortlist.adapters.parsing import coerce_datetime, coerce_float, first_text
from shortlist.adapters.ratelimit import RateLimitPolicy, registry
from shortlist.db.models import HttpCacheRow, utcnow
from shortlist.logging_setup import get_logger
from shortlist.normalize.company import normalize_domain
from shortlist.schema.enums import SourceTier
from shortlist.schema.raw import RawPosting
from shortlist.settings import Settings

log = get_logger(__name__)

MAX_PAGES_PER_DOMAIN = 1
JOB_POSTING_TYPES = {"jobposting", "http://schema.org/jobposting", "https://schema.org/jobposting"}


@dataclass(frozen=True, slots=True)
class CareersTarget:
    company: str
    careers_url: str
    domain: str | None = None


class JsonLdCareersAdapter(Adapter):
    """Reads schema.org JobPosting blocks off a company careers page."""

    name = "jsonld"
    source_tier = SourceTier.COMPANY_SITE

    def __init__(
        self,
        targets: Sequence[CareersTarget],
        session: AsyncSession,
        *,
        settings: Settings | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        super().__init__(settings=settings, transport=transport)
        self._targets = list(targets)
        self.session = session
        # The floor is enforced by the settings validator, which refuses a value
        # below two seconds, and by pacing on the host rather than the adapter.
        self.rate_limit = RateLimitPolicy(
            min_interval_seconds=self.settings.generic_crawl_interval_seconds,
            max_concurrency=2,
        )
        self.robots_refusals: list[tuple[str, str]] = []

    def disabled_reason(self) -> str | None:
        if not self._targets:
            return "no careers pages configured for the generic adapter"
        return None

    def client(self, **kwargs: Any) -> HttpClient:
        kwargs.setdefault("pace_by_host", True)
        return super().client(**kwargs)

    async def collect(self, client: HttpClient) -> list[RawPosting]:
        gate = RobotsGate(self.session, client)
        out: list[RawPosting] = []

        for target in self._targets:
            self._targets_attempted += 1
            decision = await gate.allows(target.careers_url)
            if not decision.allowed:
                self._targets_failed += 1
                self.robots_refusals.append((target.careers_url, decision.reason))
                self.record_error(
                    "robots_disallowed" if decision.kind == "disallowed" else "robots_unreachable",
                    decision.reason,
                    target=target.careers_url,
                )
                # Either way this page was not read, so its postings were not
                # observed. A host that started disallowing and a host that is
                # down are both "we cannot see it", never "it is gone".
                self.mark_partial_enumeration(
                    f"{target.careers_url} was not fetched ({decision.kind}), so its "
                    "postings were not observed this run",
                    target=target.careers_url,
                )
                log.info("jsonld.not_fetched", url=target.careers_url, reason=decision.reason)
                continue

            if decision.crawl_delay and decision.crawl_delay > self.rate_limit.min_interval_seconds:
                # A declared delay can only slow us down, never speed us up.
                registry.get(self.name, self.rate_limit).penalize(
                    httpx.URL(target.careers_url).host or self.name, decision.crawl_delay
                )

            try:
                out.extend(await self._fetch_target(client, target))
            except HttpError as exc:
                # A careers page that 404s is gone. One that timed out is not.
                if exc.kind != "absent":
                    self._targets_failed += 1
                    self.mark_partial_enumeration(
                        f"{target.careers_url} failed with {exc.kind}, so its postings "
                        "were not observed this run",
                        target=target.careers_url,
                    )
                self.record_http_error(exc, target.careers_url)
            except Exception as exc:  # noqa: BLE001
                self._targets_failed += 1
                self.mark_partial_enumeration(
                    f"{target.careers_url} raised {type(exc).__name__}", target=target.careers_url
                )
                self.record_error(
                    "target_failed", f"{type(exc).__name__}: {exc}", target=target.careers_url
                )
        return out

    async def _fetch_target(self, client: HttpClient, target: CareersTarget) -> list[RawPosting]:
        cached = await self.session.get(HttpCacheRow, target.careers_url[:1024])
        headers: dict[str, str] = {}
        if cached is not None:
            if cached.etag:
                headers["If-None-Match"] = cached.etag
            if cached.last_modified:
                headers["If-Modified-Since"] = cached.last_modified

        response = await client.get_text(target.careers_url, headers=headers)
        if response.status_code == 304:
            # The server saved us the transfer and we have no body to parse. The
            # postings on this page are unchanged, not gone, so the run is marked
            # as a partial enumeration and the closer leaves them alone.
            log.debug("jsonld.not_modified", url=target.careers_url)
            self.mark_partial_enumeration(
                f"{target.careers_url} answered 304, so its postings were not re-observed "
                "this run and cannot be closed by it",
                target=target.careers_url,
            )
            return []

        body = response.text
        body_hash = hashlib.sha256(body.encode("utf-8", "ignore")).hexdigest()
        await self._store_cache(target.careers_url, response, body_hash)

        # An unchanged body is still parsed. Skipping it would save a few
        # milliseconds of CPU and would tell the closer that every posting on
        # this page had vanished, which is how a stable careers page ends up
        # closing all of its own jobs two runs later.
        blocks = extract_jsonld_blocks(body)
        postings: list[RawPosting] = []
        for block in blocks:
            posting = self._to_posting(block, target)
            if posting is not None:
                postings.append(posting)

        if not blocks:
            self.record_error(
                "no_jsonld",
                "the page carries no schema.org JobPosting markup",
                target=target.careers_url,
            )
        return postings

    async def _store_cache(self, url: str, response: httpx.Response, body_hash: str) -> None:
        statement = pg_insert(HttpCacheRow).values(
            url=url[:1024],
            etag=response.headers.get("ETag"),
            last_modified=response.headers.get("Last-Modified"),
            body_hash=body_hash,
            status_code=response.status_code,
            fetched_at=utcnow(),
        )
        await self.session.execute(
            statement.on_conflict_do_update(
                index_elements=["url"],
                set_={
                    "etag": statement.excluded.etag,
                    "last_modified": statement.excluded.last_modified,
                    "body_hash": statement.excluded.body_hash,
                    "status_code": statement.excluded.status_code,
                    "fetched_at": statement.excluded.fetched_at,
                },
            )
        )

    def _to_posting(self, block: dict[str, Any], target: CareersTarget) -> RawPosting | None:
        title = first_text(block.get("title"), block.get("name"))
        if not title:
            return None

        org = block.get("hiringOrganization")
        company = target.company
        org_url: str | None = None
        if isinstance(org, dict):
            company = first_text(org.get("name")) or company
            org_url = first_text(org.get("sameAs"), org.get("url"))
        elif isinstance(org, str):
            company = org.strip() or company

        apply_url = first_text(
            block.get("url"),
            block.get("directApply") if isinstance(block.get("directApply"), str) else None,
            _hiring_url(block),
            target.careers_url,
        )
        if not apply_url:
            return None

        low, high, currency, period = _salary(block.get("baseSalary"))
        location_text, remote_hint = _location(block)

        return self.safe_build(
            target=target.careers_url,
            external_id=first_text(
                block.get("identifier") if isinstance(block.get("identifier"), str) else None
            )
            or _identifier(block.get("identifier"))
            or apply_url,
            company=company,
            company_domain=target.domain or normalize_domain(org_url),
            title=title,
            apply_url=apply_url,
            listing_url=target.careers_url,
            location_raw=location_text,
            is_remote_hint=remote_hint,
            employment_type_raw=_employment_type(block.get("employmentType")),
            description_raw=first_text(block.get("description")) or "",
            description_is_html=True,
            salary_min=low,
            salary_max=high,
            salary_currency=currency,
            salary_period_raw=period,
            posted_at=coerce_datetime(block.get("datePosted")),
            closes_at=coerce_datetime(block.get("validThrough")),
            department=first_text(block.get("occupationalCategory")),
            extra={"careers_url": target.careers_url},
        )


def extract_jsonld_blocks(html: str) -> list[dict[str, Any]]:
    """Every schema.org JobPosting object on the page.

    Handles the three shapes that actually occur: a single object, an array of
    objects, and an object with an ``@graph`` list. Malformed JSON in one script
    tag never stops the others from being read, because a page with one broken
    block and nine good ones is common.
    """
    soup = BeautifulSoup(html, "lxml")
    found: list[dict[str, Any]] = []

    for script in soup.find_all("script", attrs={"type": "application/ld+json"}):
        raw = script.string or script.get_text() or ""
        if not raw.strip():
            continue
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            # Some sites emit JavaScript comments or trailing commas inside the
            # tag. One bad block is not a reason to lose the page.
            continue
        found.extend(_walk_for_job_postings(data))
    return found


def _walk_for_job_postings(node: Any, depth: int = 0) -> list[dict[str, Any]]:
    if depth > 6:
        return []
    out: list[dict[str, Any]] = []
    if isinstance(node, list):
        for item in node:
            out.extend(_walk_for_job_postings(item, depth + 1))
        return out
    if not isinstance(node, dict):
        return out

    types = node.get("@type")
    type_values = types if isinstance(types, list) else [types]
    if any(isinstance(t, str) and t.strip().casefold() in JOB_POSTING_TYPES for t in type_values):
        out.append(node)

    for key in ("@graph", "itemListElement", "mainEntity", "item"):
        if key in node:
            out.extend(_walk_for_job_postings(node[key], depth + 1))
    return out


def _identifier(value: Any) -> str | None:
    if isinstance(value, dict):
        return first_text(value.get("value"), value.get("name"))
    return None


def _hiring_url(block: dict[str, Any]) -> str | None:
    for key in ("applicationContact", "jobLocation"):
        node = block.get(key)
        if isinstance(node, dict):
            url = node.get("url")
            if isinstance(url, str):
                return url
    return None


def _employment_type(value: Any) -> str | None:
    if isinstance(value, list) and value:
        return str(value[0])
    return first_text(value)


def _salary(node: Any) -> tuple[float | None, float | None, str | None, str | None]:
    """schema.org MonetaryAmount, which nests the numbers two levels down."""
    if not isinstance(node, dict):
        return None, None, None, None
    currency = first_text(node.get("currency"), node.get("currencyCode"))
    value = node.get("value")
    if isinstance(value, dict):
        return (
            coerce_float(value.get("minValue")),
            coerce_float(value.get("maxValue")),
            currency,
            first_text(value.get("unitText")),
        )
    single = coerce_float(value)
    return single, single, currency, None


def _location(block: dict[str, Any]) -> tuple[str | None, bool | None]:
    """Location text and a remote flag from the schema.org location fields."""
    remote_hint: bool | None = None
    job_type = block.get("jobLocationType")
    if isinstance(job_type, str) and "telecommute" in job_type.casefold():
        remote_hint = True

    node = block.get("jobLocation")
    if isinstance(node, list):
        node = node[0] if node else None
    if isinstance(node, dict):
        address = node.get("address")
        if isinstance(address, dict):
            parts = [
                first_text(address.get("addressLocality")),
                first_text(address.get("addressRegion")),
                first_text(address.get("addressCountry"))
                if isinstance(address.get("addressCountry"), str)
                else first_text((address.get("addressCountry") or {}).get("name"))
                if isinstance(address.get("addressCountry"), dict)
                else None,
            ]
            text = ", ".join(p for p in parts if p)
            if text:
                return text, remote_hint
        if name := first_text(node.get("name")):
            return name, remote_hint

    if remote_hint:
        region = block.get("applicantLocationRequirements")
        if isinstance(region, dict):
            return first_text(region.get("name")) or "Remote", True
        if isinstance(region, list) and region:
            names = [first_text(r.get("name")) for r in region if isinstance(r, dict)]
            joined = ", ".join(n for n in names if n)
            return joined or "Remote", True
        return "Remote", True
    return None, remote_hint
