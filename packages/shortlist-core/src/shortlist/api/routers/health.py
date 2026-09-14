"""Liveness and readiness.

``/health`` answers without touching the database so a container check does not
depend on Postgres being awake. ``/ready`` does touch it, because that is the
question a deploy actually wants answered.
"""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from shortlist import __version__
from shortlist.api.deps import get_session
from shortlist.settings import get_settings

router = APIRouter(tags=["health"])


@router.get("/health")
async def health() -> dict[str, Any]:
    settings = get_settings()
    return {
        "status": "ok",
        "version": __version__,
        "env": settings.env,
        "daily_batch_cap": settings.daily_batch_cap,
        "extraction": "llm" if settings.extraction_is_llm_backed else "vocabulary",
        "auto_submit": False,
    }


@router.get("/ready")
async def ready(session: Annotated[AsyncSession, Depends(get_session)]) -> dict[str, Any]:
    await session.execute(text("select 1"))
    return {"status": "ready", "database": "reachable"}
