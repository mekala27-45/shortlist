"""Request scoped dependencies."""

from __future__ import annotations

from collections.abc import AsyncIterator

from sqlalchemy.ext.asyncio import AsyncSession

from shortlist.db.session import session_factory
from shortlist.settings import Settings, get_settings


async def get_session() -> AsyncIterator[AsyncSession]:
    factory = session_factory()
    async with factory() as session:
        yield session


def settings_dependency() -> Settings:
    return get_settings()
