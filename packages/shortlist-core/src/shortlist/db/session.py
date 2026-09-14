"""Async engine and session management."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from functools import lru_cache

from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from shortlist.settings import Settings, get_settings


@lru_cache(maxsize=4)
def _engine_for(url: str, echo: bool) -> AsyncEngine:
    return create_async_engine(
        url,
        echo=echo,
        pool_pre_ping=True,
        pool_size=5,
        max_overflow=5,
        # Neon closes idle connections. Recycling below their timeout avoids a
        # stale connection surfacing as a mid-run failure on the cron schedule.
        pool_recycle=280,
    )


def get_engine(settings: Settings | None = None) -> AsyncEngine:
    resolved = settings or get_settings()
    return _engine_for(resolved.database_url, resolved.log_level == "DEBUG")


def session_factory(settings: Settings | None = None) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(
        bind=get_engine(settings),
        class_=AsyncSession,
        expire_on_commit=False,
        autoflush=False,
    )


@asynccontextmanager
async def session_scope(settings: Settings | None = None) -> AsyncIterator[AsyncSession]:
    """A session that commits on success and rolls back on any exception."""
    factory = session_factory(settings)
    session = factory()
    try:
        yield session
        await session.commit()
    except BaseException:
        await session.rollback()
        raise
    finally:
        await session.close()


async def dispose_engine(settings: Settings | None = None) -> None:
    await get_engine(settings).dispose()
    _engine_for.cache_clear()
