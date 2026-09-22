"""Command line entry points.

shortlist seed            load config/companies.yaml into the watchlist
shortlist resolve-ats     probe ATS endpoints for every watchlist company
shortlist ingest          one ingestion run
shortlist refilter        re-apply the filters to what is stored, and say what changes
shortlist prepare         tailor a resume, answer sheet and letter for the batch
shortlist fill            open each prepared application and fill it. Never submits.
shortlist track           read replies, classify them, move applications along
shortlist digest          what is new and what has a deadline, as markdown and JSON
shortlist check-profile   validate the master resume and profile, and say what is missing
shortlist report          print the last run
shortlist gmail-auth      the one time Gmail consent flow, read-only scope
shortlist record-fixtures capture live responses over the synthesized ones
shortlist serve           the API, for local development
shortlist up              database, API and dashboard together, in one window
shortlist down            stop what 'up' started, from any window
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import time
import uuid
from collections.abc import Callable, Coroutine
from pathlib import Path
from typing import Annotated, Any

import typer

from shortlist.logging_setup import configure_logging
from shortlist.schema.enums import ApplicationStatus
from shortlist.settings import get_settings

# One connection to a container on the same machine. Long enough for a cold
# start, short enough that a wrong host does not look like a hang.
DB_CONNECT_TIMEOUT_SECONDS = 10.0
# A cold Next.js compile and a Postgres first start are both slow enough to
# look like a hang if the wait is short.
STARTUP_TIMEOUT_SECONDS = 90.0
REPO_ROOT = Path(__file__).resolve().parents[4]

# What 'up' started, so 'down' can stop exactly that and nothing else.
#
# Killing whatever holds a port is the obvious implementation and the wrong one:
# port 3000 is the default for every JavaScript dev server on the machine, and a
# tool that stops "the thing on 3000" will one day stop somebody else's work.
# This file means 'down' only ever stops processes this command started.
RUN_FILE = REPO_ROOT / "var" / "run" / "services.json"

app = typer.Typer(
    add_completion=False,
    no_args_is_help=True,
    help="A personal job pipeline. Never submits an application.",
)


def _boot() -> Any:
    settings = get_settings()
    configure_logging(level=settings.log_level, json_output=settings.log_json)
    return settings


# Strips the credentials out of a SQLAlchemy URL before it is printed.
_CREDENTIALS = re.compile(r"//[^/@]*@")

_DB_DOWN = """
The database at {url} is not accepting connections.

The container is probably still starting, or not running at all. This starts it
and waits until it is actually ready, which plain 'up -d' does not:

    docker compose up -d --wait db
"""

_DB_EMPTY = """
The database is running but has no tables in it, so the migrations have not been
applied to this volume yet:

    uv run alembic upgrade head
"""


def _safe_url(url: str) -> str:
    return _CREDENTIALS.sub("//", url)


class _DatabaseUnavailableError(RuntimeError):
    """The database did not answer before the command started."""


async def _require_database(settings: Any) -> None:
    """Open one connection before the command runs, and fail plainly if it fails.

    Checking up front rather than interpreting an exception afterwards is the
    only reliable way to tell a dead database from anything else the command
    touches. asyncpg reports a refused connection as a plain OSError that
    SQLAlchemy never wraps, and its message names the resolved address on Linux
    and, on Windows, nothing at all: "[WinError 1225] The remote computer
    refused the network connection". There is nothing in there to match on, so
    matching on it was never going to work.
    """
    from sqlalchemy import text as sql_text

    from shortlist.db.session import get_engine

    engine = get_engine(settings)
    try:
        async with asyncio.timeout(DB_CONNECT_TIMEOUT_SECONDS), engine.connect() as connection:
            await connection.execute(sql_text("SELECT 1"))
    except Exception as exc:
        raise _DatabaseUnavailableError(str(exc)) from exc


def _run(main: Callable[[], Coroutine[Any, Any, None]], settings: Any) -> None:
    """Run a command, and turn the two database failures a person actually hits
    into a few lines each instead of two hundred.

    Both are constant on a laptop: the container is not up yet, or a fresh
    volume has no tables. Everything else re-raises untouched, because a
    traceback for a real bug is information and swallowing it would be worse
    than the noise.
    """
    from sqlalchemy.exc import ProgrammingError

    def _fail(message: str, exc: BaseException) -> None:
        typer.secho(message, fg=typer.colors.RED, err=True)
        raise typer.Exit(1) from exc

    async def guarded() -> None:
        await _require_database(settings)
        await main()

    try:
        asyncio.run(guarded())
    except _DatabaseUnavailableError as exc:
        _fail(_DB_DOWN.format(url=_safe_url(settings.database_url)), exc)
    except ProgrammingError as exc:
        if "does not exist" not in str(exc):
            raise
        _fail(_DB_EMPTY, exc)


def _compose_down(settings: Any) -> None:
    """Stop the database container, keeping its volume.

    ``stop`` rather than ``down``, because ``down`` removes the container and,
    depending on how it was written, can take the volume with it. Everything the
    pipeline has ever found lives in that volume.
    """
    docker = shutil.which("docker")
    if docker is None:
        typer.secho(
            "docker is not on PATH, so the database container was left alone.",
            fg=typer.colors.YELLOW,
        )
        return
    result = subprocess.run(  # noqa: S603 - argv is fixed and the binary is which-resolved
        [docker, "compose", "stop", "db"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode == 0:
        typer.echo("database   stopped, its data kept")
    else:
        typer.secho(
            f"could not stop the database container:\n{result.stderr.strip()}",
            fg=typer.colors.YELLOW,
            err=True,
        )
    del settings


def _compose_up(settings: Any) -> None:
    """Start the database container and wait until it accepts connections.

    Plain ``up -d`` returns as soon as the container starts, which is several
    seconds before Postgres is listening, and every command run in that gap
    fails in a way that reads like the code is broken.
    """
    docker = shutil.which("docker")
    if docker is None:
        typer.secho(
            "docker is not on PATH, so the database container cannot be started here. "
            f"Point SHORTLIST_DATABASE_URL at a database that is already running "
            f"(currently {_safe_url(settings.database_url)}).",
            fg=typer.colors.YELLOW,
        )
        return
    typer.echo("database   starting")
    result = subprocess.run(  # noqa: S603 - argv is fixed and the binary is which-resolved
        [docker, "compose", "up", "-d", "--wait", "db"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        detail = (result.stderr or result.stdout or "").strip()[:400]
        typer.secho(f"database   could not start:\n{detail}", fg=typer.colors.RED, err=True)
        raise typer.Exit(1)
    typer.echo("database   ready")


def _migrate() -> None:
    """Apply migrations. Cheap when there is nothing to do, and it removes the
    other failure that reads as a crash: a fresh volume with no tables in it."""
    result = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        detail = (result.stderr or result.stdout or "").strip()[-600:]
        typer.secho(f"migrations failed:\n{detail}", fg=typer.colors.RED, err=True)
        raise typer.Exit(1)
    typer.echo("schema     up to date")


def _port_in_use(host: str, port: int) -> bool:
    """Whether something is already listening there."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.settimeout(0.5)
        return probe.connect_ex((host, port)) == 0


def _refuse_busy_port(host: str, port: int, *, label: str, flag: str) -> None:
    """Stop before starting a child that will lose a race it cannot win.

    Without this the child starts, fails with EADDRINUSE, and the wait below
    succeeds anyway because something is listening on that port: whatever was
    already there. The command then prints a URL pointing at a stale server from
    an earlier session, which is worse than not starting at all.
    """
    if not _port_in_use(host, port):
        return
    # netstat rather than Get-NetTCPConnection. The cmdlet is cleaner to read and
    # it misses things: it returned nothing for a Next.js server that had the
    # port, because next binds [::]:3000 and the state filter did not match.
    # netstat shows every socket on the port whatever its family or state, and it
    # exists on every Windows since forever.
    typer.secho(
        f"\nSomething is already listening on port {port}, so {label} was not started.\n\n"
        f"Usually that is {label} left running in another window. Closing that window is the\n"
        f"simplest fix. Otherwise find the process id:\n\n"
        f"    netstat -ano | findstr :{port}\n\n"
        f"The number in the last column is the process id. Stop it with:\n\n"
        f"    Stop-Process -Id <that number>\n\n"
        f"Then run this again. To leave it alone and use another port: {flag} {port + 1}",
        fg=typer.colors.RED,
        err=True,
    )
    raise typer.Exit(1)


def _wait_for(
    url: str, httpx: Any, *, label: str, child: subprocess.Popen[bytes] | None = None
) -> bool:
    """Poll until it answers.

    Any response counts, including an error one: the question here is whether
    the port is answering, not whether the service is happy, and the caller has
    already established that nothing else was on that port before it started.

    A child that exits ends the wait immediately. Sitting out the full timeout
    on a process that is already gone is the hang this command exists to remove.
    """
    deadline = time.monotonic() + STARTUP_TIMEOUT_SECONDS
    while time.monotonic() < deadline:
        if child is not None and child.poll() is not None:
            typer.secho(
                f"\n{label} exited before it started listening. Its output is above.",
                fg=typer.colors.RED,
                err=True,
            )
            return False
        try:
            httpx.get(url, timeout=2.0)
        except Exception:  # noqa: BLE001 - not listening yet is the normal case here
            time.sleep(0.5)
        else:
            return True
    typer.secho(
        f"{label} did not answer at {url} within {STARTUP_TIMEOUT_SECONDS:.0f}s",
        fg=typer.colors.RED,
        err=True,
    )
    return False


def _start_dashboard(web_port: int, api_url: str, httpx: Any) -> subprocess.Popen[bytes] | None:
    """Start the Next.js dev server, or say plainly why it was skipped.

    A missing dashboard is not a reason to take the API down with it: the CLI
    works without it, and "npm install has never been run here" should read as a
    note rather than a crash.
    """
    web_dir = REPO_ROOT / "web"
    # Resolved rather than named. On Windows npm is npm.cmd, which a bare "npm"
    # does not find without a shell, and reaching for shell=True to paper over
    # that is how an argument becomes a command.
    npm = shutil.which("npm")
    if not (web_dir / "node_modules").exists():
        typer.secho(
            f"\ndashboard  not installed. Run 'npm install' in {web_dir} once, then start "
            f"this again. The API is up in the meantime.",
            fg=typer.colors.YELLOW,
        )
        return None
    if npm is None:
        typer.secho(
            "\ndashboard  npm is not on PATH, so it was not started. The API is up.",
            fg=typer.colors.YELLOW,
        )
        return None

    typer.echo(f"dashboard  starting on http://localhost:{web_port}")
    child = subprocess.Popen(  # noqa: S603 - fixed argv, which-resolved binary, no shell
        [npm, "run", "dev", "--", "--port", str(web_port)],
        cwd=web_dir,
        env={**os.environ, "SHORTLIST_API_URL": api_url},
    )
    if _wait_for(f"http://localhost:{web_port}", httpx, label="the dashboard", child=child):
        typer.secho(f"\n  Open http://localhost:{web_port}\n", fg=typer.colors.CYAN, bold=True)
    return child


def _stop(children: list[subprocess.Popen[bytes]]) -> None:
    """Ask, then insist. A Next.js dev server ignores the first request often
    enough that leaving it running is the common outcome without the kill."""
    for child in children:
        if child.poll() is None:
            child.terminate()
    for child in children:
        try:
            child.wait(timeout=10)
        except subprocess.TimeoutExpired:
            child.kill()


@app.command()
def seed() -> None:
    """Load config/companies.yaml into the watchlist table."""
    settings = _boot()

    async def run() -> None:

        from shortlist.db.session import dispose_engine, session_scope
        from shortlist.pipeline.targets import load_seed_companies, seed_watchlist

        companies = load_seed_companies(Path(settings.config_dir) / "companies.yaml")
        async with session_scope(settings) as session:
            written = await seed_watchlist(session, companies)
        typer.echo(f"{len(companies)} companies in the seed file, {written} added to the watchlist")
        await dispose_engine(settings)

    _run(run, settings)


@app.command(name="resolve-ats")
def resolve_ats(
    replay: Annotated[
        Path | None,
        typer.Option(help="Serve recorded fixtures from this directory instead of the network"),
    ] = None,
    include_yc: Annotated[
        bool,
        typer.Option(
            help=(
                "Resolve the Y Combinator company list too: AI, ML, data and infrastructure "
                "startups with five or more people, each turned into its own ATS board. On by "
                "default because a job search that skips startups skips most of the market "
                "that hires at four years. --no-include-yc for the watchlist alone."
            )
        ),
    ] = True,
    force: Annotated[
        bool, typer.Option(help="Ignore the cache and re-probe every company")
    ] = False,
) -> None:
    """Probe ATS endpoints for every watchlist company and cache the result.

    The first run with the Y Combinator list takes a while, because several
    hundred companies are each probed against up to twelve endpoints at the
    per domain rate limit. Results are cached, so the second run is fast and
    only new companies are probed.
    """
    settings = _boot()

    async def run() -> None:
        from sqlalchemy import select
        from sqlmodel import col

        from shortlist.adapters.startup import (
            YCombinatorCompanyAdapter,
            companies_to_resolver_input,
        )
        from shortlist.db.models import TargetCompanyRow
        from shortlist.db.session import dispose_engine, session_scope
        from shortlist.resolver import AtsResolver
        from shortlist.testing import ReplayTransport, load_routes

        transport = ReplayTransport(load_routes(replay), strict=False) if replay else None

        async with session_scope(settings) as session:
            rows = (
                (
                    await session.execute(
                        select(TargetCompanyRow).where(col(TargetCompanyRow.active).is_(True))
                    )
                )
                .scalars()
                .all()
            )
            batch: list[tuple[str, str | None, str | None]] = [
                (row.company_raw, row.company_domain, row.careers_url) for row in rows
            ]

            if include_yc:
                yc = YCombinatorCompanyAdapter(settings=settings, transport=transport)
                companies = await yc.companies()
                typer.echo(f"Y Combinator: {len(companies)} matching companies")
                batch.extend(companies_to_resolver_input(companies))

            resolver = AtsResolver(session, settings=settings, transport=transport)
            try:
                results = [
                    await resolver.resolve(name, domain=domain, careers_url=careers, force=force)
                    for name, domain, careers in batch
                ]
            finally:
                await resolver.aclose()

        resolved = [r for r in results if r.resolved]
        inconclusive = [r for r in results if r.inconclusive and not r.resolved]
        by_vendor: dict[str, int] = {}
        for item in resolved:
            key = item.vendor.value if item.vendor else "unknown"
            by_vendor[key] = by_vendor.get(key, 0) + 1

        typer.echo(
            f"{len(resolved)} of {len(results)} resolved, "
            f"{len(inconclusive)} inconclusive and not cached"
        )
        for vendor, count in sorted(by_vendor.items(), key=lambda kv: -kv[1]):
            typer.echo(f"  {vendor:<18} {count}")
        for item in inconclusive:
            typer.echo(f"  inconclusive: {item.company_raw}")
        await dispose_engine(settings)

    _run(run, settings)


@app.command()
def ingest(
    replay: Annotated[
        Path | None,
        typer.Option(help="Serve recorded fixtures from this directory instead of the network"),
    ] = None,
    trigger: Annotated[str, typer.Option(help="What started this run")] = "manual",
    json_report: Annotated[Path | None, typer.Option(help="Write the run report here")] = None,
) -> None:
    """Run the pipeline once: fetch, normalize, dedupe, extract, filter, score."""
    settings = _boot()

    async def run() -> None:
        from shortlist.db.session import dispose_engine, session_scope
        from shortlist.pipeline.ingest import IngestionPipeline
        from shortlist.testing import ReplayTransport, load_messages, load_routes

        transport = None
        gmail_messages = None
        if replay:
            transport = ReplayTransport(load_routes(replay), strict=False)
            gmail_messages = load_messages(replay / "gmail")

        async with session_scope(settings) as session:
            pipeline = IngestionPipeline(session, settings=settings, transport=transport)
            if gmail_messages is not None:
                from shortlist.adapters.email import GmailAlertAdapter

                adapters = await pipeline.build_adapters()
                adapters = [a for a in adapters if a.name != "email_alerts"]
                adapters.append(
                    GmailAlertAdapter(session, settings=settings, messages=gmail_messages)
                )
                pipeline._adapters = adapters  # noqa: SLF001
            report = await pipeline.run(trigger=trigger)

        _print_report(report)
        if json_report:
            json_report.parent.mkdir(parents=True, exist_ok=True)
            json_report.write_text(_report_json(report), encoding="utf-8")
            typer.echo(f"\nwrote {json_report}")
        await dispose_engine(settings)

    _run(run, settings)


@app.command()
def refilter(
    max_years: Annotated[
        int | None,
        typer.Option(help="Try this experience ceiling instead of the one in filters.yaml"),
    ] = None,
    sweep: Annotated[
        bool, typer.Option(help="Print the cost of every ceiling from 2 to 10 and stop")
    ] = False,
    apply: Annotated[
        bool, typer.Option(help="Write the verdicts. Without this nothing is changed")
    ] = False,
) -> None:
    """Re-run the filters over everything already stored, and say what changes.

    Filter thresholds are the settings in this system with the most expensive
    failure mode and the least visible one. Too loose and the day's batch fills
    with jobs he cannot get. Too tight and a job he could have had is deleted
    before he ever sees it, silently, because a rejected posting is stored and
    never surfaced.

    Choosing one by reasoning about it does not work. The honest way is to try
    the number against the market actually in the database and look at what it
    costs, which is what --sweep prints. Nothing is written without --apply.
    """
    settings = _boot()

    async def run() -> None:
        from shortlist.db.session import dispose_engine, session_scope

        async with session_scope(settings) as session:
            postings, state = await _stored_postings(session)
            if not postings:
                typer.echo("nothing stored yet. Run 'shortlist ingest' first.")
            elif sweep:
                _print_ceiling_sweep(postings, settings)
            else:
                await _apply_refilter(
                    session, postings, state, settings, max_years=max_years, write=apply
                )
        await dispose_engine(settings)

    _run(run, settings)


async def _stored_postings(session: Any) -> tuple[list[Any], dict[str, Any]]:
    """Every open posting, rebuilt into the shape the filters expect.

    Also returns what the last verdict was and which postings he has already
    finished with, because re-filtering must never retroactively reject a job
    he already applied to.
    """
    from sqlalchemy import select
    from sqlmodel import col

    from shortlist.db.models import JobPostingRow, PostingSightingRow
    from shortlist.db.repository import row_to_posting
    from shortlist.tracking.state import FINISHED_STATUSES

    rows = list(
        (await session.execute(select(JobPostingRow).where(col(JobPostingRow.closed_at).is_(None))))
        .scalars()
        .all()
    )
    sightings: dict[uuid.UUID, list[Any]] = {}
    for sighting in (await session.execute(select(PostingSightingRow))).scalars().all():
        sightings.setdefault(sighting.job_id, []).append(sighting)

    state = {
        "filtered": {row.id: bool(row.filtered) for row in rows},
        "finished": {row.id for row in rows if ApplicationStatus(row.status) in FINISHED_STATUSES},
    }
    return [row_to_posting(row, sightings.get(row.id, [])) for row in rows], state


def _config_with_ceiling(settings: Any, years: int | None) -> Any:
    """The configured rule set with one number changed, and nothing else."""
    from shortlist.score.config import FilterConfig, FilterRule, load_filter_config

    base = load_filter_config(Path(settings.config_dir) / "filters.yaml")
    if years is None:
        return base
    return FilterConfig(
        rules=tuple(
            FilterRule(
                id=rule.id,
                action=rule.action,
                enabled=rule.enabled,
                reason=(
                    f"asks for more experience than {years} years"
                    if rule.id == "experience_ceiling"
                    else rule.reason
                ),
                params=(
                    {**rule.params, "max_min_years": years}
                    if rule.id == "experience_ceiling"
                    else rule.params
                ),
            )
            for rule in base.rules
        )
    )


def _print_ceiling_sweep(postings: list[Any], settings: Any) -> None:
    """What each experience ceiling would cost, side by side."""
    from shortlist.score.filters import apply_filters

    typer.echo(f"{len(postings)} open postings stored\n")
    typer.echo(f"{'ceiling':>9}  {'surviving':>9}  {'cut here':>9}  {'no years stated':>16}")
    for years in range(2, 11):
        config = _config_with_ceiling(settings, years)
        outcomes = [apply_filters(posting, config) for posting in postings]
        survived = sum(not o.rejected for o in outcomes)
        by_rule = sum(
            1
            for o in outcomes
            if o.rejected and o.rejected_by and o.rejected_by.rule == "experience_ceiling"
        )
        silent = sum(
            1
            for posting, outcome in zip(postings, outcomes, strict=True)
            if not outcome.rejected
            and (posting.requirements is None or posting.requirements.min_years_experience is None)
        )
        typer.echo(f"{years:>9}  {survived:>9}  {by_rule:>9}  {silent:>16}")
    typer.echo(
        "\n'cut here' is how many this rule rejects on its own. 'no years stated' is how many"
        "\nsurvive without naming a number, which this rule never judges either way."
    )


async def _apply_refilter(
    session: Any,
    postings: list[Any],
    state: dict[str, Any],
    settings: Any,
    *,
    max_years: int | None,
    write: bool,
) -> None:
    """Print the difference this filter set would make, and optionally write it."""
    from collections import Counter

    from shortlist.db.repository import PostingRepository
    from shortlist.score.filters import apply_filters

    config = _config_with_ceiling(settings, max_years)
    outcomes = [apply_filters(posting, config) for posting in postings]
    was_filtered: dict[uuid.UUID, bool] = state["filtered"]
    finished: set[uuid.UUID] = state["finished"]

    rejected: Counter[str] = Counter()
    admitted = 0
    protected = 0
    for posting, outcome in zip(postings, outcomes, strict=True):
        before = was_filtered[posting.id]
        if outcome.rejected and not before:
            if posting.id in finished:
                protected += 1
                continue
            rejected[outcome.rejected_by.rule if outcome.rejected_by else "unknown"] += 1
        elif not outcome.rejected and before:
            admitted += 1

    surviving = sum(not outcome.rejected for outcome in outcomes)
    typer.echo(f"{len(postings)} open postings stored")
    typer.echo(f"{sum(was_filtered.values())} filtered before, {len(postings) - surviving} after")
    typer.echo(f"\n{sum(rejected.values())} newly rejected:")
    for rule, count in rejected.most_common():
        typer.echo(f"  {count:>5}  {rule}")
    if admitted:
        typer.echo(f"\n{admitted} would come back in.")
    if protected:
        typer.echo(f"\n{protected} already applied to or skipped, left alone either way.")

    if not write:
        typer.echo("\nNothing was changed. Pass --apply to write these verdicts.")
        return

    repo = PostingRepository(session)
    for posting, outcome in zip(postings, outcomes, strict=True):
        if posting.id in finished:
            continue
        await repo.set_filter_verdict(
            posting.id,
            rule=outcome.rejected_by.rule if outcome.rejected_by else None,
            reason=outcome.rejected_by.reason if outcome.rejected_by else None,
            flags=[flag.model_dump(mode="json") for flag in outcome.flags],
        )
    await session.commit()
    typer.echo("\nWritten. Run 'shortlist prepare --force' to rebuild the batch.")


@app.command()
def report(limit: Annotated[int, typer.Option(help="How many runs to show")] = 5) -> None:
    """Print recent ingestion runs."""
    settings = _boot()

    async def run() -> None:
        from sqlalchemy import select
        from sqlmodel import col

        from shortlist.db.models import AdapterRunRow, IngestionRunRow
        from shortlist.db.session import dispose_engine, session_scope

        async with session_scope(settings) as session:
            runs = (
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
            for run_row in runs:
                typer.echo(
                    f"\n{run_row.started_at:%Y-%m-%d %H:%M} {run_row.status:<10} "
                    f"trigger={run_row.trigger}"
                )
                typer.echo(
                    f"  raw {run_row.raw_postings}, new {run_row.new_postings}, "
                    f"merged {run_row.merged_postings}, filtered {run_row.filtered_postings}, "
                    f"scored {run_row.scored_postings}, closed {run_row.closed_postings}"
                )
                adapters = (
                    (
                        await session.execute(
                            select(AdapterRunRow).where(col(AdapterRunRow.run_id) == run_row.id)
                        )
                    )
                    .scalars()
                    .all()
                )
                for adapter in sorted(adapters, key=lambda a: -a.postings_returned):
                    note = f" ({adapter.disabled_reason})" if adapter.disabled_reason else ""
                    typer.echo(
                        f"    {adapter.adapter:<18} {adapter.outcome:<10} "
                        f"{adapter.postings_returned:>4} postings  "
                        f"{len(adapter.errors)} errors{note}"
                    )
        await dispose_engine(settings)

    _run(run, settings)


@app.command()
def prepare(
    limit: Annotated[
        int | None,
        typer.Option(help="How many to prepare. Capped by SHORTLIST_DAILY_BATCH_CAP."),
    ] = None,
    batch: Annotated[str | None, typer.Option(help="Batch label; defaults to today")] = None,
    force: Annotated[
        bool, typer.Option(help="Re-prepare postings that already have artifacts")
    ] = False,
    json_report: Annotated[
        Path | None, typer.Option(help="Write the batch report here as JSON")
    ] = None,
) -> None:
    """Prepare the batch: tailored resume, answer sheet and cover letter per posting.

    Prepares. Does not submit anything, and there is no flag that makes it.
    """
    settings = _boot()

    async def run() -> None:
        from shortlist.db.session import dispose_engine, session_scope
        from shortlist.pipeline.prepare import PreparationService

        async with session_scope(settings) as session:
            service = PreparationService(session, settings=settings)
            report_data = await service.prepare_batch(limit=limit, batch_id=batch, force=force)

        typer.echo(
            f"\nbatch {report_data.batch_id}: considered {report_data.considered}, "
            f"prepared {len(report_data.prepared)}, skipped {len(report_data.skipped)}, "
            f"cap {report_data.cap}"
        )
        for item in report_data.prepared:
            score = f"{item.posting.score.total:.0f}" if item.posting.score else "  "
            band = item.posting.score.band.value if item.posting.score else "unscored"
            typer.echo(
                f"  {score:>3} {band:<8} {item.posting.company_raw or item.posting.company:<24} "
                f"{item.posting.title[:42]:<44} {item.resume.selection.summary.variant_id:<10} "
                f"{item.resume.page_count}pp"
            )
            if item.needs_attention:
                typer.echo(f"        needs you: {', '.join(item.needs_attention)}")
        for skipped in report_data.skipped:
            typer.echo(f"  skipped {skipped.company} {skipped.title}: {skipped.reason[:120]}")
        if report_data.prepared:
            typer.echo(
                "\nNothing here has been submitted. Open each one, read it, and click submit "
                "yourself."
            )
        if json_report is not None:
            json_report.parent.mkdir(parents=True, exist_ok=True)
            json_report.write_text(json.dumps(report_data.as_dict(), indent=2), encoding="utf-8")
            typer.echo(f"report written to {json_report}")
        await dispose_engine(settings)

    _run(run, settings)


@app.command()
def fill(
    limit: Annotated[int, typer.Option(help="How many applications to open")] = 10,
    json_report: Annotated[
        Path | None, typer.Option(help="Write the run report here as JSON")
    ] = None,
) -> None:
    """Open each prepared application in your browser and fill the form.

    Fills, screenshots, and stops. It does not click submit, there is no flag
    that makes it, and the tabs are left open so you can read each one and
    submit it yourself.

    Runs against the Chrome profile in SHORTLIST_BROWSER_PROFILE_DIR, on screen,
    never headless. Use a second profile signed into the ATS accounts you have,
    not your daily one.
    """
    settings = _boot()

    async def run() -> None:
        from shortlist.db.session import dispose_engine, session_scope
        from shortlist.pipeline.fill import FillService, outcome_line

        async with session_scope(settings) as session:
            service = FillService(session, settings=settings)
            report_data = await service.run(limit=limit, json_report=json_report)

        if not report_data.results:
            typer.echo("\nNothing prepared is waiting to be filled. Run 'shortlist prepare' first.")
            await dispose_engine(settings)
            return

        typer.echo(f"\n{len(report_data.results)} applications opened\n")
        for _, company, result in report_data.results:
            typer.echo(outcome_line(company, result.url[:38], result))
            for item in result.attention[:6]:
                label = item.label or item.name
                typer.echo(f"      {label[:40]:<42} {item.reason[:70]}")
        typer.echo(
            "\nNothing was submitted. The tabs are open: read each form, fill in anything "
            "outlined in red, and click submit yourself."
        )
        if json_report is not None:
            typer.echo(f"report written to {json_report}")
        await dispose_engine(settings)

    _run(run, settings)


@app.command()
def track(
    days: Annotated[int, typer.Option(help="How far back to read the inbox")] = 7,
    label: Annotated[
        str | None, typer.Option(help="Gmail label to read; defaults to the whole inbox")
    ] = None,
    json_report: Annotated[Path | None, typer.Option(help="Write the report here")] = None,
) -> None:
    """Read replies to your applications and move them along.

    Read only, on the same Gmail scope everything else uses. It cannot send
    mail, mark anything read, or delete. A message it cannot place goes to a
    review queue rather than being dropped.
    """
    settings = _boot()

    async def run() -> None:
        from shortlist.adapters.email import GmailClient
        from shortlist.db.session import dispose_engine, session_scope
        from shortlist.tracking import GmailWatcher

        client = GmailClient(settings)
        if not client.configured:
            typer.echo(
                "Gmail is not configured. Run 'shortlist gmail-auth' once, then set "
                "SHORTLIST_GMAIL_CLIENT_SECRET_FILE and SHORTLIST_GMAIL_TOKEN_FILE."
            )
            return

        messages = list(client.messages(label=label, days=days))
        async with session_scope(settings) as session:
            report_data = await GmailWatcher(session).run(messages)

        typer.echo(
            f"\n{report_data.seen} messages read, {report_data.already_processed} already "
            f"seen, {report_data.matched} matched, {report_data.queued_for_review} queued for "
            f"review"
        )
        for label_name, count in sorted(report_data.classified.items(), key=lambda kv: -kv[1]):
            typer.echo(f"  {label_name:<24} {count}")
        for line in report_data.transitions:
            typer.echo(f"  moved: {line}")
        if report_data.ghosted:
            typer.echo(f"  {report_data.ghosted} marked ghosted after 21 days of silence")
        if report_data.follow_ups_drafted:
            typer.echo(
                f"  {report_data.follow_ups_drafted} follow up drafts written to the dashboard. "
                f"Nothing was sent; this system cannot send mail."
            )
        for item in report_data.assessments_due:
            typer.echo(f"  ASSESSMENT {item['company']} due {item['due'][:10]}")
        if json_report is not None:
            json_report.parent.mkdir(parents=True, exist_ok=True)
            json_report.write_text(json.dumps(report_data.as_dict(), indent=2), encoding="utf-8")
        await dispose_engine(settings)

    _run(run, settings)


@app.command()
def digest(
    window_hours: Annotated[int, typer.Option(help="How far back counts as new")] = 24,
    out: Annotated[Path, typer.Option(help="Where to write it")] = Path("var/digests"),
    quiet: Annotated[bool, typer.Option(help="Write the files without printing them")] = False,
) -> None:
    """New tier A postings and anything with a deadline on it.

    Written as markdown and JSON rather than emailed, because the Gmail scope is
    read only and nothing here can send. The ingestion workflow uploads both as
    run artifacts and the dashboard shows the same content.
    """
    settings = _boot()

    async def run() -> None:
        from shortlist.db.session import dispose_engine, session_scope
        from shortlist.pipeline.digest import build_digest, write_digest

        async with session_scope(settings) as session:
            built = await build_digest(session, window_hours=window_hours)
        markdown_path, json_path = write_digest(built, out)
        if not quiet:
            typer.echo(built.as_markdown())
        typer.echo(f"written to {markdown_path} and {json_path}")
        await dispose_engine(settings)

    _run(run, settings)


@app.command(name="check-profile")
def check_profile() -> None:
    """Validate the master resume and the profile, and list what is still missing.

    Worth running after any edit to either file. Both are loaded with the same
    validation the pipeline uses, so a tag typo or a locked bullet that does not
    exist shows up here rather than in the middle of a batch.
    """
    settings = _boot()
    from shortlist.answers.library import load_library
    from shortlist.answers.profile import load_eeo_overrides, load_profile
    from shortlist.tailor.master import load_master_resume

    config_dir = Path(settings.config_dir)
    master = load_master_resume(config_dir / "master_resume.yaml", settings=settings)
    profile = load_profile(config_dir / "profile.yaml")
    library = load_library(config_dir / "approved_answers.yaml")

    typer.echo(
        f"master resume: {len(master.all_bullets)} bullets across {len(master.experience)} roles, "
        f"{len(master.summary_variants)} summary variants, "
        f"{sum(len(g.items) for g in master.skills)} skills, "
        f"{len(master.letter_blocks)} letter blocks"
    )
    caps = sum(role.max_bullets for role in master.experience)
    typer.echo(
        f"  at most {caps} bullets fit one resume, so {len(master.all_bullets) - caps} are held in reserve"
    )

    missing = list(profile.personal.missing)
    if profile.authorization.requires_sponsorship_future is None:
        missing.append("authorization.requires_sponsorship_future")
    if not profile.compensation.is_set:
        missing.append("compensation.acceptable_range")
    typer.echo(f"\nprofile: {len(profile.experience_years)} skills with a years answer")
    if missing:
        typer.echo("  fill these in config/profile.yaml, forms ask for them:")
        for name in missing:
            typer.echo(f"    {name}")
    else:
        typer.echo("  nothing missing")
    if profile.authorization.disclosure_reads_as_no_sponsorship:
        typer.echo(
            "  note: requires_sponsorship_future is yes and visa_status_disclosure reads as "
            "no sponsorship needed. That sentence is typed onto forms verbatim. Printed so "
            "the pairing is deliberate rather than left over from the template."
        )

    overrides = load_eeo_overrides(settings.eeo_override_path)
    typer.echo(
        f"\ndemographic questions: {len(overrides)} answered by override, "
        f"{4 - len(overrides)} declined"
    )

    unanswered = library.unanswered
    drafted = [e for e in unanswered if e.answer]
    typer.echo(
        f"\napproved answers: {len(library.entries) - len(unanswered)} of {len(library.entries)} approved"
    )
    for entry in unanswered:
        shape = entry.question_shapes[0] if entry.question_shapes else entry.id
        # A written but unapproved answer is a different job from an empty one:
        # one needs reading, the other needs writing. Both stay out of forms.
        state = "draft, read it" if entry.answer else "empty"
        typer.echo(f"    {entry.id:<26} {state:<14} {shape}")
    if drafted:
        typer.echo(
            f"  {len(drafted)} written and waiting on you. Nothing goes onto a form until "
            "its approved flag says true."
        )


@app.command(name="gmail-auth")
def gmail_auth() -> None:
    """Run the one time Gmail consent flow. Read-only scope, permanently."""
    settings = _boot()
    from shortlist.adapters.email import GMAIL_SCOPES, GmailClient

    typer.echo(f"Requesting scopes: {', '.join(GMAIL_SCOPES)}")
    typer.echo("This system has no send scope and cannot mail anything.")
    path = GmailClient(settings).authorize_interactive()
    typer.echo(f"Token written to {path}. It is gitignored; keep it that way.")


@app.command(name="record-fixtures")
def record_fixtures(
    adapter: Annotated[str, typer.Option(help="Adapter name, for example greenhouse")],
    target: Annotated[str, typer.Option(help="Board token, company or query")],
    out: Annotated[Path, typer.Option(help="Fixture directory")] = Path("tests/fixtures"),
) -> None:
    """Capture a live response over the synthesized fixture.

    Run this the first time the system has network access. Once every fixture
    has been re-recorded the adapter tests become a real shape check.
    """
    settings = _boot()

    async def run() -> None:
        import httpx

        from shortlist.adapters.http import HttpClient
        from shortlist.adapters.ratelimit import RateLimitPolicy

        urls = {
            "greenhouse": f"https://boards-api.greenhouse.io/v1/boards/{target}/jobs?content=true",
            "lever": f"https://api.lever.co/v0/postings/{target}?mode=json",
            "ashby": f"https://api.ashbyhq.com/posting-api/job-board/{target}?includeCompensation=true",
            "workable": f"https://apply.workable.com/api/v1/widget/accounts/{target}?details=true",
            "smartrecruiters": f"https://api.smartrecruiters.com/v1/companies/{target}/postings",
            "recruitee": f"https://{target}.recruitee.com/api/offers/",
            "remotive": f"https://remotive.com/api/remote-jobs?category={target}",
            "remoteok": "https://remoteok.com/api",
            "arbeitnow": "https://arbeitnow.com/api/job-board-api",
            "himalayas": "https://himalayas.app/jobs/api?limit=100&offset=0",
            "ycombinator": "https://api.ycombinator.com/v0.1/companies?page=1",
        }
        url = urls.get(adapter)
        if url is None:
            typer.echo(f"no recording URL for adapter {adapter!r}. Known: {sorted(urls)}")
            raise typer.Exit(code=2)

        client = HttpClient(
            source_name=f"record:{adapter}",
            policy=RateLimitPolicy(min_interval_seconds=2.0, max_concurrency=1),
            settings=settings,
        )
        try:
            response: httpx.Response = await client.request("GET", url, expect_json=False)
        finally:
            await client.aclose()

        destination = out / adapter / f"{target or 'index'}.json"
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_text(response.text, encoding="utf-8")
        typer.echo(f"recorded {len(response.text)} bytes from {url}")
        typer.echo(f"wrote {destination}")

    _run(run, settings)


@app.command()
def serve(
    host: str = "127.0.0.1",
    port: int = 8000,
    reload: bool = False,
) -> None:
    """Run the API locally."""
    _boot()
    import uvicorn

    uvicorn.run("shortlist.api.main:app", host=host, port=port, reload=reload)


@app.command()
def up(  # noqa: PLR0917 - typer declares options positionally
    host: Annotated[str, typer.Option(help="Interface the API listens on")] = "127.0.0.1",
    port: Annotated[int, typer.Option(help="Port the API listens on")] = 8000,
    web_port: Annotated[int, typer.Option(help="Port the dashboard listens on")] = 3000,
    web: Annotated[bool, typer.Option(help="Also start the dashboard")] = True,
    db: Annotated[
        bool, typer.Option(help="Start the local container. Off when the database is elsewhere")
    ] = True,
    migrate: Annotated[bool, typer.Option(help="Apply migrations before starting")] = True,
) -> None:
    """Start everything: database, API and dashboard, in this one window.

    The pieces of this system are a Postgres container, an API and a Next.js
    app, and each of the three has to be running for the dashboard to show
    anything. Run by hand that is two terminals, an environment variable and an
    order to remember, and forgetting any part of it produces "the API is not
    answering", which says what broke and not which of the four things caused
    it. This is one command instead.

    Ctrl+C stops all of it.
    """
    settings = _boot()
    import httpx

    if db:
        _compose_up(settings)
    if migrate:
        _migrate()

    _refuse_busy_port(host, port, label="the API", flag="--port")
    if web:
        _refuse_busy_port("127.0.0.1", web_port, label="the dashboard", flag="--web-port")

    children: list[subprocess.Popen[bytes]] = []
    try:
        typer.echo(f"api        starting on http://{host}:{port}")
        children.append(
            subprocess.Popen(  # noqa: S603 - fixed argv, no shell
                [
                    sys.executable,
                    "-m",
                    "uvicorn",
                    "shortlist.api.main:app",
                    "--host",
                    host,
                    "--port",
                    str(port),
                ],
                cwd=REPO_ROOT,
            )
        )
        api_url = f"http://{host}:{port}"
        if not _wait_for(f"{api_url}/health", httpx, label="the API", child=children[-1]):
            _stop(children)
            raise typer.Exit(1)
        typer.echo("api        ready")

        if web:
            dashboard = _start_dashboard(web_port, api_url, httpx)
            if dashboard is not None:
                children.append(dashboard)

        _record_services(children, api_port=port, web_port=web_port if web else None)
        typer.echo("Ctrl+C to stop everything, or 'uv run shortlist down' from another window.\n")
        while True:
            for child in children:
                if child.poll() is not None:
                    # Reported as "stopped", not "exited with code 0". npm
                    # returns 0 even when the server underneath it failed to
                    # start, so the number says nothing and printing it as if it
                    # did sends you looking in the wrong place.
                    typer.secho(
                        "\nOne of the services stopped, so the rest are being stopped too. "
                        "Its own output is above.",
                        fg=typer.colors.RED,
                        err=True,
                    )
                    _stop(children)
                    _clear_services()
                    raise typer.Exit(1)
            time.sleep(0.5)
    except KeyboardInterrupt:
        typer.echo("\nstopping")
        _stop(children)
        _clear_services()
        typer.echo("stopped. The database container is still up; 'docker compose stop' ends it.")


def _record_services(
    children: list[subprocess.Popen[bytes]], *, api_port: int, web_port: int | None
) -> None:
    """Write down what was started, so another window can stop it.

    Best effort. A failure here costs the convenience of 'shortlist down' and
    nothing else, so it never interrupts a working server.
    """
    with contextlib.suppress(OSError):
        RUN_FILE.parent.mkdir(parents=True, exist_ok=True)
        RUN_FILE.write_text(
            json.dumps(
                {
                    "pids": [child.pid for child in children],
                    "api_port": api_port,
                    "web_port": web_port,
                    "started_at": time.time(),
                },
                indent=2,
            ),
            encoding="utf-8",
        )


def _clear_services() -> None:
    with contextlib.suppress(OSError):
        RUN_FILE.unlink(missing_ok=True)


def _still_running(pid: int) -> bool:
    """Whether this process id is alive, without signalling it.

    On POSIX, signal 0 is the documented way to ask. On Windows os.kill with 0
    raises for a live process as readily as a dead one, so the question is put
    to the operating system through tasklist instead.
    """
    if os.name == "nt":
        tasklist = shutil.which("tasklist")
        if tasklist is None:
            return True
        result = subprocess.run(  # noqa: S603 - fixed argv, no shell
            [tasklist, "/FI", f"PID eq {pid}", "/NH"],
            capture_output=True,
            text=True,
            check=False,
        )
        return str(pid) in result.stdout
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _end(pid: int) -> bool:
    """Ask the process to stop, then insist. True if it is gone afterwards."""
    if not _still_running(pid):
        return True
    try:
        if os.name == "nt":
            taskkill = shutil.which("taskkill")
            if taskkill is None:
                return False
            # /T because the dashboard is npm with a node server underneath it,
            # and stopping the parent alone leaves the port held.
            subprocess.run(  # noqa: S603 - fixed argv, no shell
                [taskkill, "/PID", str(pid), "/T", "/F"],
                capture_output=True,
                check=False,
            )
        else:
            os.kill(pid, signal.SIGTERM)
            for _ in range(20):
                if not _still_running(pid):
                    break
                time.sleep(0.25)
            if _still_running(pid):
                os.kill(pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError, OSError):
        return not _still_running(pid)
    time.sleep(0.4)
    return not _still_running(pid)


def _report_busy_ports(state: dict[str, Any]) -> None:
    """Say which of the two ports is still held, after stopping what we started.

    The file is what this command acts on; the port is what he experiences. When
    they disagree, something outside this tool has the port and the only useful
    answer is how to find it.
    """
    for port, label, flag in (
        (int(state.get("api_port") or 8000), "the API", "--port"),
        (int(state.get("web_port") or 3000), "the dashboard", "--web-port"),
    ):
        if not _port_in_use("127.0.0.1", port):
            continue
        typer.secho(
            f"\nPort {port} is still busy, so something this command did not start is "
            f"holding it ({label}'s port).\n"
            f"Find it with:\n\n"
            f"    netstat -ano | findstr :{port}\n\n"
            f"and stop that process id, or start on another port with {flag}.",
            fg=typer.colors.YELLOW,
            err=True,
        )


@app.command()
def down(
    database: Annotated[bool, typer.Option(help="Also stop the Postgres container")] = False,
) -> None:
    """Stop the API and dashboard that 'shortlist up' started.

    Only those. It works from a file 'up' writes rather than from whatever holds
    the port, because port 3000 is the default for every JavaScript dev server
    on the machine and a command that stops "the thing on 3000" will eventually
    stop somebody else's work.

    The cost of that choice is that it cannot help with a server started before
    this command existed, or one started by hand. For those it says which port
    is still busy and how to find the process, which is the same answer 'up'
    gives.
    """
    settings = _boot()

    state: dict[str, Any] = {}
    if RUN_FILE.exists():
        try:
            state = json.loads(RUN_FILE.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            state = {}

    pids = [int(pid) for pid in state.get("pids", [])]
    stopped = 0
    stubborn: list[int] = []
    for pid in pids:
        if not _still_running(pid):
            continue
        if _end(pid):
            stopped += 1
        else:
            stubborn.append(pid)

    _clear_services()

    if stopped:
        typer.echo(f"stopped {stopped} service{'' if stopped == 1 else 's'}")
    elif not pids:
        typer.echo("nothing recorded as running")
    else:
        typer.echo("everything that was recorded had already stopped")

    if stubborn:
        typer.secho(
            f"could not stop: {', '.join(str(pid) for pid in stubborn)}",
            fg=typer.colors.YELLOW,
            err=True,
        )

    # Whatever the file said, the ports are the thing that actually matters.
    _report_busy_ports(state)

    if database:
        _compose_down(settings)


def _print_report(report: Any) -> None:
    from shortlist.pipeline.ingest import RunReport

    assert isinstance(report, RunReport)
    line = "=" * 74
    typer.echo(
        f"\n{line}\nRUN {report.run_id}  {report.status.value}  "
        f"{report.duration_seconds:.1f}s\n{line}"
    )

    typer.echo("\nADAPTERS")
    for entry in sorted(report.adapters, key=lambda a: (-a["postings"], a["adapter"])):
        note = f"  {entry['disabled_reason']}" if entry["disabled_reason"] else ""
        typer.echo(
            f"  {entry['adapter']:<16} {entry['outcome']:<10} "
            f"{entry['postings']:>4} postings  {entry['requests']:>3} req  "
            f"{entry['seconds']:>5.1f}s  {entry['error_count']} err{note}"
        )

    typer.echo(
        "\nPOSTINGS"
        f"\n  raw returned          {report.raw_postings}"
        f"\n  collapsed in batch    {report.collapsed_in_batch}   (same req from two sources this run)"
        f"\n  unique after dedupe   {report.unique_postings}"
        f"\n  new to the database   {report.new_postings}"
        f"\n  merged into existing  {report.merged_postings}   (seen in an earlier run)"
        f"\n  reposts               {report.reposts_detected}"
        f"\n  agency flagged        {report.agency_flagged}"
        f"\n  closed                {report.closed_postings}"
    )

    typer.echo(f"\nHARD FILTERS  {report.filtered} rejected, {report.scored} survived to scoring")
    for rule, count in sorted(report.rejections_by_rule.items(), key=lambda kv: -kv[1]):
        typer.echo(f"  reject  {rule:<26} {count}")
    for rule, count in sorted(report.flags_by_rule.items(), key=lambda kv: -kv[1]):
        typer.echo(f"  flag    {rule:<26} {count}")

    if report.score_values:
        values = sorted(report.score_values)
        typer.echo(
            f"\nSCORE DISTRIBUTION  n={len(values)}  "
            f"min {values[0]:.0f}  p25 {_q(values, 0.25):.0f}  median {_q(values, 0.5):.0f}  "
            f"p75 {_q(values, 0.75):.0f}  max {values[-1]:.0f}"
        )
        for band in ("tier_a", "tier_b", "tier_c", "archive"):
            count = report.band_counts.get(band, 0)
            bar = "#" * min(50, count)
            typer.echo(f"  {band:<9} {count:>4}  {bar}")

    typer.echo(
        f"\nEXTRACTION  {report.extraction.get('provider')}  "
        f"performed {report.extraction.get('performed')}  "
        f"cached {report.extraction.get('cached')}  "
        f"skipped short {report.extraction.get('skipped_short')}  "
        f"failed {report.extraction.get('failed')}"
    )
    typer.echo(f"EMBEDDINGS  {report.embedding_model}")
    if report.enrichment:
        e = report.enrichment
        typer.echo(
            f"ENRICHMENT  partial postings considered {e.get('considered', 0)}  "
            f"filled from an ATS board {e.get('via_ats', 0)}  "
            f"from a careers page {e.get('via_careers', 0)}  "
            f"no source found {e.get('unresolvable', 0)}"
        )

    if report.source_refusals:
        typer.echo(f"\nWHAT SOURCES REFUSED  ({len(report.source_refusals)})")
        grouped: dict[tuple[str, str], int] = {}
        for refusal in report.source_refusals:
            key = (refusal["adapter"], refusal["kind"])
            grouped[key] = grouped.get(key, 0) + 1
        for (adapter_name, kind), count in sorted(grouped.items(), key=lambda kv: -kv[1]):
            typer.echo(f"  {adapter_name:<16} {kind:<26} {count}")
        for refusal in report.source_refusals[:10]:
            typer.echo(
                f"    {refusal['adapter']}: {refusal['kind']} "
                f"{refusal.get('target') or ''} {refusal['message'][:110]}"
            )


def _q(values: list[float], fraction: float) -> float:
    if not values:
        return 0.0
    index = min(len(values) - 1, max(0, round(fraction * (len(values) - 1))))
    return values[index]


def _report_json(report: Any) -> str:
    payload = {
        "run_id": report.run_id,
        "status": report.status.value,
        "started_at": report.started_at.isoformat(),
        "finished_at": report.finished_at.isoformat() if report.finished_at else None,
        "duration_seconds": round(report.duration_seconds, 2),
        "raw_postings": report.raw_postings,
        "collapsed_in_batch": report.collapsed_in_batch,
        "unique_postings": report.unique_postings,
        "new_postings": report.new_postings,
        "merged_postings": report.merged_postings,
        "reposts_detected": report.reposts_detected,
        "agency_flagged": report.agency_flagged,
        "closed_postings": report.closed_postings,
        "filtered": report.filtered,
        "scored": report.scored,
        "rejections_by_rule": report.rejections_by_rule,
        "flags_by_rule": report.flags_by_rule,
        "band_counts": report.band_counts,
        "score_values": [round(v, 2) for v in report.score_values],
        "adapters": report.adapters,
        "source_refusals": report.source_refusals,
        "enrichment": report.enrichment,
        "extraction": report.extraction,
        "embedding_model": report.embedding_model,
    }
    return json.dumps(payload, indent=2, default=str) + "\n"


if __name__ == "__main__":
    app()
