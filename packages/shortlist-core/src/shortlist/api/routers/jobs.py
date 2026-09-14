"""Posting reads.

Read only in Phase 1. The only write in this phase is the skip verdict, which
records a human decision and does not touch a job board.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from shortlist.api.deps import get_session
from shortlist.api.mappers import group_sightings, to_detail, to_summary
from shortlist.api.schemas import JobDetail, JobSummary, Page, TodayBatch
from shortlist.db.models import JobPostingRow, PostingSightingRow, utcnow
from shortlist.schema.enums import ApplicationStatus, ScoreBand
from shortlist.settings import get_settings

router = APIRouter(prefix="/jobs", tags=["jobs"])

SortField = Literal["score", "posted_at", "first_seen_at", "days_live", "company"]


@router.get("", response_model=Page)
async def list_jobs(  # noqa: PLR0917 - FastAPI declares query parameters positionally
    session: Annotated[AsyncSession, Depends(get_session)],
    band: Annotated[list[str] | None, Query(description="Score bands to include")] = None,
    status: Annotated[list[str] | None, Query(description="Pipeline statuses to include")] = None,
    source: Annotated[str | None, Query(description="Adapter name")] = None,
    company: Annotated[str | None, Query()] = None,
    min_score: Annotated[float | None, Query(ge=0, le=100)] = None,
    include_filtered: Annotated[bool, Query()] = False,
    include_closed: Annotated[bool, Query()] = False,
    include_agency: Annotated[bool, Query(description="Agency reposts are hidden by default")] = False,
    posted_within_days: Annotated[int | None, Query(ge=1, le=365)] = None,
    sort: Annotated[SortField, Query()] = "score",
    direction: Annotated[Literal["asc", "desc"], Query()] = "desc",
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> Page:
    """The board, the watchlist and every filtered view are this one query."""
    conditions = []
    if not include_filtered:
        conditions.append(JobPostingRow.filtered.is_(False))
    if not include_closed:
        conditions.append(JobPostingRow.closed_at.is_(None))
    if not include_agency:
        conditions.append(JobPostingRow.is_agency_repost.is_(False))
    if band:
        conditions.append(JobPostingRow.score_band.in_(band))
    if status:
        conditions.append(JobPostingRow.status.in_(status))
    if company:
        conditions.append(JobPostingRow.company.ilike(f"%{company.casefold()}%"))
    if min_score is not None:
        conditions.append(JobPostingRow.score_total >= min_score)
    if posted_within_days is not None:
        cutoff = datetime.now(UTC) - timedelta(days=posted_within_days)
        conditions.append(JobPostingRow.posted_at >= cutoff)
    if source:
        conditions.append(
            JobPostingRow.id.in_(
                select(PostingSightingRow.job_id).where(PostingSightingRow.adapter == source)
            )
        )

    order_column = {
        "score": JobPostingRow.score_total,
        "posted_at": JobPostingRow.posted_at,
        "first_seen_at": JobPostingRow.first_seen_at,
        "days_live": JobPostingRow.posted_at,
        "company": JobPostingRow.company,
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
                .order_by(ordering.nulls_last(), JobPostingRow.first_seen_at.desc())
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
    """The prepared batch, ranked by score and capped.

    The cap is a hard ceiling from settings. It is configurable down and not up,
    because volume past that point makes every application worse.
    """
    settings = get_settings()
    cap = settings.daily_batch_cap
    midnight = datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0)

    rows = (
        (
            await session.execute(
                select(JobPostingRow)
                .where(
                    JobPostingRow.filtered.is_(False),
                    JobPostingRow.closed_at.is_(None),
                    JobPostingRow.is_agency_repost.is_(False),
                    JobPostingRow.score_band.in_([ScoreBand.TIER_A.value, ScoreBand.TIER_B.value]),
                    JobPostingRow.status.in_(
                        [
                            ApplicationStatus.SCORED.value,
                            ApplicationStatus.QUEUED.value,
                            ApplicationStatus.PREPARED.value,
                        ]
                    ),
                )
                .order_by(JobPostingRow.score_total.desc().nulls_last())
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
                    JobPostingRow.status == ApplicationStatus.PREPARED.value,
                    JobPostingRow.updated_at >= midnight,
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
                    JobPostingRow.status == ApplicationStatus.SUBMITTED.value,
                    JobPostingRow.updated_at >= midnight,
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
                select(PostingSightingRow).where(PostingSightingRow.job_id == job_id)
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


async def _sightings_for(
    session: AsyncSession, job_ids: list[uuid.UUID]
) -> dict[uuid.UUID, list[PostingSightingRow]]:
    if not job_ids:
        return {}
    rows = (
        (
            await session.execute(
                select(PostingSightingRow).where(PostingSightingRow.job_id.in_(job_ids))
            )
        )
        .scalars()
        .all()
    )
    return group_sightings(list(rows))
