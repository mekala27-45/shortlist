"""The prepare step, end to end, against a real Postgres.

The layer tests above this one prove that a resume renders and that an answer
sheet refuses to guess. What only shows up when it is assembled is the selection
of what to prepare at all, and that is where the rules with consequences live:
the daily cap, the band floor, and the agency exclusion.

The agency one is the easiest to get wrong and the most expensive. A staffing
firm's repost of someone else's requisition scores exactly like the real thing,
because it is the same job description. Preparing it puts a tailored resume into
a pipeline the employer never sees, and the user would have no way to tell from
the dashboard that it happened.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col

from shortlist.db.models import JobPostingRow, PreparedApplicationRow
from shortlist.pipeline.prepare import PREPARABLE_BANDS, PreparationService
from shortlist.schema.enums import ApplicationStatus, ScoreBand
from shortlist.settings import Settings
from shortlist.tailor.pdf import find_soffice
from shortlist.testing import ReplayTransport
from tests.conftest import requires_db
from tests.test_pipeline import _prepare as seed_watchlist_and_boards
from tests.test_pipeline import _run as run_ingestion

needs_libreoffice = pytest.mark.skipif(
    find_soffice() is None, reason="LibreOffice is required to produce a PDF"
)


async def _ingest(
    session: AsyncSession, settings: Settings, transport: ReplayTransport, fixture_dir: Path
) -> None:
    await seed_watchlist_and_boards(session, settings, transport)
    await run_ingestion(session, settings, transport, fixture_dir)


@requires_db
@needs_libreoffice
async def test_a_prepared_batch_writes_artifacts_and_a_row_per_posting(
    session: AsyncSession,
    settings: Settings,
    lenient_transport: ReplayTransport,
    fixture_dir: Path,
) -> None:
    await _ingest(session, settings, lenient_transport, fixture_dir)

    service = PreparationService(session, settings=settings)
    report = await service.prepare_batch(limit=4)

    assert report.prepared, "nothing reached the prepared batch"
    assert not report.skipped, [s.reason for s in report.skipped]

    for item in report.prepared:
        assert item.resume.pdf_path.exists()
        assert item.resume.docx_path.exists()
        assert item.letter_path.exists()
        assert item.resume.page_count <= 2
        assert item.resume.validation.ok, item.resume.validation.failure_report()

        sheet = json.loads((item.resume.pdf_path.parent / "answer_sheet.json").read_text())
        assert sheet["posting_id"] == str(item.posting.id)
        diff = json.loads((item.resume.pdf_path.parent / "tailoring_diff.json").read_text())
        assert diff["summary_variant"] == item.resume.selection.summary.variant_id

    rows = (await session.execute(select(PreparedApplicationRow))).scalars().all()
    assert len(rows) == len(report.prepared)
    for row in rows:
        assert row.bullets_selected
        assert row.tailoring_diff["roles"]
        assert row.cover_letter["text"]
        assert row.letter_needs_review is True


@requires_db
@needs_libreoffice
async def test_preparing_moves_a_posting_to_the_prepared_state(
    session: AsyncSession,
    settings: Settings,
    lenient_transport: ReplayTransport,
    fixture_dir: Path,
) -> None:
    await _ingest(session, settings, lenient_transport, fixture_dir)
    report = await PreparationService(session, settings=settings).prepare_batch(limit=2)

    for item in report.prepared:
        row = await session.get(JobPostingRow, item.posting.id)
        assert row is not None
        assert row.status == ApplicationStatus.PREPARED.value


@requires_db
@needs_libreoffice
async def test_the_daily_cap_cannot_be_exceeded_by_asking_for_more(
    session: AsyncSession,
    settings: Settings,
    lenient_transport: ReplayTransport,
    fixture_dir: Path,
) -> None:
    """The last place the cap could be enforced, and it is enforced here too.

    The settings class already rejects a value above the ceiling at startup, so
    this is belt and braces. It is worth the second check because the argument
    comes from a command line flag and a person in a hurry will try it.
    """
    await _ingest(session, settings, lenient_transport, fixture_dir)
    service = PreparationService(session, settings=settings)
    report = await service.prepare_batch(limit=1000)
    assert len(report.prepared) <= settings.daily_batch_cap


@requires_db
@needs_libreoffice
async def test_nothing_below_tier_b_and_no_agency_repost_is_ever_prepared(
    session: AsyncSession,
    settings: Settings,
    lenient_transport: ReplayTransport,
    fixture_dir: Path,
) -> None:
    await _ingest(session, settings, lenient_transport, fixture_dir)
    service = PreparationService(session, settings=settings)
    report = await service.prepare_batch(limit=settings.daily_batch_cap)

    assert report.prepared
    for item in report.prepared:
        assert item.posting.score is not None
        assert item.posting.score.band in PREPARABLE_BANDS
        assert not item.posting.is_agency_repost
        assert item.posting.closed_at is None
        row = await session.get(JobPostingRow, item.posting.id)
        assert row is not None
        assert row.filtered is False

    flagged = (
        (
            await session.execute(
                select(JobPostingRow).where(col(JobPostingRow.is_agency_repost).is_(True))
            )
        )
        .scalars()
        .all()
    )
    assert flagged, "the fixtures include agency reposts; this test proves nothing without them"
    prepared_ids = {
        row.job_id
        for row in (await session.execute(select(PreparedApplicationRow))).scalars().all()
    }
    assert not (prepared_ids & {row.id for row in flagged})


@requires_db
@needs_libreoffice
async def test_a_second_run_does_not_re_prepare_what_is_already_done(
    session: AsyncSession,
    settings: Settings,
    lenient_transport: ReplayTransport,
    fixture_dir: Path,
) -> None:
    await _ingest(session, settings, lenient_transport, fixture_dir)
    service = PreparationService(session, settings=settings)
    first = await service.prepare_batch(limit=3)
    second = await service.prepare_batch(limit=3)

    assert first.prepared
    first_ids = {item.resume.posting_id for item in first.prepared}
    second_ids = {item.resume.posting_id for item in second.prepared}
    assert not (first_ids & second_ids), "the same posting was prepared twice"

    rows = (await session.execute(select(PreparedApplicationRow))).scalars().all()
    assert len(rows) == len(first.prepared) + len(second.prepared)


@requires_db
@needs_libreoffice
async def test_re_preparing_the_same_posting_replaces_its_row(
    session: AsyncSession,
    settings: Settings,
    lenient_transport: ReplayTransport,
    fixture_dir: Path,
) -> None:
    await _ingest(session, settings, lenient_transport, fixture_dir)
    service = PreparationService(session, settings=settings)
    first = await service.prepare_batch(limit=1, batch_id="one")
    assert first.prepared

    again = await service.prepare_batch(limit=1, batch_id="two", force=True)
    assert again.prepared
    assert again.prepared[0].resume.posting_id == first.prepared[0].resume.posting_id

    rows = (
        (
            await session.execute(
                select(PreparedApplicationRow).where(
                    col(PreparedApplicationRow.job_id) == first.prepared[0].posting.id
                )
            )
        )
        .scalars()
        .all()
    )
    assert len(rows) == 1, "re-preparing must replace the row, not add a second one"
    assert rows[0].batch_id == "two"


@requires_db
@needs_libreoffice
async def test_force_does_not_re_prepare_work_he_has_already_finished(
    session: AsyncSession,
    settings: Settings,
    lenient_transport: ReplayTransport,
    fixture_dir: Path,
) -> None:
    """``--force`` is for rebuilding documents, not for reopening decisions.

    It used to select on band alone, so a re-run rebuilt a resume for every
    application he had already submitted and every job he had already skipped,
    and each one took one of the daily slots away from a job he had not seen.
    """
    await _ingest(session, settings, lenient_transport, fixture_dir)
    service = PreparationService(session, settings=settings)
    first = await service.prepare_batch(limit=3)
    assert len(first.prepared) >= 2

    sent, skipped = first.prepared[0].posting.id, first.prepared[1].posting.id
    for job_id, status in (
        (sent, ApplicationStatus.SUBMITTED),
        (skipped, ApplicationStatus.WITHDRAWN),
    ):
        row = await session.get(JobPostingRow, job_id)
        assert row is not None
        row.status = status.value
        session.add(row)
    await session.commit()

    again = await service.prepare_batch(limit=3, force=True)
    revisited = {item.posting.id for item in again.prepared}
    assert sent not in revisited, "a submitted application was prepared again"
    assert skipped not in revisited, "a skipped job came back into the batch"


@requires_db
@needs_libreoffice
async def test_every_prepared_application_carries_its_open_questions(
    session: AsyncSession,
    settings: Settings,
    lenient_transport: ReplayTransport,
    fixture_dir: Path,
) -> None:
    """Whatever is unanswered in the library, every application says so.

    This is the mechanism that turns "write your why-this-company paragraph
    once" from a good intention into something the dashboard keeps asking for.

    Asserted against the library rather than against a named entry. The version
    of this test that looked for "why_this_company" was testing Ajay's
    approved_answers.yaml, not this code, and it started failing the day he
    approved that answer, which was the file working exactly as intended. Every
    unanswered entry appears and no answered one does, which is the property
    that has to hold whatever he has got around to writing.
    """
    from shortlist.answers.library import load_library

    library = load_library(Path(settings.config_dir) / "approved_answers.yaml")
    expected = {entry.id for entry in library.unanswered}

    await _ingest(session, settings, lenient_transport, fixture_dir)
    report = await PreparationService(session, settings=settings).prepare_batch(limit=2)
    assert report.prepared

    for item in report.prepared:
        asked = {question.split(":", 1)[0] for question in item.open_questions}
        assert asked == expected, "the open questions are not the unanswered entries"


@requires_db
@needs_libreoffice
async def test_the_tier_a_letter_asks_for_more_than_the_tier_b_letter(
    session: AsyncSession,
    settings: Settings,
    lenient_transport: ReplayTransport,
    fixture_dir: Path,
) -> None:
    await _ingest(session, settings, lenient_transport, fixture_dir)
    report = await PreparationService(session, settings=settings).prepare_batch(limit=25)

    by_band = {
        item.posting.score.band: item.letter
        for item in report.prepared
        if item.posting.score is not None
    }
    assert ScoreBand.TIER_A in by_band
    assert by_band[ScoreBand.TIER_A].needs_review
    assert "Tier A" in by_band[ScoreBand.TIER_A].review_note
    if ScoreBand.TIER_B in by_band:
        assert by_band[ScoreBand.TIER_B].needs_review
        assert "Tier A" not in by_band[ScoreBand.TIER_B].review_note


# --- the fill pipeline's selection rules ------------------------------------


@requires_db
@needs_libreoffice
async def test_the_fill_driver_never_opens_an_application_that_is_already_out(
    session: AsyncSession,
    settings: Settings,
    lenient_transport: ReplayTransport,
    fixture_dir: Path,
) -> None:
    """Re-filling a submitted application is how a duplicate gets sent.

    The browser is not started for this: the selection rule is the thing under
    test, and it is the rule that stops a person from sending the same
    application twice on a Tuesday evening.
    """
    from shortlist.pipeline.fill import FillService
    from shortlist.schema.enums import ApplicationStatus

    await _ingest(session, settings, lenient_transport, fixture_dir)
    await PreparationService(session, settings=settings).prepare_batch(limit=3)

    service = FillService(session, settings=settings)
    before = await service.candidates(limit=10)
    assert before

    job, _ = before[0]
    job.status = ApplicationStatus.SUBMITTED.value
    session.add(job)
    await session.commit()

    after = await service.candidates(limit=10)
    assert {j.id for j, _ in after} == {j.id for j, _ in before} - {job.id}


@requires_db
@needs_libreoffice
async def test_the_fill_driver_works_the_best_scoring_applications_first(
    session: AsyncSession,
    settings: Settings,
    lenient_transport: ReplayTransport,
    fixture_dir: Path,
) -> None:
    from shortlist.pipeline.fill import FillService

    await _ingest(session, settings, lenient_transport, fixture_dir)
    await PreparationService(session, settings=settings).prepare_batch(limit=5)

    candidates = await FillService(session, settings=settings).candidates(limit=10)
    scores = [job.score_total or 0.0 for job, _ in candidates]
    assert scores == sorted(scores, reverse=True)


@requires_db
@needs_libreoffice
async def test_the_fill_report_states_that_nothing_was_submitted(
    session: AsyncSession,
    settings: Settings,
    lenient_transport: ReplayTransport,
    fixture_dir: Path,
) -> None:
    """Said in the record rather than inferred from the absence of a count."""
    from shortlist.db.models import utcnow
    from shortlist.pipeline.fill import FillReport

    report = FillReport(started_at=utcnow())
    assert report.as_dict()["submitted"] == 0
