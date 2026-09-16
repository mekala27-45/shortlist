"""Posting reads.

Read only in Phase 1. The only write in this phase is the skip verdict, which
records a human decision and does not touch a job board.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import ColumnElement, Integer, case, func, literal, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped
from sqlmodel import col

from shortlist.api.deps import get_session
from shortlist.api.mappers import group_sightings, to_detail, to_summary
from shortlist.api.schemas import JobDetail, JobSummary, Page, TodayBatch
from shortlist.db.models import (
    ApplicationEventRow,
    IngestionRunRow,
    JobPostingRow,
    PostingSightingRow,
    utcnow,
)
from shortlist.schema.enums import ApplicationStatus, ScoreBand
from shortlist.settings import get_settings
from shortlist.tracking.state import can_move, has_been_submitted

router = APIRouter(prefix="/jobs", tags=["jobs"])

SortField = Literal["score", "posted_at", "first_seen_at", "days_live", "company"]


@router.get("", response_model=Page)
async def list_jobs(  # noqa: PLR0917 - FastAPI declares query parameters positionally
    session: Annotated[AsyncSession, Depends(get_session)],
    band: Annotated[list[str] | None, Query(description="Score bands to include")] = None,
    status: Annotated[list[str] | None, Query(description="Pipeline statuses to include")] = None,
    source: Annotated[str | None, Query(description="Adapter name")] = None,
    company: Annotated[str | None, Query()] = None,
    q: Annotated[
        str | None, Query(description="Free text over title, company and description")
    ] = None,
    max_years: Annotated[
        int | None,
        Query(ge=0, le=40, description="Only postings asking for at most this many years"),
    ] = None,
    remote: Annotated[str | None, Query(description="remote, hybrid or onsite")] = None,
    min_score: Annotated[float | None, Query(ge=0, le=100)] = None,
    include_filtered: Annotated[bool, Query()] = False,
    include_closed: Annotated[bool, Query()] = False,
    include_agency: Annotated[
        bool, Query(description="Agency reposts are hidden by default")
    ] = False,
    posted_within_days: Annotated[int | None, Query(ge=1, le=365)] = None,
    sort: Annotated[SortField, Query()] = "score",
    direction: Annotated[Literal["asc", "desc"], Query()] = "desc",
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> Page:
    """The board, the watchlist and every filtered view are this one query."""
    conditions: list[ColumnElement[bool]] = []
    if not include_filtered:
        conditions.append(col(JobPostingRow.filtered).is_(False))
    if not include_closed:
        conditions.append(col(JobPostingRow.closed_at).is_(None))
    if not include_agency:
        conditions.append(col(JobPostingRow.is_agency_repost).is_(False))
    if band:
        conditions.append(col(JobPostingRow.score_band).in_(band))
    if status:
        conditions.append(col(JobPostingRow.status).in_(status))
    if company:
        conditions.append(col(JobPostingRow.company).ilike(f"%{company.casefold()}%"))
    if q:
        # Three columns rather than one, because "what have I seen about
        # feature stores" is a question about the description and "anything at
        # Ramp" is a question about the company, and making him pick which kind
        # of search he is doing before he types is making him do the work.
        #
        # ILIKE and not full text search on purpose: a GIN index is worth
        # building when the corpus stops fitting comfortably in memory, and
        # seven thousand postings is not that. Written as one condition so the
        # day it becomes a tsquery, it is one place.
        needle = f"%{q.strip()}%"
        conditions.append(
            or_(
                col(JobPostingRow.title).ilike(needle),
                col(JobPostingRow.company).ilike(needle),
                col(JobPostingRow.description_raw).ilike(needle),
            )
        )
    if max_years is not None:
        # A posting that states no number is kept, not cut. Silence is not a
        # requirement, and treating it as one would delete most of the market:
        # roughly two thirds of postings name no figure at all.
        years = col(JobPostingRow.requirements)["min_years_experience"].astext.cast(Integer)
        conditions.append(or_(years.is_(None), years <= max_years))
    if remote:
        conditions.append(col(JobPostingRow.location)["remote_type"].astext == remote)
    if min_score is not None:
        conditions.append(col(JobPostingRow.score_total) >= min_score)
    if posted_within_days is not None:
        cutoff = datetime.now(UTC) - timedelta(days=posted_within_days)
        conditions.append(col(JobPostingRow.posted_at) >= cutoff)
    if source:
        conditions.append(
            col(JobPostingRow.id).in_(
                select(col(PostingSightingRow.job_id)).where(
                    col(PostingSightingRow.adapter) == source
                )
            )
        )

    order_column: Mapped[Any] = {
        "score": col(JobPostingRow.score_total),
        "posted_at": col(JobPostingRow.posted_at),
        "first_seen_at": col(JobPostingRow.first_seen_at),
        "days_live": col(JobPostingRow.posted_at),
        "company": col(JobPostingRow.company),
    }[sort]
    ordering = order_column.desc() if direction == "desc" else order_column.asc()

    total = int(
        (
            await session.execute(
                select(func.count()).select_from(JobPostingRow).where(*conditions)
            )
        ).scalar_one()
    )
    rows = (
        (
            await session.execute(
                select(JobPostingRow)
                .where(*conditions)
                .order_by(ordering.nulls_last(), col(JobPostingRow.first_seen_at).desc())
                .limit(limit)
                .offset(offset)
            )
        )
        .scalars()
        .all()
    )
    sightings = await _sightings_for(session, [r.id for r in rows])
    return Page(
        items=[to_summary(r, sightings.get(r.id, [])) for r in rows],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get("/today", response_model=TodayBatch)
async def today(
    session: Annotated[AsyncSession, Depends(get_session)],
) -> TodayBatch:
    """The prepared batch: what this run found first, then the best still open.

    The cap is a hard ceiling from settings. It is configurable down and not up,
    because volume past that point makes every application worse.

    Ordered by newness before score, and the order has to be applied in the
    query rather than to the page. Ranked by score alone, a posting found this
    morning scoring 72 never entered the batch at all, because twenty five
    postings from last week scored above it and the cap was already spent. The
    result was a list that barely changed from day to day while the pipeline
    was finding new work every run.

    Newness is measured from the start of the most recent run rather than from
    midnight, because two runs in one day would otherwise blur into each other.
    """
    settings = get_settings()
    cap = settings.daily_batch_cap
    midnight = datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0)

    new_since = (
        await session.execute(
            select(col(IngestionRunRow.started_at))
            .order_by(col(IngestionRunRow.started_at).desc())
            .limit(1)
        )
    ).scalar_one_or_none()

    found_this_run: ColumnElement[int] = (
        case((col(JobPostingRow.first_seen_at) >= new_since, 1), else_=0)
        if new_since is not None
        else literal(0)
    )

    rows = (
        (
            await session.execute(
                select(JobPostingRow)
                .where(
                    col(JobPostingRow.filtered).is_(False),
                    col(JobPostingRow.closed_at).is_(None),
                    col(JobPostingRow.is_agency_repost).is_(False),
                    col(JobPostingRow.score_band).in_(
                        [ScoreBand.TIER_A.value, ScoreBand.TIER_B.value]
                    ),
                    col(JobPostingRow.status).in_(
                        [
                            ApplicationStatus.SCORED.value,
                            ApplicationStatus.QUEUED.value,
                            ApplicationStatus.PREPARED.value,
                        ]
                    ),
                )
                .order_by(
                    found_this_run.desc(),
                    col(JobPostingRow.score_total).desc().nulls_last(),
                )
                .limit(cap)
            )
        )
        .scalars()
        .all()
    )

    prepared_today = int(
        (
            await session.execute(
                select(func.count())
                .select_from(JobPostingRow)
                .where(
                    col(JobPostingRow.status) == ApplicationStatus.PREPARED.value,
                    col(JobPostingRow.updated_at) >= midnight,
                )
            )
        ).scalar_one()
    )
    submitted_today = int(
        (
            await session.execute(
                select(func.count())
                .select_from(JobPostingRow)
                .where(
                    col(JobPostingRow.status) == ApplicationStatus.SUBMITTED.value,
                    col(JobPostingRow.updated_at) >= midnight,
                )
            )
        ).scalar_one()
    )

    sightings = await _sightings_for(session, [r.id for r in rows])
    return TodayBatch(
        items=[to_summary(r, sightings.get(r.id, [])) for r in rows],
        cap=cap,
        prepared_today=prepared_today,
        submitted_today=submitted_today,
        remaining=max(0, cap - prepared_today),
        generated_at=datetime.now(UTC),
        new_since=new_since,
        new_count=sum(1 for r in rows if new_since is not None and r.first_seen_at >= new_since),
    )


@router.get("/{job_id}", response_model=JobDetail)
async def job_detail(
    job_id: uuid.UUID,
    session: Annotated[AsyncSession, Depends(get_session)],
) -> JobDetail:
    row = await session.get(JobPostingRow, job_id)
    if row is None:
        raise HTTPException(status_code=404, detail="no posting with that id")
    sightings = (
        (
            await session.execute(
                select(PostingSightingRow).where(col(PostingSightingRow.job_id) == job_id)
            )
        )
        .scalars()
        .all()
    )
    return to_detail(row, list(sightings))


@router.post("/{job_id}/skip", response_model=JobSummary)
async def skip(
    job_id: uuid.UUID,
    session: Annotated[AsyncSession, Depends(get_session)],
    reason: Annotated[str, Query(min_length=1, max_length=300)],
) -> JobSummary:
    """Record a human decision not to apply.

    Kept because the reasons are the most useful qualitative signal this system
    collects. "Asks for six years of Kubernetes" said forty times is a career
    direction finding, not a skipped job.
    """
    row = await session.get(JobPostingRow, job_id)
    if row is None:
        raise HTTPException(status_code=404, detail="no posting with that id")
    row.status = ApplicationStatus.WITHDRAWN.value
    flags = list(row.filter_flags or [])
    flags.append({"rule": "skipped_by_user", "action": "flag", "reason": reason})
    row.filter_flags = flags
    row.updated_at = utcnow()
    session.add(row)
    await session.commit()
    await session.refresh(row)
    return to_summary(row, [])


@router.post("/{job_id}/submitted", response_model=JobSummary)
async def mark_submitted(
    job_id: uuid.UUID,
    session: Annotated[AsyncSession, Depends(get_session)],
) -> JobSummary:
    """Record that the user submitted this application himself.

    The closing half of the design decision this whole system is built around.
    Nothing here submits anything, so the only way an application becomes
    ``submitted`` is a person telling it so after clicking the button. That is
    also what makes the analytics honest: every number on that page is anchored
    to a submission a human performed and reported.

    Idempotent, and keyed on the event rather than on the status. Those are two
    different records of the same fact and they can disagree: the event row is
    permanent, while the status is a column an automated run used to be able to
    write over. When they disagreed this handler trusted the status, sailed past
    its own guard, and collided with the event row's unique constraint, so the
    second press returned a 500 and the application stayed unsubmitted. Asking
    the question the constraint asks is what makes the docstring above true.
    """
    row = await session.get(JobPostingRow, job_id)
    if row is None:
        raise HTTPException(status_code=404, detail="no posting with that id")

    source_ref = f"submitted:{row.id}"
    recorded = (
        await session.execute(
            select(ApplicationEventRow).where(
                col(ApplicationEventRow.job_id) == row.id,
                col(ApplicationEventRow.source_ref) == source_ref,
            )
        )
    ).scalar_one_or_none()

    current = ApplicationStatus(row.status)
    if recorded is not None:
        return await _reconcile_submitted(session, row, current)
    if current is ApplicationStatus.SUBMITTED:
        # Submitted with no event is data older than this handler. Writing an
        # event now would date the submission to this click, so leave the
        # history alone and agree that it was sent.
        return to_summary(row, [])
    if not can_move(current, ApplicationStatus.SUBMITTED):
        raise HTTPException(
            status_code=409,
            detail=(
                f"this application is {current.value}, which is past or outside submitted. "
                f"Nothing was changed."
            ),
        )

    now = utcnow()
    row.status = ApplicationStatus.SUBMITTED.value
    row.updated_at = now
    session.add(row)
    session.add(
        ApplicationEventRow(
            job_id=row.id,
            kind="submitted_by_user",
            from_status=current.value,
            to_status=ApplicationStatus.SUBMITTED.value,
            summary="submitted by hand, reported from the dashboard",
            detail={"reported_by": "user"},
            source_ref=source_ref,
            source="dashboard",
            occurred_at=now,
        )
    )
    try:
        await session.commit()
    except IntegrityError:
        # Two presses in flight at once: both read no event, both wrote one, and
        # the database settled it. The other one won, which is the outcome this
        # press wanted anyway.
        await session.rollback()
        fresh = await session.get(JobPostingRow, job_id)
        if fresh is None:
            raise HTTPException(status_code=404, detail="no posting with that id") from None
        return await _reconcile_submitted(session, fresh, ApplicationStatus(fresh.status))
    await session.refresh(row)
    return to_summary(row, [])


async def _reconcile_submitted(
    session: AsyncSession, row: JobPostingRow, current: ApplicationStatus
) -> JobSummary:
    """Make the status agree with an event that already says he submitted.

    Only ever forwards. A posting that reached ``screen`` or ``rejected`` is past
    submitted and keeps the status it has; one still sitting at ``prepared``
    because a re-ingestion rewound it gets moved up to where its own history
    says it belongs.
    """
    if has_been_submitted(current) or not can_move(current, ApplicationStatus.SUBMITTED):
        return to_summary(row, [])
    row.status = ApplicationStatus.SUBMITTED.value
    row.updated_at = utcnow()
    session.add(row)
    await session.commit()
    await session.refresh(row)
    return to_summary(row, [])


async def _sightings_for(
    session: AsyncSession, job_ids: list[uuid.UUID]
) -> dict[uuid.UUID, list[PostingSightingRow]]:
    if not job_ids:
        return {}
    rows = (
        (
            await session.execute(
                select(PostingSightingRow).where(col(PostingSightingRow.job_id).in_(job_ids))
            )
        )
        .scalars()
        .all()
    )
    return group_sightings(list(rows))
