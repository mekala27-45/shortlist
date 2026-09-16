"""Classifying replies, matching them to applications, and the clock rules.

Three things get tested hard here, and each of them is something that goes
wrong quietly rather than loudly.

A misclassified rejection leaves an application sitting in the pipeline for
three more weeks until the ghosting rule picks it up, and the funnel says a
company is still considering you when it is not.

A message matched to the wrong application moves the wrong row, and nothing
about the dashboard would look odd afterwards.

A transition the table does not allow, applied anyway, makes every conversion
rate on the analytics page wrong in a way that is impossible to notice.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col

from shortlist.adapters.email.gmail_client import GmailMessage
from shortlist.db.models import (
    ApplicationEventRow,
    FollowUpDraftRow,
    InboundMessageRow,
    JobPostingRow,
)
from shortlist.schema.enums import ApplicationStatus
from shortlist.settings import Settings
from shortlist.testing import ReplayTransport
from shortlist.tracking import (
    Candidate,
    GmailWatcher,
    InvalidTransitionError,
    MessageClass,
    Status,
    can_move,
    classify,
    draft,
    machine_status,
    match_message,
    move,
    should_draft_follow_up,
    should_ghost,
)
from tests.conftest import requires_db
from tests.test_pipeline import _prepare as seed_watchlist_and_boards
from tests.test_pipeline import _run as run_ingestion

NOW = datetime(2026, 9, 14, 12, tzinfo=UTC)


# --- classification -------------------------------------------------------


@pytest.mark.parametrize(
    ("subject", "body", "expected"),
    [
        (
            "Your application to Anthropic",
            "Thank you for applying. We have received your application.",
            MessageClass.APPLICATION_RECEIVED,
        ),
        (
            "Update on your application",
            "After careful consideration we have decided to move forward with other candidates.",
            MessageClass.REJECTION,
        ),
        (
            "Regarding your application",
            "Unfortunately the position has been filled. We wish you the best.",
            MessageClass.REJECTION,
        ),
        (
            "Your application was unsuccessful",
            "We will keep your resume on file.",
            MessageClass.REJECTION,
        ),
        (
            "Next steps",
            "We would like to schedule a call. Are you available Thursday?",
            MessageClass.INTERVIEW_INVITE,
        ),
        (
            "Interview scheduling",
            "Please pick a time using my Calendly link below.",
            MessageClass.INTERVIEW_INVITE,
        ),
        (
            "Technical assessment",
            "Please complete the coding challenge on HackerRank within 5 business days.",
            MessageClass.ASSESSMENT_REQUEST,
        ),
        (
            "Offer",
            "We are delighted to extend an offer of employment.",
            MessageClass.OFFER,
        ),
        (
            "Opportunity at Acme",
            "I came across your profile and wanted to reach out about a role.",
            MessageClass.RECRUITER_OUTREACH,
        ),
        ("Your invoice", "Attached is your receipt for last month.", MessageClass.OTHER),
    ],
)
def test_the_classifier_reads_the_common_shapes(
    subject: str, body: str, expected: MessageClass
) -> None:
    verdict = classify(subject, body, sender_domain="acme.com")
    assert verdict.label is expected, verdict.reason


def test_a_rejection_wrapped_in_politeness_is_a_rejection() -> None:
    """The case a first-match-wins regex chain gets backwards.

    Nearly every rejection opens by thanking you for applying, which is also the
    strongest acknowledgement phrase there is. Reading this as an
    acknowledgement leaves the application open for three more weeks.
    """
    verdict = classify(
        "Thank you for applying to Acme",
        "Thank you for your interest in Acme. Unfortunately, we have decided to move forward "
        "with other candidates at this time. We wish you the best in your search.",
        sender_domain="acme.com",
    )
    assert verdict.label is MessageClass.REJECTION


def test_a_job_board_digest_is_never_a_reply_to_an_application() -> None:
    verdict = classify(
        "25 new jobs for you",
        "Thank you for your interest. Here are jobs matching Machine Learning Engineer.",
        sender_domain="linkedin.com",
    )
    assert verdict.label is MessageClass.OTHER
    assert "job board" in verdict.reason


def test_an_assessment_deadline_is_extracted_because_missing_one_is_avoidable() -> None:
    verdict = classify(
        "Technical assessment",
        "Complete the CodeSignal assessment within 72 hours.",
        sender_domain="acme.com",
        received_at=NOW,
    )
    assert verdict.assessment_platform == "CodeSignal"
    assert verdict.assessment_deadline == NOW + timedelta(hours=72)


def test_business_days_are_counted_generously() -> None:
    """Being early is free. Being a day late is not."""
    verdict = classify(
        "Assessment",
        "Please finish the HackerRank test within 5 business days.",
        sender_domain="acme.com",
        received_at=NOW,
    )
    assert verdict.assessment_deadline is not None
    assert (verdict.assessment_deadline - NOW).days >= 5


def test_an_unrecognised_message_carries_the_reason_it_was_unrecognised() -> None:
    verdict = classify("Hello", "Just checking in.", sender_domain="acme.com")
    assert verdict.label is MessageClass.OTHER
    assert verdict.reason


# --- matching -------------------------------------------------------------


def _candidates() -> list[Candidate]:
    return [
        Candidate(
            "j1",
            "databricks",
            "databricks.com",
            "Senior MLOps Engineer",
            NOW - timedelta(days=3),
            "submitted",
        ),
        Candidate(
            "j2",
            "databricks",
            "databricks.com",
            "ML Platform Engineer",
            NOW - timedelta(days=9),
            "submitted",
        ),
        Candidate(
            "j3",
            "anthropic",
            "anthropic.com",
            "Machine Learning Platform Engineer",
            NOW - timedelta(days=5),
            "submitted",
        ),
    ]


def test_the_sender_domain_matches_the_employer() -> None:
    result = match_message(
        sender="careers@anthropic.com", subject="Update", body="", candidates=_candidates()
    )
    assert result.candidate is not None
    assert result.candidate.job_id == "j3"
    assert not result.needs_review


def test_mail_from_an_ats_is_matched_by_the_company_it_names() -> None:
    """Greenhouse sends from its own domain, so the envelope proves nothing."""
    result = match_message(
        sender="no-reply@us.greenhouse-mail.io",
        subject="Your application to Databricks",
        body="Thanks for applying to Databricks for the ML Platform Engineer role.",
        candidates=_candidates(),
    )
    assert result.candidate is not None
    assert result.candidate.job_id == "j2", result.reason


def test_two_applications_at_one_company_are_told_apart_by_the_role() -> None:
    result = match_message(
        sender="recruiting@databricks.com",
        subject="Next steps for ML Platform Engineer",
        body="",
        candidates=_candidates(),
    )
    assert result.candidate is not None
    assert result.candidate.job_id == "j2"


def test_with_nothing_to_tell_them_apart_the_most_recent_wins_and_says_so() -> None:
    result = match_message(
        sender="recruiting@databricks.com", subject="Hello", body="", candidates=_candidates()
    )
    assert result.candidate is not None
    assert result.candidate.job_id == "j1"
    assert "most recent" in result.reason


def test_an_unmatched_message_is_queued_rather_than_dropped() -> None:
    result = match_message(
        sender="billing@stripe.com", subject="Your receipt", body="", candidates=_candidates()
    )
    assert result.candidate is None
    assert result.needs_review
    assert result.reason


# --- the state machine ----------------------------------------------------


def test_an_application_can_be_marked_submitted_without_being_prepared() -> None:
    """He can apply to something from the Today list by hand.

    Refusing to record that would leave the funnel describing the tool's
    activity rather than his job search.
    """
    assert can_move(Status.SCORED, Status.SUBMITTED)


def test_the_transition_table_allows_forward_moves_only() -> None:
    assert can_move(Status.PREPARED, Status.SUBMITTED)
    assert can_move(Status.SUBMITTED, Status.REJECTED)
    assert can_move(Status.SCREEN, Status.ONSITE)
    assert not can_move(Status.SUBMITTED, Status.ONSITE)
    assert not can_move(Status.REJECTED, Status.SCREEN)
    assert not can_move(Status.ONSITE, Status.SCREEN)


def test_a_re_run_never_rewinds_a_posting_the_user_has_acted_on() -> None:
    """The bug that put submitted applications back in the daily batch.

    Every ingestion run re-scores postings it has seen before, and it used to
    write ``scored`` over whatever they had become. A posting he submitted came
    back as unsent work, and a posting he skipped came back at all.
    """
    assert machine_status(Status.DISCOVERED, Status.SCORED) is Status.SCORED
    assert machine_status(Status.SCORED, Status.SCORED) is Status.SCORED

    for held in (
        Status.PREPARED,
        Status.SUBMITTED,
        Status.SCREEN,
        Status.REJECTED,
        Status.WITHDRAWN,
        Status.CLOSED,
    ):
        assert machine_status(held, Status.SCORED) is held
        assert machine_status(held, Status.DISCOVERED) is held


def test_an_undeclared_transition_raises_rather_than_being_written() -> None:
    """A transition nobody declared makes every conversion rate wrong in a way
    that is impossible to notice from the dashboard."""
    with pytest.raises(InvalidTransitionError, match="cannot become"):
        move(Status.REJECTED, Status.SCREEN, reason="a late email")


def test_ghosting_is_three_weeks_of_actual_silence() -> None:
    assert should_ghost(Status.SUBMITTED, NOW - timedelta(days=21), None, now=NOW)
    assert not should_ghost(Status.SUBMITTED, NOW - timedelta(days=20), None, now=NOW)
    assert not should_ghost(
        Status.SUBMITTED, NOW - timedelta(days=40), NOW - timedelta(days=30), now=NOW
    ), "any classified reply, including an acknowledgement, means it stalled rather than ghosted"
    assert not should_ghost(Status.SCREEN, NOW - timedelta(days=40), None, now=NOW)


def test_a_follow_up_is_drafted_once_at_day_ten() -> None:
    assert should_draft_follow_up(Status.SUBMITTED, NOW - timedelta(days=10), None, now=NOW)
    assert not should_draft_follow_up(Status.SUBMITTED, NOW - timedelta(days=9), None, now=NOW)
    assert not should_draft_follow_up(
        Status.SUBMITTED, NOW - timedelta(days=12), None, already_drafted=True, now=NOW
    )
    assert not should_draft_follow_up(Status.SUBMITTED, NOW - timedelta(days=25), None, now=NOW), (
        "past the ghosting line there is nothing to follow up on"
    )


def test_the_follow_up_draft_is_text_and_nothing_more() -> None:
    result = draft(
        company="Databricks",
        title="Senior MLOps Engineer",
        submitted_date="2 September 2026",
        days_since_submitted=12,
        signature="Ajay Mekala",
    )
    assert "Databricks" in result.body
    assert "Senior MLOps Engineer" in result.subject
    assert result.body.rstrip().endswith("Ajay Mekala")


# --- the watcher, against a database --------------------------------------


def _message(
    identifier: str, sender: str, subject: str, body: str, *, days_ago: int = 1
) -> GmailMessage:
    return GmailMessage(
        message_id=identifier,
        thread_id=f"thread-{identifier}",
        sender=sender,
        subject=subject,
        received_at=NOW - timedelta(days=days_ago),
        text_body=body,
    )


async def _submitted_application(
    session: AsyncSession,
    settings: Settings,
    transport: ReplayTransport,
    fixture_dir: Path,
    *,
    days_ago: int = 5,
) -> JobPostingRow:
    await seed_watchlist_and_boards(session, settings, transport)
    await run_ingestion(session, settings, transport, fixture_dir)
    job = (
        await session.execute(
            select(JobPostingRow).where(col(JobPostingRow.company_domain).is_not(None)).limit(1)
        )
    ).scalar_one()
    when = NOW - timedelta(days=days_ago)
    job.status = ApplicationStatus.SUBMITTED.value
    job.updated_at = when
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
            occurred_at=when,
        )
    )
    await session.commit()
    return job


@requires_db
async def test_a_rejection_moves_the_application_and_records_the_event(
    session: AsyncSession,
    settings: Settings,
    lenient_transport: ReplayTransport,
    fixture_dir: Path,
) -> None:
    job = await _submitted_application(session, settings, lenient_transport, fixture_dir)
    message = _message(
        "m1",
        f"careers@{job.company_domain}",
        f"Update on your application to {job.company_raw or job.company}",
        "After careful consideration we have decided to move forward with other candidates.",
    )

    report = await GmailWatcher(session).run([message], now=NOW)

    assert report.matched == 1
    refreshed = await session.get(JobPostingRow, job.id)
    assert refreshed is not None
    assert refreshed.status == ApplicationStatus.REJECTED.value

    events = (
        (
            await session.execute(
                select(ApplicationEventRow).where(col(ApplicationEventRow.job_id) == job.id)
            )
        )
        .scalars()
        .all()
    )
    assert any(e.to_status == ApplicationStatus.REJECTED.value for e in events)


@requires_db
async def test_running_the_watcher_twice_changes_nothing_the_second_time(
    session: AsyncSession,
    settings: Settings,
    lenient_transport: ReplayTransport,
    fixture_dir: Path,
) -> None:
    """A re-run over the same week of mail must be harmless.

    It runs on the ingestion schedule, every four hours, over a seven day
    window, so almost every message is seen many times.
    """
    job = await _submitted_application(session, settings, lenient_transport, fixture_dir)
    message = _message(
        "m2",
        f"careers@{job.company_domain}",
        f"Your application to {job.company_raw or job.company}",
        "Thank you for applying. We have received your application.",
    )

    first = await GmailWatcher(session).run([message], now=NOW)
    second = await GmailWatcher(session).run([message], now=NOW)

    assert first.matched == 1
    assert second.already_processed == 1
    assert second.matched == 0

    rows = (await session.execute(select(InboundMessageRow))).scalars().all()
    assert len(rows) == 1


@requires_db
async def test_an_unmatched_message_lands_in_the_review_queue(
    session: AsyncSession,
    settings: Settings,
    lenient_transport: ReplayTransport,
    fixture_dir: Path,
) -> None:
    await _submitted_application(session, settings, lenient_transport, fixture_dir)
    message = _message(
        "m3",
        "hiring@somewhere-unrelated.example",
        "Update on your application",
        "Unfortunately we have decided to move forward with other candidates.",
    )

    report = await GmailWatcher(session).run([message], now=NOW)

    assert report.queued_for_review == 1
    row = await session.get(InboundMessageRow, "m3")
    assert row is not None
    assert row.needs_review
    assert row.classification == MessageClass.REJECTION.value
    assert row.match_reason


@requires_db
async def test_silence_for_three_weeks_becomes_ghosted(
    session: AsyncSession,
    settings: Settings,
    lenient_transport: ReplayTransport,
    fixture_dir: Path,
) -> None:
    job = await _submitted_application(
        session, settings, lenient_transport, fixture_dir, days_ago=30
    )
    report = await GmailWatcher(session).run([], now=NOW)

    assert report.ghosted >= 1
    refreshed = await session.get(JobPostingRow, job.id)
    assert refreshed is not None
    assert refreshed.status == ApplicationStatus.GHOSTED.value


@requires_db
async def test_a_follow_up_draft_appears_at_day_ten_and_is_never_sent(
    session: AsyncSession,
    settings: Settings,
    lenient_transport: ReplayTransport,
    fixture_dir: Path,
) -> None:
    job = await _submitted_application(
        session, settings, lenient_transport, fixture_dir, days_ago=12
    )
    report = await GmailWatcher(session).run([], now=NOW)

    assert report.follow_ups_drafted >= 1
    assert report.as_dict()["mail_sent"] == 0

    drafts = (
        (
            await session.execute(
                select(FollowUpDraftRow).where(col(FollowUpDraftRow.job_id) == job.id)
            )
        )
        .scalars()
        .all()
    )
    assert len(drafts) == 1
    assert not drafts[0].sent_by_user

    # A second pass must not write a second draft.
    await GmailWatcher(session).run([], now=NOW)
    again = (
        (
            await session.execute(
                select(FollowUpDraftRow).where(col(FollowUpDraftRow.job_id) == job.id)
            )
        )
        .scalars()
        .all()
    )
    assert len(again) == 1


@requires_db
async def test_a_late_acknowledgement_after_a_rejection_does_not_move_it_back(
    session: AsyncSession,
    settings: Settings,
    lenient_transport: ReplayTransport,
    fixture_dir: Path,
) -> None:
    """Ordinary, and it must not undo real progress.

    The event is still recorded, so the timeline is complete; the state stays
    where it is.
    """
    job = await _submitted_application(session, settings, lenient_transport, fixture_dir)
    sender = f"careers@{job.company_domain}"
    await GmailWatcher(session).run(
        [
            _message(
                "m4",
                sender,
                "Update",
                "We have decided to move forward with other candidates.",
                days_ago=3,
            )
        ],
        now=NOW,
    )
    await GmailWatcher(session).run(
        [
            _message(
                "m5",
                sender,
                "Your application",
                "Thank you for applying. We have received it.",
                days_ago=2,
            )
        ],
        now=NOW,
    )

    refreshed = await session.get(JobPostingRow, job.id)
    assert refreshed is not None
    assert refreshed.status == ApplicationStatus.REJECTED.value

    events = (
        (
            await session.execute(
                select(ApplicationEventRow).where(col(ApplicationEventRow.job_id) == job.id)
            )
        )
        .scalars()
        .all()
    )
    assert any("already rejected" in (e.summary or "") for e in events)


@requires_db
async def test_an_assessment_deadline_reaches_the_report(
    session: AsyncSession,
    settings: Settings,
    lenient_transport: ReplayTransport,
    fixture_dir: Path,
) -> None:
    job = await _submitted_application(session, settings, lenient_transport, fixture_dir)
    message = _message(
        "m6",
        f"careers@{job.company_domain}",
        "Technical assessment",
        "Please complete the HackerRank assessment within 48 hours.",
        days_ago=1,
    )

    report = await GmailWatcher(session).run([message], now=NOW)

    assert report.assessments_due
    assert report.assessments_due[0]["platform"] == "HackerRank"
    row = await session.get(InboundMessageRow, "m6")
    assert row is not None
    assert row.assessment_deadline is not None
