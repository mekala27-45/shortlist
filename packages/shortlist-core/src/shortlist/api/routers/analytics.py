"""The analytics the whole system exists to produce.

Everything before this makes applications easier to send. This is the part that
tells you which ones were worth sending, and it is the only part that can change
what you do next.

Three rules run through every number here.

**A rate with a tiny denominator is not a rate.** Every breakdown carries its
count, and anything under ``MIN_SAMPLE`` is marked as not yet meaningful rather
than rendered as a confident percentage. Six applications to remote roles with
one reply is not a 17 percent response rate, it is one reply.

**A response is a human being replying.** An automated acknowledgement is not a
response: every ATS sends one, and counting it would put the response rate at
roughly 90 percent and make the whole page useless. The definition lives in one
place, ``RESPONDED_STATUSES``, and everything derives from it.

**Time to response is measured from submission, not from discovery.** A posting
that sat in the pipeline for a week before being applied to did not take a week
longer to hear back.
"""

from __future__ import annotations

import statistics
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from shortlist.api.deps import get_session
from shortlist.db.models import (
    ApplicationEventRow,
    InboundMessageRow,
    JobPostingRow,
    PostingSightingRow,
    PreparedApplicationRow,
)
from shortlist.schema.enums import ApplicationStatus
from shortlist.tracking.state import FUNNEL_ORDER, funnel_rank

router = APIRouter(prefix="/analytics", tags=["analytics"])

# Below this a breakdown is reported with its count and marked unreliable
# rather than rendered as a percentage somebody might act on.
MIN_SAMPLE = 8

# A reply from a person. An automated acknowledgement is deliberately not one:
# counting it would put the response rate near 90 percent and mean nothing.
RESPONDED_STATUSES: frozenset[str] = frozenset(
    {
        ApplicationStatus.ASSESSMENT.value,
        ApplicationStatus.SCREEN.value,
        ApplicationStatus.INTERVIEWING.value,
        ApplicationStatus.ONSITE.value,
        ApplicationStatus.OFFER.value,
        ApplicationStatus.REJECTED.value,
    }
)
# Reaching any of these means a human engaged rather than a template fired.
POSITIVE_STATUSES: frozenset[str] = frozenset(
    {
        ApplicationStatus.ASSESSMENT.value,
        ApplicationStatus.SCREEN.value,
        ApplicationStatus.INTERVIEWING.value,
        ApplicationStatus.ONSITE.value,
        ApplicationStatus.OFFER.value,
    }
)


@dataclass(frozen=True, slots=True)
class Cohort:
    """One slice: how many went out, how many came back."""

    label: str
    applications: int
    responses: int
    positive: int

    @property
    def reliable(self) -> bool:
        return self.applications >= MIN_SAMPLE

    def as_dict(self) -> dict[str, Any]:
        return {
            "label": self.label,
            "applications": self.applications,
            "responses": self.responses,
            "positive": self.positive,
            "response_rate": round(self.responses / self.applications, 4)
            if self.applications
            else None,
            "positive_rate": round(self.positive / self.applications, 4)
            if self.applications
            else None,
            # The dashboard renders an unreliable cohort as a count rather than
            # a bar. A percentage from five applications invites a decision it
            # cannot support.
            "reliable": self.reliable,
            "note": ""
            if self.applications >= MIN_SAMPLE
            else f"only {self.applications} application"
            f"{'' if self.applications == 1 else 's'} so far, too few to read as a rate",
        }


@router.get("")
async def analytics(
    session: Annotated[AsyncSession, Depends(get_session)],
    weeks: Annotated[int, Query(ge=1, le=104)] = 12,
) -> dict[str, Any]:
    rows = list((await session.execute(select(JobPostingRow))).scalars().all())
    events = list((await session.execute(select(ApplicationEventRow))).scalars().all())
    prepared = list((await session.execute(select(PreparedApplicationRow))).scalars().all())
    sightings = list((await session.execute(select(PostingSightingRow))).scalars().all())
    inbound = list((await session.execute(select(InboundMessageRow))).scalars().all())

    by_id = {row.id: row for row in rows}
    prepared_by_job = {row.job_id: row for row in prepared}
    sources_by_job: dict[Any, set[str]] = {}
    for sighting in sightings:
        sources_by_job.setdefault(sighting.job_id, set()).add(sighting.adapter)

    submitted_at = _submitted_times(events)
    first_response_at = _first_response_times(events, inbound)
    applied = [row for row in rows if row.id in submitted_at]

    return {
        "generated_at": datetime.now(UTC).isoformat(),
        "min_sample": MIN_SAMPLE,
        "funnel": _funnel(rows, events),
        "response_rate": {
            "overall": _cohort("all applications", applied).as_dict(),
            "by_source": [
                c.as_dict() for c in _by(applied, lambda r: _source_label(sources_by_job, r))
            ],
            "by_band": [c.as_dict() for c in _by(applied, lambda r: r.score_band or "unscored")],
            "by_salary_posted": [
                c.as_dict()
                for c in _by(
                    applied,
                    lambda r: "salary posted" if r.salary_is_posted else "no salary",
                )
            ],
            "by_days_live_when_applied": [
                c.as_dict() for c in _by(applied, lambda r: _age_bucket(r, submitted_at))
            ],
            "by_resume_variant": [
                c.as_dict()
                for c in _by(
                    [r for r in applied if r.id in prepared_by_job],
                    lambda r: prepared_by_job[r.id].resume_variant,
                )
            ],
        },
        "time_to_response": _time_to_response(submitted_at, first_response_at, by_id),
        "keyword_coverage": _coverage_against_response(applied, prepared_by_job, first_response_at),
        "volume": _volume(submitted_at, first_response_at, weeks),
        "fill_reliability": await _fill_reliability(session),
        "caveats": _caveats(applied),
    }


# --- funnel ---------------------------------------------------------------


def _funnel(rows: list[JobPostingRow], events: list[ApplicationEventRow]) -> list[dict[str, Any]]:
    """How many postings ever reached each stage, and the drop between them.

    Counted from the event log rather than from the current status, because the
    current status of a rejected application says nothing about how far it got,
    and "how many reached a screen" is the question.
    """
    reached: dict[str, set[Any]] = {stage.value: set() for stage in FUNNEL_ORDER}
    for row in rows:
        rank = funnel_rank(ApplicationStatus(row.status))
        for stage in FUNNEL_ORDER[: max(rank + 1, 0)]:
            reached[stage.value].add(row.id)
        # Discovered and scored are properties of the row rather than events.
        reached[ApplicationStatus.DISCOVERED.value].add(row.id)
        if row.score_total is not None:
            reached[ApplicationStatus.SCORED.value].add(row.id)

    for event in events:
        if event.to_status and event.to_status in reached:
            reached[event.to_status].add(event.job_id)
            rank = funnel_rank(ApplicationStatus(event.to_status))
            for stage in FUNNEL_ORDER[: max(rank + 1, 0)]:
                reached[stage.value].add(event.job_id)

    out: list[dict[str, Any]] = []
    previous = 0
    for stage in FUNNEL_ORDER:
        count = len(reached[stage.value])
        out.append(
            {
                "stage": stage.value,
                "count": count,
                "from_previous": round(count / previous, 4) if previous else None,
                "from_top": round(count / len(rows), 4) if rows else None,
            }
        )
        previous = count
    return out


# --- cohorts --------------------------------------------------------------


def _cohort(label: str, rows: list[JobPostingRow]) -> Cohort:
    responses = sum(1 for r in rows if r.status in RESPONDED_STATUSES)
    positive = sum(1 for r in rows if r.status in POSITIVE_STATUSES)
    return Cohort(label, len(rows), responses, positive)


def _by(rows: list[JobPostingRow], key: Any) -> list[Cohort]:
    grouped: dict[str, list[JobPostingRow]] = {}
    for row in rows:
        grouped.setdefault(str(key(row)), []).append(row)
    return sorted(
        (_cohort(label, members) for label, members in grouped.items()),
        key=lambda c: (-c.applications, c.label),
    )


def _source_label(sources_by_job: dict[Any, set[str]], row: JobPostingRow) -> str:
    sources = sources_by_job.get(row.id) or {row.source}
    # An ATS sighting is the one that matters: it is the source that found the
    # posting first and the one whose apply URL was used.
    for preferred in ("greenhouse", "lever", "ashby", "workable", "smartrecruiters", "recruitee"):
        if preferred in sources:
            return preferred
    return sorted(sources)[0] if sources else "unknown"


def _age_bucket(row: JobPostingRow, submitted_at: dict[Any, datetime]) -> str:
    """How old the posting was on the day it was applied to.

    The most actionable number on this page if it holds up: applying inside two
    days is the one lever in a job search that costs nothing.
    """
    when = submitted_at.get(row.id)
    if when is None or row.posted_at is None:
        return "unknown age"
    days = (when - _aware(row.posted_at)).days
    if days <= 2:
        return "0 to 2 days old"
    if days <= 7:
        return "3 to 7 days old"
    if days <= 21:
        return "8 to 21 days old"
    return "over 21 days old"


# --- timing ---------------------------------------------------------------


def _submitted_times(events: list[ApplicationEventRow]) -> dict[Any, datetime]:
    out: dict[Any, datetime] = {}
    for event in events:
        if event.to_status != ApplicationStatus.SUBMITTED.value:
            continue
        when = _aware(event.occurred_at)
        if event.job_id not in out or when < out[event.job_id]:
            out[event.job_id] = when
    return out


def _first_response_times(
    events: list[ApplicationEventRow], inbound: list[InboundMessageRow]
) -> dict[Any, datetime]:
    """When a person first replied, ignoring automated acknowledgements."""
    out: dict[Any, datetime] = {}
    for event in events:
        if event.to_status not in RESPONDED_STATUSES:
            continue
        when = _aware(event.occurred_at)
        if event.job_id not in out or when < out[event.job_id]:
            out[event.job_id] = when
    for message in inbound:
        if message.job_id is None or message.classification == "application_received":
            continue
        if message.classification == "other" or message.received_at is None:
            continue
        when = _aware(message.received_at)
        if message.job_id not in out or when < out[message.job_id]:
            out[message.job_id] = when
    return out


def _time_to_response(
    submitted_at: dict[Any, datetime],
    response_at: dict[Any, datetime],
    by_id: dict[Any, JobPostingRow],
) -> dict[Any, Any]:
    deltas: list[float] = []
    buckets: dict[str, int] = {
        "same day": 0,
        "1 to 3 days": 0,
        "4 to 7 days": 0,
        "8 to 14 days": 0,
        "over 14 days": 0,
    }
    for job_id, sent in submitted_at.items():
        back = response_at.get(job_id)
        if back is None or job_id not in by_id:
            continue
        days = max(0.0, (back - sent).total_seconds() / 86400)
        deltas.append(days)
        if days < 1:
            buckets["same day"] += 1
        elif days <= 3:
            buckets["1 to 3 days"] += 1
        elif days <= 7:
            buckets["4 to 7 days"] += 1
        elif days <= 14:
            buckets["8 to 14 days"] += 1
        else:
            buckets["over 14 days"] += 1

    return {
        "count": len(deltas),
        "median_days": round(statistics.median(deltas), 1) if deltas else None,
        "p25_days": round(_percentile(deltas, 0.25), 1) if deltas else None,
        "p75_days": round(_percentile(deltas, 0.75), 1) if deltas else None,
        "distribution": [{"bucket": k, "count": v} for k, v in buckets.items()],
        "reliable": len(deltas) >= MIN_SAMPLE,
    }


def _percentile(values: list[float], fraction: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, round(fraction * (len(ordered) - 1))))
    return ordered[index]


# --- coverage and volume --------------------------------------------------


def _coverage_against_response(
    applied: list[JobPostingRow],
    prepared_by_job: dict[Any, PreparedApplicationRow],
    response_at: dict[Any, datetime],
) -> dict[str, Any]:
    """Did tailoring move anything.

    A scatter rather than a single number, because the honest answer is probably
    that it did not move much and a scatter shows that instead of hiding it in
    an average.
    """
    points: list[dict[str, Any]] = []
    for row in applied:
        prepared = prepared_by_job.get(row.id)
        if prepared is None:
            continue
        points.append(
            {
                "job_id": str(row.id),
                "company": row.company_raw or row.company,
                "coverage_after": round(prepared.keyword_coverage_after, 3),
                "coverage_before": round(prepared.keyword_coverage_before, 3),
                "variant": prepared.resume_variant,
                "responded": row.id in response_at,
                "score": row.score_total,
            }
        )

    responded = [p for p in points if p["responded"]]
    silent = [p for p in points if not p["responded"]]
    return {
        "points": points,
        "mean_coverage_when_answered": round(
            statistics.fmean([p["coverage_after"] for p in responded]), 3
        )
        if responded
        else None,
        "mean_coverage_when_silent": round(
            statistics.fmean([p["coverage_after"] for p in silent]), 3
        )
        if silent
        else None,
        "reliable": len(points) >= MIN_SAMPLE,
        "note": (
            "Whole document coverage sits near 1.0 on most postings because the skills section "
            "is always rendered in full. If this chart is flat, that is why, and the number "
            "worth watching is body coverage in the tailoring diff."
        ),
    }


def _volume(
    submitted_at: dict[Any, datetime], response_at: dict[Any, datetime], weeks: int
) -> list[dict[str, Any]]:
    now = datetime.now(UTC)
    start = now - timedelta(weeks=weeks)
    out: dict[str, dict[str, Any]] = {}
    for job_id, sent in submitted_at.items():
        if sent < start:
            continue
        key = _week_key(sent)
        bucket = out.setdefault(key, {"week": key, "applications": 0, "responses": 0})
        bucket["applications"] += 1
        if job_id in response_at:
            bucket["responses"] += 1
    return [out[key] for key in sorted(out)]


def _week_key(moment: datetime) -> str:
    year, week, _ = moment.isocalendar()
    return f"{year}-W{week:02d}"


async def _fill_reliability(session: AsyncSession) -> list[dict[str, Any]]:
    """How the fill driver did, by vendor.

    Belongs on this page rather than in a log because it answers a question the
    user actually has: which employers are worth applying to through this system
    and which are faster by hand.
    """
    from shortlist.db.models import FillRunRow  # noqa: PLC0415

    runs = (await session.execute(select(FillRunRow))).scalars().all()
    grouped: dict[str, list[FillRunRow]] = {}
    for run in runs:
        grouped.setdefault(run.ats_vendor, []).append(run)

    out: list[dict[str, Any]] = []
    for vendor, items in sorted(grouped.items(), key=lambda kv: -len(kv[1])):
        filled = [r for r in items if r.fields_filled > 0]
        out.append(
            {
                "vendor": vendor,
                "runs": len(items),
                "filled_anything": len(filled),
                "mean_fields_filled": round(statistics.fmean([r.fields_filled for r in items]), 1),
                "mean_left_for_you": round(
                    statistics.fmean([len(r.needs_attention) for r in items]), 1
                ),
                "blocked": sum(1 for r in items if r.blocked_by),
                # Stated explicitly on every row of this table. It is the one
                # number a reader of an automation dashboard should be sure of.
                "submitted": 0,
            }
        )
    return out


def _caveats(applied: list[JobPostingRow]) -> list[str]:
    """What this page cannot tell you yet, said plainly at the top of it."""
    out: list[str] = []
    if len(applied) < MIN_SAMPLE:
        out.append(
            f"{len(applied)} applications have gone out. Nothing on this page means anything "
            f"until that number is in the dozens; it is here so it is ready when it is."
        )
    out.append(
        "Company size is not broken out because nothing in this system knows it. Adding it "
        "needs a data source that is not here yet."
    )
    out.append(
        "A response means a person replied. Automated acknowledgements are excluded, which is "
        "why the response rate is lower than the number of emails in your inbox suggests."
    )
    return out


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=UTC)
