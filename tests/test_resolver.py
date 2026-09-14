"""The ATS resolver and its cache.

The cache is the part that matters. A resolver that re-probes six endpoints for
every unresolvable company on every run is slow and rude, and a resolver that
caches a network blip as "this company has no ATS" silently drops a target for a
month and nobody notices.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col

from shortlist.db.models import CompanyAtsRow
from shortlist.resolver import PROBES, AtsResolver
from shortlist.schema.enums import AtsVendor
from shortlist.settings import Settings
from shortlist.testing import ReplayTransport
from tests.conftest import requires_db


@requires_db
async def test_resolves_a_company_to_its_board(
    session: AsyncSession, settings: Settings, lenient_transport: ReplayTransport
) -> None:
    resolver = AtsResolver(session, settings=settings, transport=lenient_transport)
    try:
        result = await resolver.resolve("Anthropic", domain="anthropic.com")
    finally:
        await resolver.aclose()

    assert result.resolved is True
    assert result.vendor is AtsVendor.GREENHOUSE
    assert result.token == "anthropic"
    assert result.board_url == "https://boards.greenhouse.io/anthropic"


@requires_db
async def test_tries_several_slugs_for_one_company(
    session: AsyncSession, settings: Settings, lenient_transport: ReplayTransport
) -> None:
    """ "Scale AI" is scaleai, scale-ai and scale to six different vendors."""
    resolver = AtsResolver(session, settings=settings, transport=lenient_transport)
    try:
        result = await resolver.resolve("Scale AI", domain="scale.com")
    finally:
        await resolver.aclose()

    assert result.resolved is True
    assert result.vendor is AtsVendor.LEVER
    assert result.token == "scale"
    assert len(result.attempts) > 1


@requires_db
async def test_a_hit_is_cached_and_not_probed_again(
    session: AsyncSession, settings: Settings, lenient_transport: ReplayTransport
) -> None:
    resolver = AtsResolver(session, settings=settings, transport=lenient_transport)
    try:
        await resolver.resolve("Anthropic")
        first_count = resolver.requests_made
        assert first_count > 0
        again = await resolver.resolve("Anthropic")
        assert resolver.requests_made == first_count, "a cached hit makes no requests"
        assert again.resolved is True
        assert again.token == "anthropic"
    finally:
        await resolver.aclose()


@requires_db
async def test_a_miss_is_cached_with_a_shorter_ttl(
    session: AsyncSession, settings: Settings, lenient_transport: ReplayTransport
) -> None:
    """A company can adopt an ATS next month, so a miss expires sooner than a hit."""
    resolver = AtsResolver(session, settings=settings, transport=lenient_transport)
    try:
        result = await resolver.resolve("Nobody At All")
    finally:
        await resolver.aclose()
    await session.commit()

    assert result.resolved is False
    assert result.inconclusive is False

    row = (
        await session.execute(
            select(CompanyAtsRow).where(col(CompanyAtsRow.company_normalized) == "nobody at all")
        )
    ).scalar_one()
    assert row.resolved is False
    lifetime = row.expires_at.replace(tzinfo=UTC) - datetime.now(UTC)
    assert lifetime < timedelta(days=settings.ats_resolver_positive_ttl_days)
    assert lifetime > timedelta(days=settings.ats_resolver_negative_ttl_days - 1)


@requires_db
async def test_an_inconclusive_probe_is_never_cached(
    session: AsyncSession, settings: Settings
) -> None:
    """This is the one that matters.

    Caching a timeout as "no ATS" drops a target company for thirty days and
    produces no error to notice.
    """

    class Flaky(httpx.AsyncBaseTransport):
        async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectTimeout("the network blinked", request=request)

    resolver = AtsResolver(session, settings=settings, transport=Flaky())
    try:
        result = await resolver.resolve("Flaky Company")
    finally:
        await resolver.aclose()
    await session.commit()

    assert result.resolved is False
    assert result.inconclusive is True
    assert result.cacheable is False

    rows = (
        (
            await session.execute(
                select(CompanyAtsRow).where(
                    col(CompanyAtsRow.company_normalized) == "flaky company"
                )
            )
        )
        .scalars()
        .all()
    )
    assert rows == [], "an inconclusive probe wrote a cache row"


@requires_db
async def test_an_expired_cache_row_is_re_probed(
    session: AsyncSession, settings: Settings, lenient_transport: ReplayTransport
) -> None:
    resolver = AtsResolver(session, settings=settings, transport=lenient_transport)
    try:
        await resolver.resolve("Anthropic")
        await session.commit()

        row = (
            await session.execute(
                select(CompanyAtsRow).where(col(CompanyAtsRow.company_normalized) == "anthropic")
            )
        ).scalar_one()
        row.expires_at = datetime.now(UTC) - timedelta(days=1)
        session.add(row)
        await session.commit()

        before = resolver.requests_made
        result = await resolver.resolve("Anthropic")
        assert resolver.requests_made > before
        assert result.resolved is True
    finally:
        await resolver.aclose()


@requires_db
async def test_an_empty_board_still_counts_as_resolved(
    session: AsyncSession, settings: Settings
) -> None:
    """A company with no open roles today still has an ATS. That is the answer."""

    class EmptyBoard(httpx.AsyncBaseTransport):
        async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
            if "greenhouse" in (request.url.host or ""):
                return httpx.Response(
                    200,
                    headers={"content-type": "application/json"},
                    content=b'{"jobs": [], "meta": {"total": 0}}',
                    request=request,
                )
            return httpx.Response(404, request=request)

    resolver = AtsResolver(session, settings=settings, transport=EmptyBoard())
    try:
        result = await resolver.resolve("Quiet Company")
    finally:
        await resolver.aclose()

    assert result.resolved is True
    assert result.vendor is AtsVendor.GREENHOUSE


@requires_db
async def test_targets_for_vendor_reads_back_what_was_resolved(
    session: AsyncSession, settings: Settings, lenient_transport: ReplayTransport
) -> None:
    resolver = AtsResolver(session, settings=settings, transport=lenient_transport)
    try:
        await resolver.resolve("Anthropic", domain="anthropic.com")
        await resolver.resolve("Databricks", domain="databricks.com")
        await resolver.resolve("Ramp", domain="ramp.com")
        await session.commit()

        greenhouse = await resolver.targets_for_vendor(AtsVendor.GREENHOUSE)
        assert {t[1] for t in greenhouse} == {"anthropic", "databricks"}
        ashby = await resolver.targets_for_vendor(AtsVendor.ASHBY)
        assert [t[1] for t in ashby] == ["ramp"]
    finally:
        await resolver.aclose()


@requires_db
async def test_an_empty_company_name_is_not_probed(
    session: AsyncSession, settings: Settings, lenient_transport: ReplayTransport
) -> None:
    resolver = AtsResolver(session, settings=settings, transport=lenient_transport)
    try:
        result = await resolver.resolve("   ")
    finally:
        await resolver.aclose()
    assert result.resolved is False
    assert resolver.requests_made == 0


@pytest.mark.parametrize("probe", PROBES, ids=lambda p: p.vendor.value)
def test_every_probe_recognises_its_own_board_shape_and_rejects_the_others(probe) -> None:  # type: ignore[no-untyped-def]
    """A probe that accepts any 200 resolves every company to the first ATS tried."""
    shapes = {
        AtsVendor.GREENHOUSE: {"jobs": []},
        AtsVendor.LEVER: [],
        AtsVendor.ASHBY: {"apiVersion": "1", "jobs": []},
        AtsVendor.WORKABLE: {"name": "Example", "jobs": []},
        AtsVendor.SMARTRECRUITERS: {"content": [], "totalFound": 0},
        AtsVendor.RECRUITEE: {"offers": []},
    }
    assert probe.looks_like_a_board(shapes[probe.vendor]) is True
    for html_ish in ({"error": "not found"}, "a string", 42, None, {}):
        assert probe.looks_like_a_board(html_ish) is False
