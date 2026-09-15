"""The FastAPI application.

Read only, with two exceptions that record human decisions rather than acting on
the world: skipping a posting with a reason, and editing the watchlist. There is
no endpoint that submits anything anywhere, and there never will be.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from shortlist import __version__
from shortlist.api.routers import (
    analytics,
    companies,
    health,
    jobs,
    prepared,
    runs,
    stats,
    tracking,
)
from shortlist.db.session import dispose_engine
from shortlist.logging_setup import configure_logging, get_logger
from shortlist.settings import get_settings

log = get_logger(__name__)


@asynccontextmanager
async def lifespan(application: FastAPI) -> AsyncIterator[None]:  # noqa: ARG001
    settings = get_settings()
    configure_logging(level=settings.log_level, json_output=settings.log_json)
    log.info("api.start", env=settings.env, version=__version__)
    yield
    await dispose_engine(settings)
    log.info("api.stop")


def create_app() -> FastAPI:
    application = FastAPI(
        title="shortlist",
        version=__version__,
        summary="A personal job pipeline. It never submits an application.",
        description=(
            "Read endpoints over ingested postings, their scores and the runs that "
            "produced them. Two write endpoints exist and both record a human "
            "decision: skipping a posting with a reason, and editing the watchlist."
        ),
        lifespan=lifespan,
    )

    # The dashboard is served from a different origin in development and from
    # Vercel in production. Both are the user's own, and the API carries no
    # credentials, so a permissive origin list would still be the wrong default.
    application.add_middleware(
        CORSMiddleware,
        allow_origin_regex=r"^https?://(localhost|127\.0\.0\.1)(:\d+)?$|^https://.*\.vercel\.app$",
        allow_credentials=False,
        allow_methods=["GET", "POST", "DELETE", "OPTIONS"],
        allow_headers=["*"],
    )

    application.include_router(health.router)
    application.include_router(jobs.router)
    application.include_router(runs.router)
    application.include_router(companies.router)
    application.include_router(stats.router)
    application.include_router(prepared.router)
    application.include_router(analytics.router)
    application.include_router(tracking.router)

    @application.get("/", tags=["health"])
    async def root() -> dict[str, Any]:
        return {
            "name": "shortlist",
            "version": __version__,
            "docs": "/docs",
            "auto_submit": False,
            "note": "Submission is a human click. There is no endpoint that applies to a job.",
        }

    return application


app = create_app()
