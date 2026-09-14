"""Ingestion run reads.

The per adapter breakdown is the first thing to look at when a run looks wrong,
so it is on the list endpoint rather than behind a second request.
"""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col

from shortlist.api.deps import get_session
from shortlist.api.mappers import to_run
from shortlist.api.schemas import RunOut
from shortlist.db.models import AdapterRunRow, IngestionRunRow

router = APIRouter(prefix="/runs", tags=["runs"])


@router.get("", response_model=list[RunOut])
async def list_runs(
    session: Annotated[AsyncSession, Depends(get_session)],
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
) -> list[RunOut]:
    rows = (
        (
            await session.execute(
                select(IngestionRunRow)
                .order_by(col(IngestionRunRow.started_at).desc())
                .limit(limit)
            )
        )
        .scalars()
        .all()
    )
    if not rows:
        return []
    adapters = (
        (
            await session.execute(
                select(AdapterRunRow).where(col(AdapterRunRow.run_id).in_([r.id for r in rows]))
            )
        )
        .scalars()
        .all()
    )
    grouped: dict[uuid.UUID, list[AdapterRunRow]] = {}
    for adapter in adapters:
        grouped.setdefault(adapter.run_id, []).append(adapter)
    return [to_run(row, grouped.get(row.id, [])) for row in rows]


@router.get("/{run_id}", response_model=RunOut)
async def run_detail(
    run_id: uuid.UUID,
    session: Annotated[AsyncSession, Depends(get_session)],
) -> RunOut:
    row = await session.get(IngestionRunRow, run_id)
    if row is None:
        raise HTTPException(status_code=404, detail="no run with that id")
    adapters = (
        (await session.execute(select(AdapterRunRow).where(col(AdapterRunRow.run_id) == run_id)))
        .scalars()
        .all()
    )
    return to_run(row, list(adapters))
