"""Aggregate reads for the dashboard.

Phase 1 carries the counts the Today and Pipeline pages need plus the skill gap,
which is the one analytic that is useful from the first run rather than after
fifty applications. The full funnel and response rate analytics arrive in
Phase 3, when there are outcomes to measure.
"""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query
from sqlalchemy import desc, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from shortlist.api.deps import get_session
from shortlist.api.mappers import to_run
from shortlist.api.schemas import StatsOut
from shortlist.db.models import AdapterRunRow, IngestionRunRow, JobPostingRow, PostingSightingRow

router = APIRouter(prefix="/stats", tags=["stats"])

HISTOGRAM_BUCKETS = [(0, 20), (20, 35), (35, 50), (50, 65), (65, 80), (80, 101)]


@router.get("", response_model=StatsOut)
async def stats(
    session: Annotated[AsyncSession, Depends(get_session)],
    skill_gap_limit: Annotated[int, Query(ge=1, le=50)] = 15,
) -> StatsOut:
    open_count = await _count(session, JobPostingRow.closed_at.is_(None))
    closed_count = await _count(session, JobPostingRow.closed_at.is_not(None))
    filtered_count = await _count(session, JobPostingRow.filtered.is_(True))
    agency_count = await _count(session, JobPostingRow.is_agency_repost.is_(True))

    by_band = dict(
        (
            await session.execute(
                select(JobPostingRow.score_band, func.count())
                .where(JobPostingRow.score_band.is_not(None))
                .group_by(JobPostingRow.score_band)
            )
        ).all()
    )
    by_status = dict(
        (
            await session.execute(
                select(JobPostingRow.status, func.count()).group_by(JobPostingRow.status)
            )
        ).all()
    )
    by_source = dict(
        (
            await session.execute(
                select(PostingSightingRow.adapter, func.count(func.distinct(PostingSightingRow.job_id)))
                .group_by(PostingSightingRow.adapter)
            )
        ).all()
    )

    histogram: list[dict[str, Any]] = []
    for low, high in HISTOGRAM_BUCKETS:
        count = await _count(
            session,
            JobPostingRow.score_total >= low,
            JobPostingRow.score_total < high,
            JobPostingRow.filtered.is_(False),
        )
        histogram.append({"bucket": f"{low} to {high - 1}", "low": low, "high": high, "count": count})

    last_run_row = (
        await session.execute(select(IngestionRunRow).order_by(desc(IngestionRunRow.started_at)).limit(1))
    ).scalar_one_or_none()
    last_run = None
    if last_run_row is not None:
        adapters = (
            (
                await session.execute(
                    select(AdapterRunRow).where(AdapterRunRow.run_id == last_run_row.id)
                )
            )
            .scalars()
            .all()
        )
        last_run = to_run(last_run_row, list(adapters))

    return StatsOut(
        open_postings=open_count,
        closed_postings=closed_count,
        filtered_postings=filtered_count,
        agency_reposts=agency_count,
        by_band={str(k): int(v) for k, v in by_band.items()},
        by_status={str(k): int(v) for k, v in by_status.items()},
        by_source={str(k): int(v) for k, v in by_source.items()},
        score_histogram=histogram,
        skill_gaps=await skill_gaps(session, limit=skill_gap_limit),
        last_run=last_run,
    )


@router.get("/skill-gaps", response_model=list[dict])
async def skill_gaps(
    session: Annotated[AsyncSession, Depends(get_session)],
    limit: Annotated[int, Query(ge=1, le=50)] = 15,
    min_score: Annotated[float, Query(ge=0, le=100)] = 60.0,
) -> list[dict[str, Any]]:
    """Requirements that keep appearing on postings that otherwise score well.

    This is a career direction signal rather than an application signal. A skill
    missing from forty roles you would otherwise be a strong fit for is worth a
    weekend; a skill missing from one is not.
    """
    rows = (
        await session.execute(
            select(
                JobPostingRow.score, JobPostingRow.score_total, JobPostingRow.requirements
            ).where(
                JobPostingRow.score.is_not(None),
                JobPostingRow.score_total >= min_score,
                JobPostingRow.filtered.is_(False),
                JobPostingRow.closed_at.is_(None),
            )
        )
    ).all()

    counts: dict[str, int] = {}
    score_sum: dict[str, float] = {}
    unknown: dict[str, int] = {}

    for score, total, requirements in rows:
        for skill in (score or {}).get("missing_skills", []):
            counts[skill] = counts.get(skill, 0) + 1
            score_sum[skill] = score_sum.get(skill, 0.0) + float(total or 0)
        # Terms the vocabulary did not recognise. A different kind of gap: not
        # "you are missing this skill" but "config/skills.yaml does not know this
        # word yet", which is how that file is meant to grow.
        known = {str(s).casefold() for s in (requirements or {}).get("required_skills", [])}
        for term in (requirements or {}).get("tech_stack", []):
            key = str(term)
            if key.casefold() in known:
                continue
            unknown[key] = unknown.get(key, 0) + 1

    ranked = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[:limit]
    gaps: list[dict[str, Any]] = [
        {
            "skill": skill,
            "kind": "missing_from_profile",
            "postings": count,
            "mean_score_of_those_postings": round(score_sum[skill] / count, 1),
        }
        for skill, count in ranked
    ]
    gaps.extend(
        {"skill": term, "kind": "unknown_to_vocabulary", "postings": count}
        for term, count in sorted(unknown.items(), key=lambda kv: (-kv[1], kv[0]))[:limit]
        if count > 1
    )
    return gaps


async def _count(session: AsyncSession, *conditions: Any) -> int:
    return int(
        (
            await session.execute(select(func.count()).select_from(JobPostingRow).where(*conditions))
        ).scalar_one()
    )
