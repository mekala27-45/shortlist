"""Launching the browser, against the user's own profile.

Two ways in, and they are deliberately not the same function.

``user_session`` is the real one. It opens a persistent context against a Chrome
profile the user has already signed into, so the ATS accounts he has are simply
there, and it is never headless: he needs to watch what it does, and a driver
nobody watches is a driver nobody notices going wrong. There is no headless
parameter on this path at all.

``test_session`` is for the suite. It is ephemeral, headless, and points at
saved copies of real forms. You cannot test a fill driver by submitting real
applications, so the only way this code gets exercised is against static pages,
and the only way that stays honest is if the test path is obviously separate
from the one that touches a real employer.

Neither path spoofs anything. The user agent is Chrome's own, because it is
Chrome. Nothing rotates a proxy, nothing evades a bot check, and if a site does
not want this, the answer is the email adapter or a manual application.
"""

from __future__ import annotations

import os
import shutil
import sys
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from shortlist.logging_setup import get_logger
from shortlist.settings import Settings, get_settings

if TYPE_CHECKING:  # pragma: no cover - typing only
    from playwright.async_api import BrowserContext, Page

log = get_logger(__name__)

VIEWPORT = {"width": 1400, "height": 1000}
DEFAULT_TIMEOUT_MS = 20_000
NAVIGATION_TIMEOUT_MS = 45_000


class BrowserUnavailableError(RuntimeError):
    """Playwright is not installed, or no browser is reachable."""


def _require_playwright() -> Any:
    try:
        from playwright.async_api import async_playwright  # noqa: PLC0415
    except ImportError as exc:  # pragma: no cover - exercised by the message, not the path
        msg = (
            "the fill driver needs Playwright, which is an optional extra because the "
            "ingestion cron does not need a browser. Install it with "
            "'uv sync --extra browser' and then 'uv run playwright install chromium'."
        )
        raise BrowserUnavailableError(msg) from exc
    return async_playwright


# The command names each channel uses where it puts itself on PATH at all.
_CHANNEL_COMMANDS: dict[str, tuple[str, ...]] = {
    "chrome": ("google-chrome", "google-chrome-stable", "chrome"),
    "msedge": ("microsoft-edge", "microsoft-edge-stable", "msedge"),
}
# Where the installers actually put it on the two platforms that ignore PATH.
_WINDOWS_ROOTS = ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA")
_WINDOWS_SUFFIX = {
    "chrome": Path("Google/Chrome/Application/chrome.exe"),
    "msedge": Path("Microsoft/Edge/Application/msedge.exe"),
}
_MACOS_PATH = {
    "chrome": Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"),
    "msedge": Path("/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge"),
}


def find_channel(
    channel: str,
    *,
    platform: str | None = None,
    environ: Mapping[str, str] | None = None,
) -> str | None:
    """Where this channel is installed, or None. Deliberately not which() alone.

    Chrome and Edge put themselves on PATH on Linux and nowhere near it on
    Windows and macOS. A which() check therefore reports "not installed" on
    exactly the two platforms where the browser is most likely to be sitting
    there, and the driver quietly falls back to bundled Chromium. That fallback
    has none of the user's sessions in it, so every application hits a login
    wall, and a login wall reads as a problem with the employer's site rather
    than with how the browser was launched.

    The path is evidence of installation and gets logged. It is not passed to
    Playwright, which resolves a channel better than this can.

    ``platform`` and ``environ`` are injectable so the suite can check the
    Windows and macOS branches from wherever it happens to be running, which is
    the only way those branches are ever exercised.
    """
    for command in _CHANNEL_COMMANDS[channel]:
        if found := shutil.which(command):
            return found

    system = platform if platform is not None else sys.platform
    env = environ if environ is not None else os.environ
    if system == "win32":
        for variable in _WINDOWS_ROOTS:
            root = env.get(variable)
            if root and (candidate := Path(root) / _WINDOWS_SUFFIX[channel]).exists():
                return str(candidate)
        return None
    if system == "darwin":
        candidate = _MACOS_PATH[channel]
        return str(candidate) if candidate.exists() else None
    return None


@dataclass(frozen=True, slots=True)
class LaunchPlan:
    """What was decided about how to launch, so it can be logged and asserted."""

    profile_dir: Path | None
    channel: str | None
    executable_path: str | None
    headless: bool
    reason: str


def plan_user_launch(settings: Settings) -> LaunchPlan:
    """Work out how to open the user's browser, and say why.

    A real Chrome is preferred over bundled Chromium: the point of the persistent
    profile is the sessions already in it, and those live in Chrome. Bundled
    Chromium is the fallback, and it is worth knowing which one ran, because a
    login wall on every application usually means the wrong one did.
    """
    profile = Path(settings.browser_profile_dir) if settings.browser_profile_dir else None
    if profile is None:
        msg = (
            "SHORTLIST_BROWSER_PROFILE_DIR is not set. Create a second Chrome profile, sign "
            "in to the ATS accounts you already have, and point this at that profile "
            "directory. Do not point it at your daily profile."
        )
        raise BrowserUnavailableError(msg)

    for channel in ("chrome", "msedge"):
        if found := find_channel(channel):
            return LaunchPlan(profile, channel, None, False, f"found {channel} at {found}")
    return LaunchPlan(
        profile,
        None,
        None,
        False,
        "no installed Chrome found, falling back to the bundled Chromium. Sessions in your "
        "Chrome profile may not be available to it.",
    )


@asynccontextmanager
async def user_session(settings: Settings | None = None) -> AsyncIterator[BrowserContext]:
    """The real path: the user's own profile, on screen, never headless."""
    resolved = settings or get_settings()
    plan = plan_user_launch(resolved)
    assert plan.profile_dir is not None
    plan.profile_dir.mkdir(parents=True, exist_ok=True)

    async_playwright = _require_playwright()
    log.info(
        "browser.launching",
        profile=str(plan.profile_dir),
        channel=plan.channel or "bundled chromium",
        headless=False,
        detail=plan.reason,
    )
    async with async_playwright() as playwright:
        context = await playwright.chromium.launch_persistent_context(
            str(plan.profile_dir),
            headless=False,
            channel=plan.channel,
            viewport=VIEWPORT,
            accept_downloads=False,
            # No launch arguments. The flags that usually appear here exist to
            # hide automation from bot detection, and this system does not do
            # that: if a site does not want automated access, the answer is the
            # email adapter or applying by hand.
            args=[],
        )
        context.set_default_timeout(DEFAULT_TIMEOUT_MS)
        context.set_default_navigation_timeout(NAVIGATION_TIMEOUT_MS)
        try:
            yield context
        finally:
            # The tabs stay open on purpose: the user reviews and submits them.
            # Closing the context here would take the work away.
            log.info("browser.leaving_tabs_open", tabs=len(context.pages))


@asynccontextmanager
async def test_session() -> AsyncIterator[BrowserContext]:
    """The suite's path: ephemeral, headless, static pages only."""
    async_playwright = _require_playwright()
    executable = os.environ.get("SHORTLIST_TEST_CHROMIUM")
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(
            headless=True,
            executable_path=executable or None,
            # Nothing here hides automation. These switch off the background
            # requests a fresh Chromium makes to update services on startup,
            # which the test suite has no use for and which cost several
            # seconds per launch against a blocked network.
            args=[
                "--disable-background-networking",
                "--disable-component-update",
                "--disable-default-apps",
                "--no-first-run",
            ],
        )
        context = await browser.new_context(viewport=VIEWPORT, accept_downloads=False)
        context.set_default_timeout(5_000)
        try:
            yield context
        finally:
            await context.close()
            await browser.close()


async def open_tab(context: BrowserContext, url: str) -> Page:
    """A new tab at a URL, with the page settled enough to look at.

    ``domcontentloaded`` rather than ``networkidle``: an application form with a
    tracking pixel that never finishes loading is still a form, and waiting for
    the network to go quiet on a page like that means waiting for the timeout on
    every single application.
    """
    page = await context.new_page()
    await page.goto(url, wait_until="domcontentloaded")
    return page
