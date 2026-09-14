"""The ingestion run, end to end, against a real Postgres.

These are the tests that catch the failures that only appear when the layers are
assembled: a posting that dedupes correctly in isolation and not against the
database, a closer that fires when it should not, a cache that never hits.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col

from shortlist.adapters.email import GmailAlertAdapter
from shortlist.db.models import (
    AdapterRunRow,
    GmailMessageRow,
    IngestionRunRow,
    JobPostingRow,
    PostingSightingRow,
    RequirementCacheRow,
)
from shortlist.pipeline.ingest import IngestionPipeline, RunReport
from shortlist.pipeline.targets import load_seed_companies, seed_watchlist
from shortlist.resolver import AtsResolver
from shortlist.schema.enums import AdapterOutcome, ApplicationStatus, RunStatus, SourceConfidence
from shortlist.settings import Settings
from shortlist.testing import ReplayTransport, load_messages, load_routes
from tests.conftest import requires_db


async def _prepare(session: AsyncSession, settings: Settings, transport: ReplayTransport) -> None:
    """Seed the watchlist and resolve boards, as 'shortlist seed' and 'resolve-ats' do."""
    companies = load_seed_companies(Path(settings.config_dir) / "companies.yaml")
    await seed_watchlist(session, companies)
    resolver = AtsResolver(session, settings=settings, transport=transport)
    try:
        for company in companies:
            await resolver.resolve(
                company.name, domain=company.domain, careers_url=company.careers_url
            )
    finally:
        await resolver.aclose()
    await session.commit()


async def _run(
    session: AsyncSession,
    settings: Settings,
    transport: ReplayTransport,
    fixture_dir: Path,
    *,
    trigger: str = "test",
) -> RunReport:
    pipeline = IngestionPipeline(session, settings=settings, transport=transport)
    adapters = [a for a in await pipeline.build_adapters() if a.name != "email_alerts"]
    adapters.append(
        GmailAlertAdapter(session, settings=settings, messages=load_messages(fixture_dir / "gmail"))
    )
    pipeline._adapters = adapters
    report = await pipeline.run(trigger=trigger)
    await session.commit()
    return report


@requires_db
async def test_a_full_run_produces_postings_scores_and_a_run_record(
    session: AsyncSession, settings: Settings, lenient_transport: ReplayTransport, fixture_dir: Path
) -> None:
    await _prepare(session, settings, lenient_transport)
    report = await _run(session, settings, lenient_transport, fixture_dir)

    assert report.status in {RunStatus.SUCCEEDED, RunStatus.PARTIAL}
    assert report.raw_postings > 30
    assert report.unique_postings < report.raw_postings, "nothing deduplicated"
    assert report.scored > 0
    assert report.filtered > 0, "the fixtures include postings every filter should reject"

    rows = (await session.execute(select(JobPostingRow))).scalars().all()
    assert len(rows) == report.unique_postings
    scored = [r for r in rows if r.score_total is not None]
    assert all(r.score_total is not None and 0 <= r.score_total <= 100 for r in scored)
    assert all(r.status == ApplicationStatus.SCORED.value for r in scored)

    runs = (await session.execute(select(IngestionRunRow))).scalars().all()
    assert len(runs) == 1
    assert runs[0].scored_postings == report.scored


@requires_db
async def test_every_adapter_gets_a_row_including_the_disabled_ones(
    session: AsyncSession, settings: Settings, lenient_transport: ReplayTransport, fixture_dir: Path
) -> None:
    """Zero postings and "no credentials" look identical on a dashboard."""
    await _prepare(session, settings, lenient_transport)
    await _run(session, settings, lenient_transport, fixture_dir)

    rows = (await session.execute(select(AdapterRunRow))).scalars().all()
    by_name = {r.adapter: r for r in rows}
    assert {"greenhouse", "lever", "ashby", "workable", "smartrecruiters", "recruitee"} <= set(
        by_name
    )

    disabled = [r for r in rows if r.outcome == AdapterOutcome.DISABLED.value]
    assert {r.adapter for r in disabled} == {"adzuna", "jsearch", "usajobs"}
    assert all(r.disabled_reason for r in disabled), "a disabled adapter must say why"


@requires_db
async def test_one_requisition_from_three_sources_is_one_row_with_three_sightings(
    session: AsyncSession, settings: Settings, lenient_transport: ReplayTransport, fixture_dir: Path
) -> None:
    await _prepare(session, settings, lenient_transport)
    await _run(session, settings, lenient_transport, fixture_dir)

    row = (
        await session.execute(
            select(JobPostingRow).where(
                col(JobPostingRow.company) == "anthropic",
                col(JobPostingRow.title) == "Machine Learning Platform Engineer",
            )
        )
    ).scalar_one()
    sightings = (
        (
            await session.execute(
                select(PostingSightingRow).where(col(PostingSightingRow.job_id) == row.id)
            )
        )
        .scalars()
        .all()
    )
    assert {s.adapter for s in sightings} == {"greenhouse", "remotive", "email_alerts"}
    # The full Greenhouse description survives the partial alert email.
    assert row.source_confidence == SourceConfidence.FULL.value
    assert "Delta Lake" in row.description_raw
    assert "greenhouse.io" in row.source_url


@requires_db
async def test_a_second_run_merges_rather_than_duplicating(
    session: AsyncSession, settings: Settings, lenient_transport: ReplayTransport, fixture_dir: Path
) -> None:
    await _prepare(session, settings, lenient_transport)
    first = await _run(session, settings, lenient_transport, fixture_dir, trigger="first")
    count_after_first = len((await session.execute(select(JobPostingRow))).scalars().all())

    second = await _run(session, settings, lenient_transport, fixture_dir, trigger="second")
    count_after_second = len((await session.execute(select(JobPostingRow))).scalars().all())

    assert count_after_second == count_after_first
    assert second.new_postings == 0
    assert second.merged_postings > 0
    assert second.closed_postings == 0, "nothing disappeared, so nothing closes"
    assert first.unique_postings >= second.unique_postings


@requires_db
async def test_extraction_is_cached_so_a_second_run_parses_nothing_again(
    session: AsyncSession, settings: Settings, lenient_transport: ReplayTransport, fixture_dir: Path
) -> None:
    await _prepare(session, settings, lenient_transport)
    first = await _run(session, settings, lenient_transport, fixture_dir, trigger="first")
    assert first.extraction["performed"] > 0

    cached_rows = (await session.execute(select(RequirementCacheRow))).scalars().all()
    assert len(cached_rows) == first.extraction["performed"]
    assert all(r.method == "vocabulary" for r in cached_rows), (
        "every cached row records which extractor produced it"
    )

    second = await _run(session, settings, lenient_transport, fixture_dir, trigger="second")
    assert second.extraction["performed"] == 0


@requires_db
async def test_alert_emails_are_processed_once(
    session: AsyncSession, settings: Settings, lenient_transport: ReplayTransport, fixture_dir: Path
) -> None:
    await _prepare(session, settings, lenient_transport)
    await _run(session, settings, lenient_transport, fixture_dir, trigger="first")

    rows = (await session.execute(select(GmailMessageRow))).scalars().all()
    assert len(rows) == 8
    assert sum(r.postings_extracted for r in rows) == 11
    unknown = next(r for r in rows if r.parser is None)
    assert "no parser" in (unknown.parse_error or "")


@requires_db
async def test_a_posting_closes_only_after_two_consecutive_absences(
    session: AsyncSession, settings: Settings, fixture_dir: Path
) -> None:
    """The whole point of tracking per adapter outcomes lives here."""
    full = ReplayTransport(load_routes(fixture_dir), strict=False)
    await _prepare(session, settings, full)
    await _run(session, settings, full, fixture_dir, trigger="r1")

    before = len(
        (await session.execute(select(JobPostingRow).where(col(JobPostingRow.closed_at).is_(None))))
        .scalars()
        .all()
    )

    # The Anthropic board empties. Everything else is unchanged.
    table = load_routes(fixture_dir)
    import re as _re

    for route in table.routes:
        if route.pattern.pattern.startswith(
            "^https://boards-api\\.greenhouse\\.io/v1/boards/anthropic"
        ):
            route.file = None
            route.body = '{"jobs": [], "meta": {"total": 0}}'
    emptied = ReplayTransport(table, strict=False)
    assert _re.search("anthropic", table.routes[0].pattern.pattern)

    second = await _run(session, settings, emptied, fixture_dir, trigger="r2")
    assert second.closed_postings == 0, "one absence is not evidence of a closure"

    third = await _run(session, settings, emptied, fixture_dir, trigger="r3")
    assert third.closed_postings > 0

    closed = (
        (
            await session.execute(
                select(JobPostingRow).where(col(JobPostingRow.closed_at).is_not(None))
            )
        )
        .scalars()
        .all()
    )
    assert all(c.company == "anthropic" for c in closed)
    assert all(c.status == ApplicationStatus.CLOSED.value for c in closed)
    # The one Anthropic posting other sources still carry stays open.
    assert not any(c.title == "Machine Learning Platform Engineer" for c in closed)
    assert before > len(closed)


@requires_db
async def test_a_failing_adapter_never_closes_the_postings_it_owns(
    session: AsyncSession, settings: Settings, fixture_dir: Path
) -> None:
    """An adapter that fell over has said nothing about whether its jobs exist."""
    good = ReplayTransport(load_routes(fixture_dir), strict=False)
    await _prepare(session, settings, good)
    await _run(session, settings, good, fixture_dir, trigger="r1")

    class Broken(httpx.AsyncBaseTransport):
        """Greenhouse times out; everything else behaves."""

        def __init__(self, inner: ReplayTransport) -> None:
            self.inner = inner

        async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
            if "greenhouse.io" in (request.url.host or ""):
                raise httpx.ConnectTimeout("simulated outage", request=request)
            return await self.inner.handle_async_request(request)

    broken = Broken(ReplayTransport(load_routes(fixture_dir), strict=False))
    for _ in range(3):
        report = await _run(session, settings, broken, fixture_dir, trigger="outage")  # type: ignore[arg-type]
        assert report.closed_postings == 0

    still_open = (
        (
            await session.execute(
                select(JobPostingRow).where(
                    col(JobPostingRow.company) == "anthropic",
                    col(JobPostingRow.closed_at).is_(None),
                )
            )
        )
        .scalars()
        .all()
    )
    assert still_open, "a Greenhouse outage closed every Anthropic posting"


@requires_db
async def test_agency_reposts_are_flagged_and_never_deleted(
    session: AsyncSession, settings: Settings, lenient_transport: ReplayTransport, fixture_dir: Path
) -> None:
    await _prepare(session, settings, lenient_transport)
    report = await _run(session, settings, lenient_transport, fixture_dir)
    assert report.agency_flagged > 0

    flagged = (
        (
            await session.execute(
                select(JobPostingRow).where(col(JobPostingRow.is_agency_repost).is_(True))
            )
        )
        .scalars()
        .all()
    )
    assert flagged
    assert all(f.score is not None or f.filtered for f in flagged), (
        "a flagged repost is still stored and still scored; it is hidden, not dropped"
    )
    repost = next((f for f in flagged if f.agency_repost_of is not None), None)
    assert repost is not None, "the copied description should link back to its original"
    assert repost.agency_similarity and repost.agency_similarity >= 0.7


@requires_db
async def test_every_rejection_records_the_rule_that_caused_it(
    session: AsyncSession, settings: Settings, lenient_transport: ReplayTransport, fixture_dir: Path
) -> None:
    """Nothing disappears silently. "Why did this never reach me" is one query."""
    await _prepare(session, settings, lenient_transport)
    report = await _run(session, settings, lenient_transport, fixture_dir)

    filtered = (
        (await session.execute(select(JobPostingRow).where(col(JobPostingRow.filtered).is_(True))))
        .scalars()
        .all()
    )
    assert len(filtered) == report.filtered
    for row in filtered:
        assert row.filter_rule, f"{row.title} was filtered with no rule recorded"
        assert row.filter_reason
        assert row.score is None
    assert set(report.rejections_by_rule) == {r.filter_rule for r in filtered}


@requires_db
async def test_partial_postings_are_enriched_or_held_at_tier_c(
    session: AsyncSession, settings: Settings, lenient_transport: ReplayTransport, fixture_dir: Path
) -> None:
    await _prepare(session, settings, lenient_transport)
    report = await _run(session, settings, lenient_transport, fixture_dir)

    assert report.enrichment["considered"] > 0
    assert report.enrichment["via_ats"] >= 1, "the HN Tecton posting matches the Workable board"

    still_partial = (
        (
            await session.execute(
                select(JobPostingRow).where(
                    col(JobPostingRow.source_confidence) == SourceConfidence.PARTIAL.value,
                    col(JobPostingRow.score_band).is_not(None),
                )
            )
        )
        .scalars()
        .all()
    )
    assert still_partial
    assert all(r.score_band in {"tier_c", "archive"} for r in still_partial), (
        "nothing is prepared from a truncated description"
    )


@requires_db
async def test_nothing_in_a_run_ever_requests_a_forbidden_host(
    session: AsyncSession, settings: Settings, lenient_transport: ReplayTransport, fixture_dir: Path
) -> None:
    """The alert emails carry LinkedIn and Indeed URLs. Nothing fetches them."""
    await _prepare(session, settings, lenient_transport)
    await _run(session, settings, lenient_transport, fixture_dir)

    lenient_transport.assert_no_requests_to(
        [
            "linkedin.com",
            "indeed.com",
            "wellfound.com",
            "glassdoor.com",
            "dice.com",
            "builtin.com",
            "ziprecruiter.com",
        ]
    )
    stored = (
        (
            await session.execute(
                select(col(JobPostingRow.source_url)).where(
                    col(JobPostingRow.source_url).like("%linkedin.com%")
                )
            )
        )
        .scalars()
        .all()
    )
    assert stored, "the URLs are stored for the user to open by hand"


@requires_db
async def test_the_run_report_names_every_source_refusal(
    session: AsyncSession, settings: Settings, lenient_transport: ReplayTransport, fixture_dir: Path
) -> None:
    await _prepare(session, settings, lenient_transport)
    report = await _run(session, settings, lenient_transport, fixture_dir)

    kinds = {r["kind"] for r in report.source_refusals}
    assert "unknown_sender" in kinds, "a sender with no parser must be reported"
    assert all(r["adapter"] and r["message"] for r in report.source_refusals)


@requires_db
async def test_a_run_with_every_adapter_failing_is_reported_as_failed(
    session: AsyncSession, settings: Settings, fixture_dir: Path
) -> None:
    class AllBroken(httpx.AsyncBaseTransport):
        async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("everything is down", request=request)

    pipeline = IngestionPipeline(session, settings=settings, transport=AllBroken())
    adapters = [a for a in await pipeline.build_adapters() if a.name != "email_alerts"]
    pipeline._adapters = adapters
    report = await pipeline.run(trigger="outage")
    await session.commit()

    assert report.status is RunStatus.FAILED
    assert report.closed_postings == 0
    assert report.raw_postings == 0
    # Nothing that ran may claim to have enumerated its listing during an outage.
    ran = [a for a in report.adapters if a["outcome"] != AdapterOutcome.DISABLED.value]
    assert ran
    assert all(a["outcome"] == AdapterOutcome.FAILED.value for a in ran)


def test_the_report_is_json_serializable() -> None:
    """The cron writes it to a file and CI reads it."""
    from datetime import UTC, datetime

    from shortlist.cli import _report_json

    report = RunReport(run_id="abc", started_at=datetime.now(UTC))
    report.finished_at = datetime.now(UTC)
    payload: Any = _report_json(report)
    assert '"run_id": "abc"' in payload
