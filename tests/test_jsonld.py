"""The generic career page adapter and its manners."""

from __future__ import annotations

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from shortlist.adapters.jsonld import CareersTarget, JsonLdCareersAdapter, extract_jsonld_blocks
from shortlist.db.models import HttpCacheRow, RobotsCacheRow
from shortlist.settings import Settings
from shortlist.testing import ReplayTransport
from tests.conftest import requires_db

OSCAR = CareersTarget(
    company="Oscar Health", careers_url="https://www.hioscar.com/careers", domain="hioscar.com"
)
BLOCKED = CareersTarget(
    company="Blocked Example", careers_url="https://careers.blocked-example.com/jobs"
)


def test_extraction_survives_one_malformed_block(fixture_dir) -> None:  # type: ignore[no-untyped-def]
    """A page with one broken script tag and nine good ones is common."""
    html = (fixture_dir / "jsonld" / "hioscar_careers.html").read_text(encoding="utf-8")
    blocks = extract_jsonld_blocks(html)
    assert len(blocks) == 2
    assert {b["title"] for b in blocks} == {
        "Machine Learning Engineer, Personalization",
        "Staff Machine Learning Engineer, Claims",
    }


def test_a_page_with_no_markup_yields_nothing_without_raising() -> None:
    assert extract_jsonld_blocks("<html><body><h1>Careers</h1></body></html>") == []
    assert extract_jsonld_blocks("") == []


@requires_db
async def test_adapter_parses_a_careers_page(
    session: AsyncSession, settings: Settings, transport: ReplayTransport
) -> None:
    adapter = JsonLdCareersAdapter([OSCAR], session, settings=settings, transport=transport)
    result = await adapter.fetch()

    assert len(result.postings) == 2
    personalization = next(p for p in result.postings if "Personalization" in p.title)
    assert personalization.company == "Oscar Health"
    assert personalization.company_domain == "hioscar.com"
    assert personalization.salary_min == 168000
    assert personalization.location_raw == "New York, NY, US"

    claims = next(p for p in result.postings if "Claims" in p.title)
    assert claims.is_remote_hint is True, "jobLocationType TELECOMMUTE means remote"

    # robots.txt is fetched before the page, every time.
    assert transport.requests_matching(r"hioscar\.com/robots\.txt")


@requires_db
async def test_robots_disallow_is_honoured_and_recorded(
    session: AsyncSession, settings: Settings, transport: ReplayTransport
) -> None:
    """A host that says no is not fetched, and the refusal is visible."""
    adapter = JsonLdCareersAdapter([BLOCKED], session, settings=settings, transport=transport)
    result = await adapter.fetch()

    assert result.postings == []
    assert any(e.kind == "robots_disallowed" for e in result.errors)
    assert adapter.robots_refusals

    fetched = transport.requests_matching(r"careers\.blocked-example\.com")
    assert all("robots.txt" in url for url in fetched), (
        "the only request to a disallowing host may be for its robots.txt"
    )


@requires_db
async def test_robots_and_page_are_cached_for_conditional_requests(
    session: AsyncSession, settings: Settings, transport: ReplayTransport
) -> None:
    adapter = JsonLdCareersAdapter([OSCAR], session, settings=settings, transport=transport)
    await adapter.fetch()
    await session.commit()

    robots = (await session.execute(select(RobotsCacheRow))).scalars().all()
    assert [r.host for r in robots] == ["www.hioscar.com"]
    assert robots[0].crawl_delay_seconds is None or robots[0].crawl_delay_seconds >= 0

    cache = (await session.execute(select(HttpCacheRow))).scalars().all()
    assert cache and cache[0].etag == '"oscar-v3"'


@requires_db
async def test_an_unchanged_page_still_reports_its_postings(
    session: AsyncSession, settings: Settings, transport: ReplayTransport
) -> None:
    """The bug this guards against closes every job on a stable careers page.

    A second run gets the same bytes. Returning nothing would tell the closer
    that all of these postings had vanished, and two runs later they would all
    be marked closed.
    """
    adapter = JsonLdCareersAdapter([OSCAR], session, settings=settings, transport=transport)
    first = await adapter.fetch()
    await session.commit()
    second = await JsonLdCareersAdapter(
        [OSCAR], session, settings=settings, transport=transport
    ).fetch()

    assert len(second.postings) == len(first.postings) == 2
    assert second.enumerated_fully is True


@requires_db
async def test_a_304_marks_the_run_as_a_partial_enumeration(
    session: AsyncSession, settings: Settings, transport: ReplayTransport
) -> None:
    """No body means no observation, which is different from no postings."""
    import httpx

    class NotModified(httpx.AsyncBaseTransport):
        async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
            if request.url.path.endswith("robots.txt"):
                return httpx.Response(404, request=request)
            return httpx.Response(304, request=request)

    adapter = JsonLdCareersAdapter([OSCAR], session, settings=settings, transport=NotModified())
    result = await adapter.fetch()

    assert result.postings == []
    assert result.enumerated_fully is False
    assert any(e.kind == "partial_enumeration" for e in result.errors)


@requires_db
async def test_the_adapter_disables_itself_with_no_targets(
    session: AsyncSession, settings: Settings
) -> None:
    result = await JsonLdCareersAdapter([], session, settings=settings).fetch()
    assert result.disabled_reason is not None


def test_crawl_interval_cannot_be_configured_below_the_floor() -> None:
    with pytest.raises(ValueError, match=r"floor is 2\.0 seconds"):
        Settings(generic_crawl_interval_seconds=0.1)
