"""The daily digest: what is new, and what has a deadline on it.

Alerting in a system that cannot send mail is a different shape from alerting in
one that can. The Gmail scope is read only and permanently so, so a digest here
is an artifact: written to disk, uploaded by the ingestion workflow, and shown
at the top of the dashboard. That is less immediate than a push notification and
it has the property that matters, which is that it cannot fire at 3am and it
cannot be wrong at anyone.

Two things earn a place in it and nothing else does.

**A new tier A posting.** The advantage this system has over refreshing a job
board is that a direct ATS API returns a posting the same hour it goes live, and
that advantage is worth nothing if the user finds out on Thursday.

**An assessment deadline.** A missed assessment deadline is the most avoidable
loss in a job search: the company said yes, and then a date passed.

Everything else belongs on a page the user visits, not in something that
interrupts him.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col

from shortlist.db.models import (
    FollowUpDraftRow,
    InboundMessageRow,
    JobPostingRow,
)
from shortlist.logging_setup import get_logger
from shortlist.schema.enums import ApplicationStatus, ScoreBand
from shortlist.tracking.state import STALE_IN_SUBMITTED_DAYS, days_since

log = get_logger(__name__)

# Anything due inside this window is urgent enough to lead with.
DEADLINE_HORIZON_DAYS = 7


@dataclass(slots=True)
class Digest:
    generated_at: datetime
    window_hours: int
    new_tier_a: list[dict[str, Any]] = field(default_factory=list)
    assessment_deadlines: list[dict[str, Any]] = field(default_factory=list)
    stale_applications: list[dict[str, Any]] = field(default_factory=list)
    follow_ups_waiting: list[dict[str, Any]] = field(default_factory=list)
    needs_review: int = 0

    @property
    def is_empty(self) -> bool:
        return not (
            self.new_tier_a
            or self.assessment_deadlines
            or self.stale_applications
            or self.follow_ups_waiting
        )

    def as_dict(self) -> dict[str, Any]:
        return {
            "generated_at": self.generated_at.isoformat(),
            "window_hours": self.window_hours,
            "new_tier_a": self.new_tier_a,
            "assessment_deadlines": self.assessment_deadlines,
            "stale_applications": self.stale_applications,
            "follow_ups_waiting": self.follow_ups_waiting,
            "needs_review": self.needs_review,
            "empty": self.is_empty,
        }

    def as_markdown(self) -> str:
        """The form a person reads. Deadlines first, because they expire."""
        lines = [f"# shortlist digest, {self.generated_at:%d %B %Y %H:%M} UTC", ""]

        if self.assessment_deadlines:
            lines.append("## Assessments due")
            lines.append("")
            for item in self.assessment_deadlines:
                due = item["due_in_days"]
                when = "today" if due <= 0 else f"in {due} day{'' if due == 1 else 's'}"
                platform = f" on {item['platform']}" if item.get("platform") else ""
                lines.append(f"- **{item['company']}**, {item['title']}: due {when}{platform}")
            lines.append("")

        if self.new_tier_a:
            lines.append(f"## New tier A postings ({len(self.new_tier_a)})")
            lines.append("")
            for item in self.new_tier_a:
                age = item["days_old"]
                age_text = "posted today" if age == 0 else f"{age} days old"
                lines.append(
                    f"- **{item['company']}**, {item['title']} ({item['score']:.0f}, {age_text})"
                )
            lines.append("")

        if self.follow_ups_waiting:
            lines.append(f"## Follow ups drafted ({len(self.follow_ups_waiting)})")
            lines.append("")
            lines.append("Drafted, not sent. Nothing here can send mail.")
            lines.append("")
            for item in self.follow_ups_waiting:
                lines.append(
                    f"- **{item['company']}**, {item['title']}: "
                    f"{item['days_since_submitted']} days since you applied"
                )
            lines.append("")

        if self.stale_applications:
            lines.append(f"## Quiet for {STALE_IN_SUBMITTED_DAYS} days or more")
            lines.append("")
            for item in self.stale_applications:
                lines.append(f"- **{item['company']}**, {item['title']}: {item['days_since']} days")
            lines.append("")

        if self.needs_review:
            lines.append(
                f"{self.needs_review} inbound message"
                f"{'' if self.needs_review == 1 else 's'} could not be matched to an "
                f"application and are waiting in the review queue."
            )
            lines.append("")

        if self.is_empty:
            lines.append("Nothing new and nothing due. That is a normal day.")
            lines.append("")
        return "\n".join(lines)


async def build_digest(
    session: AsyncSession, *, window_hours: int = 24, now: datetime | None = None
) -> Digest:
    reference = now or datetime.now(UTC)
    since = reference - timedelta(hours=window_hours)
    digest = Digest(generated_at=reference, window_hours=window_hours)

    new_rows = (
        (
            await session.execute(
                select(JobPostingRow)
                .where(
                    col(JobPostingRow.score_band) == ScoreBand.TIER_A.value,
                    col(JobPostingRow.filtered).is_(False),
                    col(JobPostingRow.is_agency_repost).is_(False),
                    col(JobPostingRow.closed_at).is_(None),
                    col(JobPostingRow.first_seen_at) >= since,
                )
                .order_by(col(JobPostingRow.score_total).desc())
                .limit(25)
            )
        )
        .scalars()
        .all()
    )
    digest.new_tier_a = [
        {
            "job_id": str(row.id),
            "company": row.company_raw or row.company,
            "title": row.title,
            "score": row.score_total or 0.0,
            "days_old": days_since(row.posted_at, reference) or 0,
            "apply_url": row.source_url,
        }
        for row in new_rows
    ]

    horizon = reference + timedelta(days=DEADLINE_HORIZON_DAYS)
    assessments = (
        await session.execute(
            select(InboundMessageRow, JobPostingRow)
            .join(JobPostingRow, col(InboundMessageRow.job_id) == col(JobPostingRow.id))
            .where(
                col(InboundMessageRow.assessment_deadline).is_not(None),
                col(InboundMessageRow.assessment_deadline) <= horizon,
            )
            .order_by(col(InboundMessageRow.assessment_deadline).asc())
        )
    ).all()
    digest.assessment_deadlines = [
        {
            "job_id": str(job.id),
            "company": job.company_raw or job.company,
            "title": job.title,
            "platform": message.assessment_platform,
            "due_at": message.assessment_deadline.isoformat()
            if message.assessment_deadline
            else None,
            "due_in_days": max(
                0,
                ((_aware(message.assessment_deadline) - reference).days)
                if message.assessment_deadline
                else 0,
            ),
        }
        for message, job in assessments
    ]

    submitted = (
        (
            await session.execute(
                select(JobPostingRow).where(
                    col(JobPostingRow.status) == ApplicationStatus.SUBMITTED.value
                )
            )
        )
        .scalars()
        .all()
    )
    digest.stale_applications = [
        {
            "job_id": str(row.id),
            "company": row.company_raw or row.company,
            "title": row.title,
            "days_since": days_since(row.updated_at, reference) or 0,
        }
        for row in submitted
        if (days_since(row.updated_at, reference) or 0) >= STALE_IN_SUBMITTED_DAYS
    ]

    drafts = (
        await session.execute(
            select(FollowUpDraftRow, JobPostingRow)
            .join(JobPostingRow, col(FollowUpDraftRow.job_id) == col(JobPostingRow.id))
            .where(
                col(FollowUpDraftRow.dismissed).is_(False),
                col(FollowUpDraftRow.sent_by_user).is_(False),
            )
            .order_by(col(FollowUpDraftRow.days_since_submitted).desc())
        )
    ).all()
    digest.follow_ups_waiting = [
        {
            "job_id": str(job.id),
            "company": job.company_raw or job.company,
            "title": job.title,
            "days_since_submitted": row.days_since_submitted,
        }
        for row, job in drafts
    ]

    digest.needs_review = len(
        (
            await session.execute(
                select(InboundMessageRow).where(col(InboundMessageRow.needs_review).is_(True))
            )
        )
        .scalars()
        .all()
    )

    log.info(
        "digest.built",
        new_tier_a=len(digest.new_tier_a),
        deadlines=len(digest.assessment_deadlines),
        stale=len(digest.stale_applications),
        drafts=len(digest.follow_ups_waiting),
        review=digest.needs_review,
    )
    return digest


def write_digest(digest: Digest, directory: Path) -> tuple[Path, Path]:
    """Both forms, side by side.

    Markdown for a person, JSON for anything that wants to read it later. The
    workflow uploads both as run artifacts, which is what makes the digest
    reach the user without this system having a way to send anything.
    """
    directory.mkdir(parents=True, exist_ok=True)
    stamp = digest.generated_at.strftime("%Y-%m-%d")
    markdown = directory / f"digest-{stamp}.md"
    payload = directory / f"digest-{stamp}.json"
    markdown.write_text(digest.as_markdown(), encoding="utf-8")
    payload.write_text(json.dumps(digest.as_dict(), indent=2), encoding="utf-8")
    return markdown, payload


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=UTC)
