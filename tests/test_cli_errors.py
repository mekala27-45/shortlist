"""What the two everyday database failures look like from the terminal.

Both of these happen constantly on a laptop, and before this the user saw two
hundred lines of SQLAlchemy, asyncpg and greenlet frames with the cause on the
last one. That is not a reasonable thing to ask of someone who just wants to
know whether their container is running.

The third test is the important one: a ProgrammingError that is not a missing
table must still come out as itself. Turning tracebacks into friendly messages
is only safe while it is narrow.
"""

from __future__ import annotations

import asyncio

import pytest
import typer
from sqlalchemy.exc import ProgrammingError

from shortlist import cli
from shortlist.settings import Settings


@pytest.fixture
def settings() -> Settings:
    return Settings(database_url="postgresql+asyncpg://shortlist:hunter2@localhost:5999/shortlist")


async def _never_runs() -> None:  # pragma: no cover - the point is that it does not
    raise AssertionError("the command body ran despite the database being unreachable")


def test_an_unreachable_database_is_one_message_and_never_a_traceback(
    settings: Settings, capsys: pytest.CaptureFixture[str]
) -> None:
    with pytest.raises(typer.Exit) as raised:
        cli._run(_never_runs, settings)

    assert raised.value.exit_code == 1
    printed = capsys.readouterr().err
    assert "not accepting connections" in printed
    assert "docker compose up -d --wait db" in printed
    assert "Traceback" not in printed


def test_the_password_never_reaches_the_screen(
    settings: Settings, capsys: pytest.CaptureFixture[str]
) -> None:
    """The URL carries credentials and the error prints the URL."""
    with pytest.raises(typer.Exit):
        cli._run(_never_runs, settings)

    printed = capsys.readouterr().err
    assert "hunter2" not in printed
    assert "localhost:5999/shortlist" in printed


def test_a_database_with_no_tables_says_to_run_the_migrations(
    settings: Settings, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(cli, "_require_database", lambda _s: asyncio.sleep(0))

    async def missing_table() -> None:
        raise ProgrammingError(
            "SELECT * FROM job_posting", {}, Exception('relation "job_posting" does not exist')
        )

    with pytest.raises(typer.Exit) as raised:
        cli._run(missing_table, settings)

    assert raised.value.exit_code == 1
    printed = capsys.readouterr().err
    assert "no tables in it" in printed
    assert "alembic upgrade head" in printed


def test_a_programming_error_that_is_not_a_missing_table_is_left_alone(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The guard rail on the guard rail. A real bug must still look like one."""
    monkeypatch.setattr(cli, "_require_database", lambda _s: asyncio.sleep(0))

    async def real_bug() -> None:
        raise ProgrammingError("SELECT 1", {}, Exception("syntax error at or near FROM"))

    with pytest.raises(ProgrammingError, match="syntax error"):
        cli._run(real_bug, settings)


# --- one command instead of two windows -----------------------------------


def test_up_waits_for_a_service_and_gives_up_rather_than_hanging(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A cold Next.js compile is slow, so the wait has to be patient.

    It also has to end. Blocking forever on a process that died at startup is
    the failure mode this whole command exists to remove, and it would be a
    worse version of it.
    """
    monkeypatch.setattr(cli, "STARTUP_TIMEOUT_SECONDS", 0.3)

    class Refusing:
        @staticmethod
        def get(_url: str, **_: object) -> None:
            raise ConnectionError("not listening")

    assert cli._wait_for("http://127.0.0.1:1/health", Refusing, label="api") is False
    assert "did not answer" in capsys.readouterr().err


def test_up_treats_any_response_as_up() -> None:
    """Including an error response. A 500 means something is listening, and the
    question here is whether the port is answering rather than whether the
    service is happy."""

    class Answering:
        @staticmethod
        def get(_url: str, **_: object) -> str:
            return "500 but listening"

    assert cli._wait_for("http://127.0.0.1:1/health", Answering, label="api") is True


def test_stopping_insists_when_a_child_ignores_the_first_request() -> None:
    """A Next.js dev server ignores terminate often enough that leaving it
    running is the common outcome without the kill."""
    import subprocess

    class Stubborn:
        def __init__(self) -> None:
            self.terminated = False
            self.killed = False

        def poll(self) -> None:
            return None

        def terminate(self) -> None:
            self.terminated = True

        def wait(self, timeout: float | None = None) -> int:
            if not self.killed:
                raise subprocess.TimeoutExpired("npm", timeout or 0)
            return 0

        def kill(self) -> None:
            self.killed = True

    child = Stubborn()
    cli._stop([child])  # type: ignore[list-item]
    assert child.terminated
    assert child.killed
