"""One fixture test per direct ATS adapter.

When a source changes its shape, exactly one of these fails and its name says
which source. That is the whole reason each adapter is its own class with its
own fixture rather than a shared parser with a vendor switch.
"""

from __future__ import annotations

import pytest

from shortlist.adapters.ats import (
    AshbyAdapter,
    AtsTarget,
    GreenhouseAdapter,
    LeverAdapter,
    RecruiteeAdapter,
    SmartRecruitersAdapter,
    WorkableAdapter,
)
from shortlist.schema.enums import SourceConfidence, SourceTier
from shortlist.settings import Settings
from shortlist.testing import ReplayTransport


async def test_greenhouse_parses_its_board(settings: Settings, transport: ReplayTransport) -> None:
    adapter = GreenhouseAdapter(
        [AtsTarget("Anthropic", "anthropic", "anthropic.com")],
        settings=settings,
        transport=transport,
    )
    result = await adapter.fetch()

    titles = {p.title for p in result.postings}
    assert "Machine Learning Platform Engineer" in titles
    assert len(result.postings) == 4, "the record with no apply URL must be skipped, not kept"

    posting = next(p for p in result.postings if p.title == "Machine Learning Platform Engineer")
    assert posting.company == "Anthropic"
    assert posting.company_domain == "anthropic.com"
    assert posting.source_tier is SourceTier.ATS
    assert posting.source_confidence is SourceConfidence.FULL
    assert posting.is_remote_hint is True
    assert posting.employment_type_raw == "Full-time"
    assert posting.posted_at is not None
    assert "Delta Lake" in posting.description_raw
    assert posting.extra["requisition_id"] == "R-3011"


async def test_greenhouse_records_the_broken_record_rather_than_dropping_it_silently(
    settings: Settings, transport: ReplayTransport
) -> None:
    adapter = GreenhouseAdapter(
        [AtsTarget("Anthropic", "anthropic")], settings=settings, transport=transport
    )
    result = await adapter.fetch()
    kinds = {e.kind for e in result.errors}
    assert "incomplete_posting" in kinds
    assert result.succeeded, "one malformed record must not fail the adapter"


async def test_greenhouse_missing_board_is_an_absence_not_a_failure(
    settings: Settings, transport: ReplayTransport
) -> None:
    adapter = GreenhouseAdapter(
        [AtsTarget("Nobody", "nobody-at-all")], settings=settings, transport=transport
    )
    result = await adapter.fetch()
    assert result.postings == []
    assert result.succeeded
    assert [e.kind for e in result.errors] == ["absent"]


async def test_lever_joins_every_description_section(
    settings: Settings, transport: ReplayTransport
) -> None:
    adapter = LeverAdapter(
        [AtsTarget("Scale AI", "scale", "scale.com")], settings=settings, transport=transport
    )
    result = await adapter.fetch()

    assert len(result.postings) == 3
    posting = next(p for p in result.postings if "Pricing" in p.title)
    assert posting.employment_type_raw == "Full-time"
    assert posting.is_remote_hint is True
    # The requirements live in the lists section. Losing it would make skill
    # coverage meaningless on every Lever board.
    assert "What you will need" in posting.description_raw
    assert "MLflow" in posting.description_raw
    assert posting.extra["all_locations"] == ["Remote - US", "San Francisco"]


async def test_lever_html_signin_page_under_a_200_is_rejected(
    settings: Settings, transport: ReplayTransport
) -> None:
    """An API that has started requiring auth often answers 200 with a login page.

    Reading that as an empty board would make the source look healthy while
    returning nothing, which is the worst failure a pipeline can have.
    """
    adapter = LeverAdapter(
        [AtsTarget("Signin Wall", "signin-wall")], settings=settings, transport=transport
    )
    result = await adapter.fetch()
    assert result.postings == []
    assert any(e.kind == "unexpected_content_type" for e in result.errors)


async def test_ashby_skips_unlisted_drafts_and_reads_only_salary_compensation(
    settings: Settings, transport: ReplayTransport
) -> None:
    adapter = AshbyAdapter(
        [AtsTarget("Ramp", "ramp", "ramp.com")], settings=settings, transport=transport
    )
    result = await adapter.fetch()

    assert len(result.postings) == 1, "an unlisted draft is not applyable"
    posting = result.postings[0]
    assert posting.salary_min == 200000
    assert posting.salary_max == 250000
    assert posting.salary_currency == "USD"
    assert posting.salary_period_raw == "1 YEAR"
    assert posting.extra["secondary_locations"] == ["Remote - US"]


async def test_workable_joins_description_requirements_and_benefits(
    settings: Settings, transport: ReplayTransport
) -> None:
    adapter = WorkableAdapter(
        [AtsTarget("Tecton", "tecton", "tecton.ai")], settings=settings, transport=transport
    )
    result = await adapter.fetch()

    assert len(result.postings) == 1
    posting = result.postings[0]
    assert posting.company == "Tecton"
    assert posting.is_remote_hint is True
    assert "Terraform" in posting.description_raw
    assert "4+ years" in posting.description_raw, "the requirements block must be joined in"
    assert "Fully remote" in posting.description_raw, "the benefits block must be joined in"


async def test_smartrecruiters_fetches_detail_for_each_posting(
    settings: Settings, transport: ReplayTransport
) -> None:
    adapter = SmartRecruitersAdapter(
        [AtsTarget("Verizon", "verizon", "verizon.com")], settings=settings, transport=transport
    )
    result = await adapter.fetch()

    assert len(result.postings) == 2
    network = next(p for p in result.postings if "Network" in p.title)
    assert network.extra["detail_fetched"] is True
    assert "PySpark" in network.description_raw
    assert network.location_raw == "Basking Ridge, NJ, us"
    assert network.apply_url == "https://jobs.smartrecruiters.com/verizon/744000012345678"


async def test_recruitee_reads_offers(settings: Settings, transport: ReplayTransport) -> None:
    adapter = RecruiteeAdapter(
        [AtsTarget("Chalk", "chalk", "chalk.ai")], settings=settings, transport=transport
    )
    result = await adapter.fetch()

    assert len(result.postings) == 1
    posting = result.postings[0]
    assert posting.is_remote_hint is True
    assert "Kubernetes" in posting.description_raw
    assert posting.apply_url.endswith("/c/new")


@pytest.mark.parametrize(
    "adapter_class",
    [
        GreenhouseAdapter,
        LeverAdapter,
        AshbyAdapter,
        WorkableAdapter,
        SmartRecruitersAdapter,
        RecruiteeAdapter,
    ],
)
async def test_ats_adapter_with_no_targets_disables_itself_with_a_reason(
    adapter_class: type, settings: Settings
) -> None:
    """A source with nothing to pull must say so, not report zero postings.

    Zero postings and "no board tokens configured" look identical on a
    dashboard and mean completely different things.
    """
    result = await adapter_class([], settings=settings).fetch()
    assert result.disabled_reason is not None
    assert "config/companies.yaml" in result.disabled_reason


async def test_a_board_that_is_gone_is_not_the_same_as_a_board_we_could_not_reach(
    settings: Settings, transport: ReplayTransport
) -> None:
    """The distinction the closer depends on.

    A 404 says the board was taken down, which is real information about its
    postings. A timeout says nothing at all, and a run that learned nothing
    must not be allowed to close anything.
    """
    import httpx

    absent = await GreenhouseAdapter(
        [AtsTarget("Nobody", "nobody-at-all")], settings=settings, transport=transport
    ).fetch()
    assert absent.succeeded is True
    assert absent.enumerated_fully is True
    assert absent.targets_failed == 0

    class Down(httpx.AsyncBaseTransport):
        async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectTimeout("down", request=request)

    unreachable = await GreenhouseAdapter(
        [AtsTarget("Anthropic", "anthropic")], settings=settings, transport=Down()
    ).fetch()
    assert unreachable.succeeded is False
    assert unreachable.enumerated_fully is False
    assert unreachable.targets_failed == unreachable.targets_attempted == 1
