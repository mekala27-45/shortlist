"""One fixture test per aggregator adapter, plus the YC company list."""

from __future__ import annotations

from shortlist.adapters.aggregators import (
    AdzunaAdapter,
    ArbeitnowAdapter,
    HimalayasAdapter,
    HnHiringAdapter,
    JSearchAdapter,
    RemoteOkAdapter,
    RemotiveAdapter,
    UsaJobsAdapter,
)
from shortlist.adapters.startup import YCombinatorCompanyAdapter, companies_to_resolver_input
from shortlist.schema.enums import SourceConfidence
from shortlist.settings import Settings
from shortlist.testing import ReplayTransport


async def test_remotive_reads_both_categories(
    settings: Settings, transport: ReplayTransport
) -> None:
    result = await RemotiveAdapter(settings=settings, transport=transport).fetch()
    assert len(result.postings) == 4
    posting = next(p for p in result.postings if p.company == "Anthropic")
    assert posting.is_remote_hint is True
    assert posting.extra["salary_text"] == "$180,000 - $240,000"


async def test_remoteok_skips_the_legal_notice_by_shape_not_by_index(
    settings: Settings, transport: ReplayTransport
) -> None:
    """Element zero is a legal notice today. Identify it by shape, not position."""
    result = await RemoteOkAdapter(settings=settings, transport=transport).fetch()
    assert len(result.postings) == 3
    assert all(p.title for p in result.postings)
    assert not any("legal" in (p.title or "").casefold() for p in result.postings)


async def test_remoteok_hourly_rate_is_not_stored_as_an_annual_salary(
    settings: Settings, transport: ReplayTransport
) -> None:
    """A source reporting 45 as salary_min for a yearly role means an hourly rate.

    Storing that as posted compensation poisons every analytics query that
    groups by whether salary was posted.
    """
    from shortlist.normalize.posting import normalize_posting

    result = await RemoteOkAdapter(settings=settings, transport=transport).fetch()
    raw = next(p for p in result.postings if p.company == "Arcturus Labs")
    assert raw.salary_min == 45

    posting = normalize_posting(raw)
    assert posting.salary.is_posted is False


async def test_arbeitnow_follows_its_cursor(settings: Settings, transport: ReplayTransport) -> None:
    result = await ArbeitnowAdapter(settings=settings, transport=transport).fetch()
    assert len(result.postings) == 2
    assert {p.company for p in result.postings} == {"Zalando", "Astronomer"}


async def test_himalayas_pages_until_short(settings: Settings, transport: ReplayTransport) -> None:
    result = await HimalayasAdapter(settings=settings, transport=transport).fetch()
    assert len(result.postings) == 2
    posting = next(p for p in result.postings if p.company == "Monte Carlo")
    assert posting.salary_min == 170000
    # The apply link is the employer's own board, which is what dedupe needs.
    assert "greenhouse.io" in posting.apply_url


async def test_hn_hiring_parses_the_header_line_and_ignores_discussion(
    settings: Settings, transport: ReplayTransport
) -> None:
    result = await HnHiringAdapter(settings=settings, transport=transport).fetch()
    assert len(result.postings) == 2, "the meta comment is not a job ad"
    companies = {p.company for p in result.postings}
    assert companies == {"Tecton", "Harbor Analytics"}
    assert all(p.source_confidence is SourceConfidence.PARTIAL for p in result.postings)
    tecton = next(p for p in result.postings if p.company == "Tecton")
    assert tecton.apply_url.startswith("https://tecton.ai")


async def test_ycombinator_filters_by_tag_status_and_size(
    settings: Settings, transport: ReplayTransport
) -> None:
    adapter = YCombinatorCompanyAdapter(settings=settings, transport=transport)
    companies = await adapter.companies()

    names = {c.name for c in companies}
    assert names == {"Chalk", "Arcturus Labs"}, (
        "a three person consumer company has no ATS board and an inactive company "
        "has no open roles; resolving either is wasted requests"
    )
    resolver_input = companies_to_resolver_input(companies)
    assert ("Chalk", "chalk.ai", "https://chalk.ai/careers") in resolver_input


async def test_adzuna_disables_itself_without_credentials(settings: Settings) -> None:
    result = await AdzunaAdapter(settings=settings).fetch()
    assert result.disabled_reason is not None
    assert "SHORTLIST_ADZUNA_APP_ID" in result.disabled_reason
    assert result.postings == []


async def test_jsearch_disables_itself_without_credentials(settings: Settings) -> None:
    result = await JSearchAdapter(settings=settings).fetch()
    assert result.disabled_reason is not None
    assert "SHORTLIST_JSEARCH_RAPIDAPI_KEY" in result.disabled_reason


async def test_usajobs_disables_itself_without_credentials(settings: Settings) -> None:
    result = await UsaJobsAdapter(settings=settings).fetch()
    assert result.disabled_reason is not None
    assert "SHORTLIST_USAJOBS_API_KEY" in result.disabled_reason
