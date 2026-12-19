"""Shared fixtures.

Database tests run against a real Postgres, never SQLite. The schema uses JSONB,
Postgres specific upserts and named constraints, and a test suite that passes on
SQLite would be testing a different system than the one that ships.

The connection comes from SHORTLIST_TEST_DATABASE_URL. When that is unset the
suite tries to start one with testcontainers, and when Docker is unavailable the
database tests skip with a message that says exactly what to set.
"""

from __future__ import annotations

import datetime as dt
import os
import uuid
from collections.abc import AsyncIterator, Iterator
from pathlib import Path
from typing import Any

import pytest
import pytest_asyncio
import time_machine
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlmodel import SQLModel

from shortlist.adapters.ratelimit import registry
from shortlist.settings import Settings, reset_settings_cache
from shortlist.testing import ReplayTransport, load_routes

REPO_ROOT = Path(__file__).resolve().parents[1]
FIXTURE_DIR = REPO_ROOT / "tests" / "fixtures"
CONFIG_DIR = REPO_ROOT / "config"


def private_config(name: str) -> Path:
    """The real config file when it exists, the shipped example when it does not.

    Four config files are about a person and are gitignored, so a fresh clone,
    and CI, has only the .example.yaml of each. On the author's machine the
    tests run against his real files, which is the more useful check. On any
    other machine they run against the examples, which is the only check
    possible, and it is a real one: the examples carry the same variant ids and
    the same schema, so every assertion about the engine holds on either.
    """
    real = CONFIG_DIR / f"{name}.yaml"
    if real.exists():
        return real
    example = CONFIG_DIR / f"{name}.example.yaml"
    if example.exists():
        return example
    msg = f"neither {real.name} nor {example.name} exists in {CONFIG_DIR}"
    raise FileNotFoundError(msg)


# The replayed fixtures were recorded in September 2026, and the filters judge
# a posting's age against the clock. Left on the real clock, every recorded
# posting crosses the 45 day limit a few weeks later and the suite fails for a
# reason that has nothing to do with the code. Every test runs as of this date
# instead, with the clock still ticking so durations and ordering stay real.
RECORDED_AT = dt.datetime(2026, 9, 21, 12, 0, tzinfo=dt.UTC)


@pytest.fixture(autouse=True)
def _clock_at_recording() -> Iterator[None]:
    with time_machine.travel(RECORDED_AT, tick=True):
        yield


_CONTAINER: Any = None


def _database_url() -> str | None:
    url = os.environ.get("SHORTLIST_TEST_DATABASE_URL")
    if url:
        return url

    global _CONTAINER  # noqa: PLW0603
    if _CONTAINER is not None:
        return _container_url(_CONTAINER)
    try:
        from testcontainers.postgres import PostgresContainer
    except ImportError:  # pragma: no cover
        return None
    try:
        _CONTAINER = PostgresContainer("postgres:16-alpine")
        _CONTAINER.start()
    except Exception:  # noqa: BLE001  # pragma: no cover - Docker absent in CI sandboxes
        _CONTAINER = None
        return None
    return _container_url(_CONTAINER)


def _container_url(container: Any) -> str:
    return (
        f"postgresql+asyncpg://{container.username}:{container.password}"
        f"@{container.get_container_host_ip()}:{container.get_exposed_port(5432)}"
        f"/{container.dbname}"
    )


DATABASE_URL = _database_url()

requires_db = pytest.mark.skipif(
    DATABASE_URL is None,
    reason=(
        "no Postgres available. Set SHORTLIST_TEST_DATABASE_URL to a "
        "postgresql+asyncpg:// URL, or start Docker so testcontainers can."
    ),
)


@pytest.fixture(autouse=True)
def _clean_process_state() -> Iterator[None]:
    """Rate limiters and cached settings are process wide; reset them per test."""
    registry.clear()
    reset_settings_cache()
    yield
    registry.clear()
    reset_settings_cache()


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    """Settings pointed at the repository config and a scratch artifact directory."""
    return Settings(
        database_url=DATABASE_URL or "postgresql+asyncpg://unused:unused@localhost:5432/unused",
        config_dir=CONFIG_DIR,
        artifact_dir=tmp_path / "artifacts",
        embedding_cache_dir=tmp_path / "embeddings",
        contact_email="tests@example.com",
        env="ci",
        log_level="WARNING",
    )


@pytest.fixture
def routes() -> Any:
    return load_routes(FIXTURE_DIR)


@pytest.fixture
def transport(routes: Any) -> ReplayTransport:
    """A strict replay transport: an unrouted request is a test failure."""
    return ReplayTransport(routes, strict=True)


@pytest.fixture
def lenient_transport(routes: Any) -> ReplayTransport:
    """A replay transport that answers 404 for anything unrouted."""
    return ReplayTransport(routes, strict=False)


@pytest.fixture
def fixture_dir() -> Path:
    return FIXTURE_DIR


@pytest_asyncio.fixture
async def session(settings: Settings) -> AsyncIterator[AsyncSession]:
    """A session against a schema created fresh in its own Postgres schema.

    Each test gets an isolated namespace rather than a shared one with a
    truncate, so a test that leaves a row behind cannot change another test's
    counts.
    """
    if DATABASE_URL is None:  # pragma: no cover
        pytest.skip("no database")

    namespace = f"t_{uuid.uuid4().hex[:12]}"
    engine = create_async_engine(DATABASE_URL, poolclass=None)
    async with engine.begin() as connection:
        await connection.execute(text(f'create schema "{namespace}"'))

    scoped = create_async_engine(
        DATABASE_URL,
        connect_args={"server_settings": {"search_path": namespace}},
    )
    async with scoped.begin() as connection:
        await connection.run_sync(SQLModel.metadata.create_all)

    factory = async_sessionmaker(scoped, class_=AsyncSession, expire_on_commit=False)
    async with factory() as db_session:
        yield db_session

    await scoped.dispose()
    async with engine.begin() as connection:
        await connection.execute(text(f'drop schema "{namespace}" cascade'))
    await engine.dispose()
