"""The Gmail watcher: read replies, classify them, move applications along.

Runs on the ingestion schedule, on the same read only Gmail scope everything
else in this system uses. It cannot send mail, cannot mark anything read, and
cannot delete: it reads, and it writes rows in this database.

The design decision worth stating is what happens to a message it cannot place.
It goes to a review queue rather than being dropped. An unmatched rejection is
still the most useful mail in the inbox, and if the matcher could not work out
which application it was about, that is a fact about the matcher.

Every message is recorded by its Gmail id, which is what makes a re-run
harmless: the second pass over the same week of mail writes nothing new and
moves nothing twice.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select as sa_select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col

from shortlist.adapters.email.gmail_client import GmailMessage
from shortlist.db.models import (
    ApplicationEventRow,
    FollowUpDraftRow,
    InboundMessageRow,
    JobPostingRow,
    utcnow,
)
from shortlist.logging_setup import get_logger
from shortlist.schema.enums import ApplicationStatus
from shortlist.tracking.classify import Classification, MessageClass, classify
from shortlist.tracking.followup import draft as draft_follow_up
from shortlist.tracking.match import Candidate, match_message
from shortlist.tracking.state import (
    InvalidTransitionError,
    Status,
    days_since,
    move,
    should_draft_follow_up,
    should_ghost,
)

log = get_logger(__name__)

# What each classification means for the application's state. Absent classes
# record an event and move nothing, which is correct for recruiter outreach
# about a different role and for anything the classifier was unsure about.
CLASS_TO_STATUS: dict[MessageClass, Status] = {
    MessageClass.APPLICATION_RECEIVED: Status.ACKNOWLEDGED,
    MessageClass.REJECTION: Status.REJECTED,
    MessageClass.ASSESSMENT_REQUEST: Status.ASSESSMENT,
    MessageClass.INTERVIEW_INVITE: Status.SCREEN,
    MessageClass.OFFER: Status.OFFER,
}

# Applications a reply could plausibly be about.
#
# The terminal ones are in here on purpose. Mail keeps arriving after a
# rejection: a late automated acknowledgement, a "we have kept your details on
# file", occasionally a reopened role. It belongs on that application's timeline
# rather than in the review queue. The state machine refuses the backward move
# on its own, so including them costs nothing and keeps the history complete.
MATCHABLE_STATUSES: tuple[str, ...] = (
    ApplicationStatus.SUBMITTED.value,
    ApplicationStatus.ACKNOWLEDGED.value,
    ApplicationStatus.ASSESSMENT.value,
    ApplicationStatus.SCREEN.value,
    ApplicationStatus.INTERVIEWING.value,
    ApplicationStatus.ONSITE.value,
    ApplicationStatus.OFFER.value,
    ApplicationStatus.GHOSTED.value,
    ApplicationStatus.REJECTED.value,
    ApplicationStatus.WITHDRAWN.value,
)


@dataclass(slots=True)
class WatchReport:
    started_at: datetime
    finished_at: datetime | None = None
    seen: int = 0
    already_processed: int = 0
    classified: dict[str, int] = field(default_factory=dict)
    matched: int = 0
    queued_for_review: int = 0
    transitions: list[str] = field(default_factory=list)
    ghosted: int = 0
    follow_ups_drafted: int = 0
    assessments_due: list[dict[str, Any]] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "started_at": self.started_at.isoformat(),
            "finished_at": self.finished_at.isoformat() if self.finished_at else None,
            "seen": self.seen,
            "already_processed": self.already_processed,
            "classified": dict(self.classified),
            "matched": self.matched,
            "queued_for_review": self.queued_for_review,
            "transitions": list(self.transitions),
            "ghosted": self.ghosted,
            "follow_ups_drafted": self.follow_ups_drafted,
            "assessments_due": list(self.assessments_due),
            "mail_sent": 0,
        }


class GmailWatcher:
    def __init__(self, session: AsyncSession, *, signature: str = "") -> None:
        self.session = session
        self.signature = signature or "Ajay Mekala"

    async def run(
        self, messages: list[GmailMessage], *, now: datetime | None = None
    ) -> WatchReport:
        reference = now or utcnow()
        report = WatchReport(started_at=reference)

        candidates = await self._candidates()
        for message in messages:
            report.seen += 1
            if await self._already_processed(message.message_id):
                report.already_processed += 1
                continue
            await self._process(message, candidates, report, reference)

        await self._apply_time_rules(report, reference)
        await self.session.commit()
        report.finished_at = utcnow()
        log.info(
            "tracking.watch_done",
            seen=report.seen,
            matched=report.matched,
            review=report.queued_for_review,
            ghosted=report.ghosted,
            drafts=report.follow_ups_drafted,
            mail_sent=0,
        )
        return report

    # --- one message ------------------------------------------------------

    async def _process(
        self,
        message: GmailMessage,
        candidates: list[Candidate],
        report: WatchReport,
        now: datetime,
    ) -> None:
        verdict = classify(
            message.subject,
            message.body,
            sender_domain=message.sender_domain,
            received_at=message.received_at,
        )
        report.classified[verdict.label.value] = report.classified.get(verdict.label.value, 0) + 1

        if verdict.label is MessageClass.OTHER:
            self._record_message(message, verdict, None, "", needs_review=False)
            return

        match = match_message(
            sender=message.sender,
            subject=message.subject,
            body=message.body,
            candidates=candidates,
            received_at=message.received_at,
        )
        job_id = match.candidate.job_id if match.candidate else None
        self._record_message(
            message,
            verdict,
            job_id,
            match.reason,
            needs_review=match.needs_review or not match.matched,
        )

        if not match.matched or match.candidate is None:
            report.queued_for_review += 1
            return
        report.matched += 1

        if verdict.label is MessageClass.ASSESSMENT_REQUEST and verdict.assessment_deadline:
            report.assessments_due.append(
                {
                    "job_id": match.candidate.job_id,
                    "company": match.candidate.company,
                    "platform": verdict.assessment_platform,
                    "due": verdict.assessment_deadline.isoformat(),
                    "days_left": days_since(now, verdict.assessment_deadline) or 0,
                }
            )

        await self._advance(match.candidate.job_id, verdict, message, report, now)

    async def _advance(
        self,
        job_id: str,
        verdict: Classification,
        message: GmailMessage,
        report: WatchReport,
        now: datetime,
    ) -> None:
        target = CLASS_TO_STATUS.get(verdict.label)
        job = await self.session.get(JobPostingRow, job_id)
        if job is None:
            return

        current = Status(job.status)
        if target is None:
            self._record_event(
                job,
                current,
                current,
                f"{verdict.label.value}: {message.subject[:120]}",
                message=message,
                verdict=verdict,
            )
            return

        try:
            transition = move(
                current,
                target,
                reason=verdict.reason,
                when=message.received_at or now,
            )
        except InvalidTransitionError as exc:
            # Not a crash and not silence. A late acknowledgement arriving after
            # a rejection is ordinary; it is recorded as an event so the
            # timeline is complete, and the state does not move backwards.
            log.info("tracking.transition_skipped", job=str(job_id), detail=str(exc)[:200])
            self._record_event(
                job,
                current,
                current,
                f"{verdict.label.value} arrived but the application is already {current.value}",
                message=message,
                verdict=verdict,
            )
            return

        job.status = transition.to_status.value
        job.updated_at = utcnow()
        self.session.add(job)
        self._record_event(
            job,
            transition.from_status,
            transition.to_status,
            f"{verdict.label.value}: {message.subject[:120]}",
            message=message,
            verdict=verdict,
        )
        report.transitions.append(
            f"{job.company_raw or job.company}: {transition.from_status.value} to "
            f"{transition.to_status.value}"
        )

    # --- the clock --------------------------------------------------------

    async def _apply_time_rules(self, report: WatchReport, now: datetime) -> None:
        """Ghosting and follow up drafts, over every submitted application."""
        rows = (
            (
                await self.session.execute(
                    sa_select(JobPostingRow).where(
                        col(JobPostingRow.status) == ApplicationStatus.SUBMITTED.value
                    )
                )
            )
            .scalars()
            .all()
        )
        for job in rows:
            submitted_at = await self._submitted_at(job)
            last_inbound = await self._last_inbound(job)

            if should_ghost(Status(job.status), submitted_at, last_inbound, now=now):
                transition = move(
                    Status(job.status),
                    Status.GHOSTED,
                    reason=f"no reply in {days_since(submitted_at, now)} days",
                    when=now,
                )
                job.status = transition.to_status.value
                job.updated_at = utcnow()
                self.session.add(job)
                self._record_event(
                    job,
                    transition.from_status,
                    transition.to_status,
                    f"no reply in {days_since(submitted_at, now)} days",
                    source_ref=f"ghost:{job.id}",
                )
                report.ghosted += 1
                continue

            already = await self._has_draft(job)
            if should_draft_follow_up(
                Status(job.status), submitted_at, last_inbound, already_drafted=already, now=now
            ):
                elapsed = days_since(submitted_at, now) or 0
                text = draft_follow_up(
                    company=job.company_raw or job.company,
                    title=job.title,
                    submitted_date=(submitted_at or now).strftime("%d %B %Y"),
                    days_since_submitted=elapsed,
                    signature=self.signature,
                )
                self.session.add(
                    FollowUpDraftRow(
                        job_id=job.id,
                        subject=text.subject,
                        body=text.body,
                        days_since_submitted=elapsed,
                    )
                )
                report.follow_ups_drafted += 1

    # --- persistence ------------------------------------------------------

    def _record_message(
        self,
        message: GmailMessage,
        verdict: Classification,
        job_id: str | None,
        match_reason: str,
        *,
        needs_review: bool,
    ) -> None:
        self.session.add(
            InboundMessageRow(
                message_id=message.message_id,
                thread_id=message.thread_id,
                sender=message.sender[:320],
                sender_domain=message.sender_domain[:253],
                subject=message.subject[:2000],
                snippet=message.body[:600],
                classification=verdict.label.value,
                classification_confidence=verdict.confidence,
                classification_reason=verdict.reason[:1000],
                job_id=job_id,
                match_reason=match_reason[:1000],
                needs_review=needs_review,
                assessment_platform=verdict.assessment_platform,
                assessment_deadline=verdict.assessment_deadline,
                received_at=message.received_at,
            )
        )

    def _record_event(
        self,
        job: JobPostingRow,
        from_status: Status,
        to_status: Status,
        summary: str,
        *,
        message: GmailMessage | None = None,
        verdict: Classification | None = None,
        source_ref: str | None = None,
    ) -> None:
        self.session.add(
            ApplicationEventRow(
                job_id=job.id,
                kind=verdict.label.value if verdict else "status_change",
                from_status=from_status.value,
                to_status=to_status.value,
                summary=summary[:500],
                detail={
                    "sender": message.sender if message else None,
                    "thread_id": message.thread_id if message else None,
                    "confidence": round(verdict.confidence, 3) if verdict else None,
                    "matched_phrases": list(verdict.matched) if verdict else [],
                },
                source_ref=source_ref or (f"gmail:{message.message_id}" if message else "system"),
                source="gmail_watcher",
                occurred_at=(message.received_at if message else None) or utcnow(),
            )
        )

    # --- reads ------------------------------------------------------------

    async def _already_processed(self, message_id: str) -> bool:
        return await self.session.get(InboundMessageRow, message_id) is not None

    async def _candidates(self) -> list[Candidate]:
        rows = (
            (
                await self.session.execute(
                    sa_select(JobPostingRow).where(
                        col(JobPostingRow.status).in_(MATCHABLE_STATUSES)
                    )
                )
            )
            .scalars()
            .all()
        )
        out: list[Candidate] = []
        for job in rows:
            out.append(
                Candidate(
                    job_id=str(job.id),
                    company=job.company_raw or job.company,
                    company_domain=job.company_domain,
                    title=job.title,
                    submitted_at=await self._submitted_at(job),
                    status=job.status,
                )
            )
        return out

    async def _submitted_at(self, job: JobPostingRow) -> datetime | None:
        row = (
            await self.session.execute(
                sa_select(ApplicationEventRow)
                .where(
                    col(ApplicationEventRow.job_id) == job.id,
                    col(ApplicationEventRow.to_status) == ApplicationStatus.SUBMITTED.value,
                )
                .order_by(col(ApplicationEventRow.occurred_at).asc())
                .limit(1)
            )
        ).scalar_one_or_none()
        if row is not None:
            return _aware(row.occurred_at)
        return _aware(job.updated_at) if job.status == ApplicationStatus.SUBMITTED.value else None

    async def _last_inbound(self, job: JobPostingRow) -> datetime | None:
        row = (
            await self.session.execute(
                sa_select(InboundMessageRow)
                .where(
                    col(InboundMessageRow.job_id) == job.id,
                    col(InboundMessageRow.classification) != MessageClass.OTHER.value,
                )
                .order_by(col(InboundMessageRow.received_at).desc())
                .limit(1)
            )
        ).scalar_one_or_none()
        return _aware(row.received_at) if row else None

    async def _has_draft(self, job: JobPostingRow) -> bool:
        row = (
            await self.session.execute(
                sa_select(FollowUpDraftRow).where(col(FollowUpDraftRow.job_id) == job.id)
            )
        ).scalar_one_or_none()
        return row is not None


def _aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value if value.tzinfo else value.replace(tzinfo=UTC)
