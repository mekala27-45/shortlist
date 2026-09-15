"""The digest and the fill pipeline's selection rules.

Alerting in a system that cannot send mail is an artifact rather than a
notification, so what gets tested is what goes in it and in what order.
Deadlines lead, because they are the only thing on the page that stops being
actionable if it is read a day late.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col

from shortlist.db.models import (
    ApplicationEventRow,
    FollowUpDraftRow,
    InboundMessageRow,
    JobPostingRow,
)
from shortlist.pipeline.digest import build_digest, write_digest
from shortlist.schema.enums import ApplicationStatus, ScoreBand
from shortlist.settings import Settings
from shortlist.testing import ReplayTransport
from tests.conftest import requires_db
from tests.test_pipeline import _prepare as seed_watchlist_and_boards
from tests.test_pipeline import _run as run_ingestion

NOW = datetime(2026, 9, 14, 12, tzinfo=UTC)


@requires_db
async def test_a_new_tier_a_posting_reaches_the_digest(
    session: AsyncSession,
    settings: Settings,
    lenient_transport: ReplayTransport,
    fixture_dir: Path,
) -> None:
    await seed_watchlist_and_boards(session, settings, lenient_transport)
    await run_ingestion(session, settings, lenient_transport, fixture_dir)

    digest = await build_digest(session, window_hours=24 * 365, now=NOW)

    assert digest.new_tier_a
    for item in digest.new_tier_a:
        assert item["score"] >= 80
    assert "New tier A postings" in digest.as_markdown()


@requires_db
async def test_an_agency_repost_never_reaches_the_digest(
    session: AsyncSession,
    settings: Settings,
    lenient_transport: ReplayTransport,
    fixture_dir: Path,
) -> None:
    """A staffing firm's copy scores like the real thing, because it is the
    same description. Putting one at the top of a daily digest is how it gets
    applied to."""
    await seed_watchlist_and_boards(session, settings, lenient_transport)
    await run_ingestion(session, settings, lenient_transport, fixture_dir)

    flagged = (
        (
            await session.execute(
                select(JobPostingRow).where(col(JobPostingRow.is_agency_repost).is_(True))
            )
        )
        .scalars()
        .all()
    )
    assert flagged, "the fixtures include agency reposts"
    for row in flagged:
        row.score_band = ScoreBand.TIER_A.value
        row.score_total = 95.0
        session.add(row)
    await session.commit()

    digest = await build_digest(session, window_hours=24 * 365, now=NOW)
    reported = {item["job_id"] for item in digest.new_tier_a}
    assert not (reported & {str(row.id) for row in flagged})


@requires_db
async def test_deadlines_lead_the_digest(
    session: AsyncSession,
    settings: Settings,
    lenient_transport: ReplayTransport,
    fixture_dir: Path,
) -> None:
    await seed_watchlist_and_boards(session, settings, lenient_transport)
    await run_ingestion(session, settings, lenient_transport, fixture_dir)
    job = (await session.execute(select(JobPostingRow).limit(1))).scalars().one()
    job.status = ApplicationStatus.ASSESSMENT.value
    session.add(job)
    session.add(
        InboundMessageRow(
            message_id="assess-1",
            sender="careers@example.com",
            sender_domain="example.com",
            subject="Technical assessment",
            snippet="Complete it within 48 hours.",
            classification="assessment_request",
            classification_confidence=1.0,
            classification_reason="matched HackerRank",
            job_id=job.id,
            assessment_platform="HackerRank",
            assessment_deadline=NOW + timedelta(days=2),
            received_at=NOW,
        )
    )
    await session.commit()

    digest = await build_digest(session, window_hours=24, now=NOW)
    markdown = digest.as_markdown()

    assert digest.assessment_deadlines
    assert digest.assessment_deadlines[0]["platform"] == "HackerRank"
    assert markdown.index("Assessments due") < markdown.find("New tier A")


@requires_db
async def test_a_quiet_day_says_so_rather_than_going_out_empty(
    session: AsyncSession, settings: Settings
) -> None:
    digest = await build_digest(session, window_hours=1, now=NOW)
    assert digest.is_empty
    assert "That is a normal day" in digest.as_markdown()


@requires_db
async def test_the_digest_is_written_in_both_forms(
    session: AsyncSession, settings: Settings, tmp_path: Path
) -> None:
    """Markdown for a person, JSON for anything reading it later.

    Both are uploaded by the ingestion workflow, which is how a digest reaches
    the user in a system with no way to send anything.
    """
    digest = await build_digest(session, window_hours=24, now=NOW)
    markdown, payload = write_digest(digest, tmp_path)

    assert markdown.exists() and payload.exists()
    assert markdown.read_text(encoding="utf-8").startswith("# shortlist digest")
    assert '"empty":' in payload.read_text(encoding="utf-8")


@requires_db
async def test_a_follow_up_waiting_is_listed_with_how_long_it_has_been(
    session: AsyncSession,
    settings: Settings,
    lenient_transport: ReplayTransport,
    fixture_dir: Path,
) -> None:
    await seed_watchlist_and_boards(session, settings, lenient_transport)
    await run_ingestion(session, settings, lenient_transport, fixture_dir)
    job = (await session.execute(select(JobPostingRow).limit(1))).scalars().one()
    session.add(
        FollowUpDraftRow(
            job_id=job.id,
            subject="Following up",
            body="Hello,\n\nA note.\n",
            days_since_submitted=13,
        )
    )
    await session.commit()

    digest = await build_digest(session, window_hours=24, now=NOW)
    assert digest.follow_ups_waiting
    assert digest.follow_ups_waiting[0]["days_since_submitted"] == 13
    assert "Drafted, not sent" in digest.as_markdown()


@requires_db
async def test_an_application_that_has_gone_quiet_is_surfaced(
    session: AsyncSession,
    settings: Settings,
    lenient_transport: ReplayTransport,
    fixture_dir: Path,
) -> None:
    await seed_watchlist_and_boards(session, settings, lenient_transport)
    await run_ingestion(session, settings, lenient_transport, fixture_dir)
    job = (await session.execute(select(JobPostingRow).limit(1))).scalars().one()
    job.status = ApplicationStatus.SUBMITTED.value
    job.updated_at = NOW - timedelta(days=20)
    session.add(job)
    session.add(
        ApplicationEventRow(
            job_id=job.id,
            kind="submitted_by_user",
            from_status="prepared",
            to_status="submitted",
            summary="submitted by hand",
            detail={},
            source_ref=f"submitted:{job.id}",
            source="dashboard",
            occurred_at=NOW - timedelta(days=20),
        )
    )
    await session.commit()

    digest = await build_digest(session, window_hours=24, now=NOW)
    assert digest.stale_applications
    assert digest.stale_applications[0]["days_since"] >= 14
