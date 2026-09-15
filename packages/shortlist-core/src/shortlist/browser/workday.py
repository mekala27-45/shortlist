"""Workday, handled step by step and stopped early when it gets ambiguous.

This is the highest failure rate vendor by a wide margin and the honest thing to
do is say so and design for it rather than pretend a good enough field map fixes
it. Three properties make it different from every other form here:

**It needs an account per employer tenant.** There is no guest apply. The driver
never creates an account and never types a password, so a tenant the user has
not signed into stops at the first screen with a note telling him which one.

**It is a wizard.** The fields on step three do not exist while step one is on
screen, so filling is interleaved with advancing, and advancing is the dangerous
part: on the last step the Next control and the Submit control are the same
element with a different label. The driver reads that label before every
advance, and the shared click guard reads it again. Two checks for one action,
because it is the action that could submit an application.

**Its resume parser rewrites fields after upload.** Fields typed before the file
goes up get overwritten by whatever it read out of the PDF. So the resume is
uploaded first and everything else is typed after, which is the opposite order
from every other vendor and the reason the field map declares it.

Budget for roughly a third of Workday applications to need manual completion.
That is in the README as a known limitation, not a bug report.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING

from shortlist.browser.fieldmap import AtsFieldMap
from shortlist.browser.fill import AttentionItem, FormFiller, settle
from shortlist.browser.guard import ControlDescription, SubmissionRefusedError, assert_not_submit
from shortlist.logging_setup import get_logger

if TYPE_CHECKING:  # pragma: no cover - typing only
    from playwright.async_api import Locator, Page

log = get_logger(__name__)

MAX_STEPS = 8
STEP_SETTLE_MS = 900

# Screens that mean the driver has left the application and is somewhere it
# should not act.
ACCOUNT_WALL = re.compile(
    r"(create\s*account|sign\s*in\s*to\s*apply|verify\s*your\s*email|autofill\s*with\s*resume"
    r"|already\s*have\s*an\s*account)",
    re.IGNORECASE,
)


@dataclass(frozen=True, slots=True)
class WizardStep:
    index: int
    heading: str
    filled: int
    attention: int
    advanced: bool
    note: str = ""


@dataclass(slots=True)
class WizardRun:
    steps: list[WizardStep]
    completed: bool
    stopped_because: str = ""

    @property
    def total_filled(self) -> int:
        return sum(step.filled for step in self.steps)


async def current_heading(page: Page) -> str:
    for selector in (
        "h1",
        "h2",
        "div[data-automation-id='pageHeader']",
        "div[data-automation-id='jobPostingHeader']",
    ):
        try:
            locator = page.locator(selector).first
            if await locator.count() > 0:
                text = (await locator.inner_text()).strip()
                if text:
                    return " ".join(text.split())[:120]
        except Exception as exc:  # noqa: BLE001
            log.debug("workday.heading_probe_failed", selector=selector, error=type(exc).__name__)
            continue
    return ""


async def account_wall(page: Page) -> str | None:
    try:
        text = (await page.inner_text("body"))[:4000]
    except Exception:  # noqa: BLE001
        return None
    match = ACCOUNT_WALL.search(text)
    if match is None:
        return None
    return (
        f"Workday is asking you to {match.group(0).lower()} before it will show the form. It "
        f"wants a separate account for this employer's tenant, and the driver never creates one "
        f"and never types a password. Sign in yourself in this tab and run the fill again."
    )


async def advance(page: Page, field_map: AtsFieldMap) -> tuple[bool, str]:
    """Press Next, unless the control has become Submit.

    The label is read first. On the final step Workday relabels the same button,
    so a driver that clicks the selector without looking submits the
    application. That is the whole reason this function exists rather than a
    call to ``safe_click`` inline.
    """
    for selector in field_map.next_selectors:
        try:
            locator = page.locator(selector).first
            if await locator.count() == 0 or not await locator.is_visible():
                continue
        except Exception as exc:  # noqa: BLE001
            log.debug("workday.next_probe_failed", selector=selector, error=type(exc).__name__)
            continue

        control = await _describe(locator)
        try:
            assert_not_submit(control, action="advance the wizard with")
        except SubmissionRefusedError:
            label = control.accessible_name or control.text or "the button"
            return False, (
                f"the next control now reads {label.strip()[:40]!r}, which means this is the "
                f"last step. Everything before it is filled. Read it and submit it yourself."
            )

        await locator.click()
        await settle(page, STEP_SETTLE_MS)
        return True, ""
    return False, "no next control was visible, so this is either the last step or a stuck one"


async def _describe(locator: Locator) -> ControlDescription:
    from shortlist.browser.fill import describe  # noqa: PLC0415 - avoids a cycle at import time

    return await describe(locator)


async def run_wizard(page: Page, filler: FormFiller, field_map: AtsFieldMap) -> WizardRun:
    """Walk the wizard, filling each step, and stop the moment it gets ambiguous.

    Stopping early leaves a half filled application, which is the correct
    outcome: the alternative is a driver that presses buttons it does not
    recognise on a form it does not understand, and on this vendor one of those
    buttons submits.
    """
    steps: list[WizardStep] = []
    stopped = ""

    for index in range(1, MAX_STEPS + 1):
        wall = await account_wall(page)
        if wall:
            steps.append(WizardStep(index, await current_heading(page), 0, 0, False, wall))
            filler.attention.append(AttentionItem("workday_account", wall))
            return WizardRun(steps, completed=False, stopped_because=wall)

        before_filled = len(filler.filled)
        before_attention = len(filler.attention)

        await filler.fill_known_fields()
        await settle(page, STEP_SETTLE_MS)
        await filler.fill_custom_questions()

        step = WizardStep(
            index=index,
            heading=await current_heading(page),
            filled=len(filler.filled) - before_filled,
            attention=len(filler.attention) - before_attention,
            advanced=False,
        )

        advanced, note = await advance(page, field_map)
        steps.append(
            WizardStep(
                index=step.index,
                heading=step.heading,
                filled=step.filled,
                attention=step.attention,
                advanced=advanced,
                note=note,
            )
        )
        log.info(
            "workday.step",
            index=index,
            heading=step.heading,
            filled=step.filled,
            attention=step.attention,
            advanced=advanced,
        )
        if not advanced:
            stopped = note
            break
    else:
        stopped = (
            f"stopped after {MAX_STEPS} steps without reaching the end. Workday wizards do not "
            f"normally run that long, so something is looping. Finish it by hand."
        )

    return WizardRun(steps, completed=False, stopped_because=stopped)
