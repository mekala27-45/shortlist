"""The watchlist.

Shows what the resolver found for each company and how many matching roles are
open, which is what makes "should this company still be on the list" answerable.
"""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col

from shortlist.api.deps import get_session
from shortlist.api.schemas import CompanyOut
from shortlist.db.models import CompanyAtsRow, JobPostingRow, TargetCompanyRow, utcnow
from shortlist.normalize.company import normalize_company, normalize_domain
from shortlist.schema.enums import ScoreBand

router = APIRouter(prefix="/companies", tags=["companies"])


class CompanyIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=300)
    domain: str | None = None
    careers_url: str | None = None
    tags: list[str] = Field(default_factory=list)


async def _company_counts(session: AsyncSession, *conditions: Any) -> dict[str, int]:
    """Open postings per normalized company name."""
    rows = (
        await session.execute(
            select(col(JobPostingRow.company), func.count())
            .where(*conditions)
            .group_by(col(JobPostingRow.company))
        )
    ).all()
    return {str(row[0]): int(row[1]) for row in rows}


@router.get("", response_model=list[CompanyOut])
async def list_companies(
    session: Annotated[AsyncSession, Depends(get_session)],
    active_only: Annotated[bool, Query()] = True,
) -> list[CompanyOut]:
    query = select(TargetCompanyRow)
    if active_only:
        query = query.where(col(TargetCompanyRow.active).is_(True))
    rows = (await session.execute(query.order_by(TargetCompanyRow.company_raw))).scalars().all()

    ats = {
        row.company_normalized: row
        for row in (await session.execute(select(CompanyAtsRow))).scalars().all()
    }

    open_counts = await _company_counts(session, col(JobPostingRow.closed_at).is_(None))
    matching_counts = await _company_counts(
        session,
        col(JobPostingRow.closed_at).is_(None),
        col(JobPostingRow.filtered).is_(False),
        col(JobPostingRow.score_band).in_([ScoreBand.TIER_A.value, ScoreBand.TIER_B.value]),
    )

    out: list[CompanyOut] = []
    for row in rows:
        board = ats.get(row.company_normalized)
        out.append(
            CompanyOut(
                id=row.id or 0,
                company=row.company_raw,
                company_domain=row.company_domain,
                careers_url=row.careers_url,
                tags=list(row.tags or []),
                active=row.active,
                ats_vendor=board.ats_vendor if board and board.resolved else None,
                board_url=board.board_url if board and board.resolved else None,
                ats_checked_at=board.checked_at if board else None,
                open_roles=open_counts.get(row.company_normalized, 0),
                matching_roles=matching_counts.get(row.company_normalized, 0),
            )
        )
    return out


@router.post("", response_model=CompanyOut, status_code=201)
async def add_company(
    payload: CompanyIn,
    session: Annotated[AsyncSession, Depends(get_session)],
) -> CompanyOut:
    normalized = normalize_company(payload.name)
    existing = (
        await session.execute(
            select(TargetCompanyRow).where(col(TargetCompanyRow.company_normalized) == normalized)
        )
    ).scalar_one_or_none()
    if existing is not None:
        existing.active = True
        existing.company_domain = normalize_domain(payload.domain) or existing.company_domain
        existing.careers_url = payload.careers_url or existing.careers_url
        existing.tags = payload.tags or list(existing.tags or [])
        session.add(existing)
        await session.commit()
        await session.refresh(existing)
        row = existing
    else:
        row = TargetCompanyRow(
            company_normalized=normalized,
            company_raw=payload.name.strip(),
            company_domain=normalize_domain(payload.domain),
            careers_url=payload.careers_url,
            tags=payload.tags,
            source="dashboard",
            active=True,
            created_at=utcnow(),
        )
        session.add(row)
        await session.commit()
        await session.refresh(row)

    return CompanyOut(
        id=row.id or 0,
        company=row.company_raw,
        company_domain=row.company_domain,
        careers_url=row.careers_url,
        tags=list(row.tags or []),
        active=row.active,
        ats_vendor=None,
        board_url=None,
        ats_checked_at=None,
        open_roles=0,
        matching_roles=0,
    )


@router.delete("/{company_id}", status_code=204)
async def deactivate_company(
    company_id: int,
    session: Annotated[AsyncSession, Depends(get_session)],
) -> None:
    """Deactivate rather than delete.

    The postings already ingested from this company stay meaningful, and a
    company removed by mistake is one click to restore.
    """
    row = await session.get(TargetCompanyRow, company_id)
    if row is None:
        raise HTTPException(status_code=404, detail="no company with that id")
    row.active = False
    session.add(row)
    await session.commit()
