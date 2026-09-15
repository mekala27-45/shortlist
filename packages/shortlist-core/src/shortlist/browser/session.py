"""One application, start to stop.

``drive_one`` is the whole Phase 3 fill path in one function, and it ends the
same way every time: a screenshot, a record of what was filled and what was not,
and an open tab with the submit button visible and untouched.

It never raises for the ordinary failures. A CAPTCHA, a login wall, an
unrecognised vendor and a form that did not render are all outcomes rather than
errors, because a batch of twenty applications should not stop on the third one.
The only thing that does raise is the guard refusing a click, which means a code
path exists that should not.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING

from shortlist.answers.library import AnswerLibrary
from shortlist.answers.sheet import AnswerSheet
from shortlist.browser.context import open_tab
from shortlist.browser.detect import Confidence, Detection
from shortlist.browser.fieldmap import AtsFieldMap
from shortlist.browser.fill import (
    BlockReason,
    FillResult,
    FormFiller,
    Outcome,
    detect_blockers,
    detect_vendor,
    settle,
)
from shortlist.browser.workday import run_wizard
from shortlist.logging_setup import get_logger
from shortlist.schema.enums import AtsVendor

if TYPE_CHECKING:  # pragma: no cover - typing only
    from playwright.async_api import BrowserContext, Page

log = get_logger(__name__)

_SAFE = re.compile(r"[^A-Za-z0-9]+")


@dataclass(frozen=True, slots=True)
class ApplicationInput:
    """Everything the driver needs for one application, and nothing it does not.

    Deliberately not the ORM row. The driver runs on the user's machine and the
    row lives in Neon; passing a detached SQLModel instance across that boundary
    is how a lazy load ends up failing inside a browser callback.
    """

    posting_id: str
    company: str
    title: str
    apply_url: str
    answers: AnswerSheet
    resume_path: Path | None = None
    cover_letter: str | None = None


async def drive_one(
    context: BrowserContext,
    application: ApplicationInput,
    maps: dict[AtsVendor, AtsFieldMap],
    *,
    artifact_dir: Path,
    library: AnswerLibrary | None = None,
) -> FillResult:
    page = await open_tab(context, application.apply_url)
    result = FillResult(url=application.apply_url, detection=await _detect(page, maps))
    shot_dir = artifact_dir / application.posting_id
    shot_dir.mkdir(parents=True, exist_ok=True)

    try:
        await settle(page)
        blocker = await detect_blockers(page)
        if blocker is not None:
            reason, note = blocker
            result.outcome = Outcome.BLOCKED
            result.blocked_by = reason
            result.note = note
            log.warning(
                "fill.blocked", company=application.company, reason=reason.value, url=page.url
            )
            return await _finish(page, result, shot_dir, application)

        result.detection = await detect_vendor(page, maps)
        if not result.detection.usable:
            result.outcome = Outcome.UNSUPPORTED
            result.blocked_by = BlockReason.UNRECOGNISED_ATS
            result.note = (
                f"the page did not look like any ATS this driver knows "
                f"({result.detection.reason}). Fill it in yourself; the answer sheet is on "
                f"the dashboard."
            )
            return await _finish(page, result, shot_dir, application)

        field_map = maps[result.detection.vendor]
        if not field_map.fields:
            result.outcome = Outcome.UNSUPPORTED
            result.blocked_by = BlockReason.NO_FIELD_MAP
            result.note = (
                f"this is {result.detection.vendor.value}, which is detected but has no field "
                f"map yet, so nothing was filled rather than half of it guessed. "
                f"{field_map.notes.strip()}"
            )
            return await _finish(page, result, shot_dir, application)

        await _fill_and_summarise(page, result, field_map, application, library)

        log.info(
            "fill.done",
            company=application.company,
            vendor=result.vendor.value,
            outcome=result.outcome.value,
            filled=len(result.filled),
            attention=len(result.attention),
            submitted=False,
        )
        return await _finish(page, result, shot_dir, application)

    except Exception as exc:  # noqa: BLE001 - one application must not end the batch
        result.outcome = Outcome.FAILED
        result.note = f"{type(exc).__name__}: {exc}"
        log.warning("fill.failed", company=application.company, error=result.note[:300])
        return await _finish(page, result, shot_dir, application)


async def _detect(page: Page, maps: dict[AtsVendor, AtsFieldMap]) -> Detection:
    from shortlist.browser.detect import UNKNOWN, detect_from_url  # noqa: PLC0415

    try:
        return detect_from_url(page.url, maps)
    except Exception:  # noqa: BLE001
        return UNKNOWN


async def _finish(
    page: Page, result: FillResult, shot_dir: Path, application: ApplicationInput
) -> FillResult:
    """Screenshot, record, and leave the tab open.

    The tab stays open on purpose. Closing it would take the work away: the
    whole point is that the user looks at a filled form and decides.
    """
    stem = _slug(f"{application.company}-{application.title}")
    path = shot_dir / f"fill-{stem}.png"
    try:
        await page.screenshot(path=str(path), full_page=True)
        result.screenshot_path = path
    except Exception as exc:  # noqa: BLE001
        log.warning("fill.screenshot_failed", error=f"{type(exc).__name__}: {exc}")
    result.finished_at = datetime.now(UTC)
    return result


def _slug(value: str) -> str:
    return (_SAFE.sub("-", value).strip("-") or "application")[:60].casefold()


def confidence_label(confidence: Confidence) -> str:
    return {
        Confidence.UNKNOWN: "unknown",
        Confidence.GUESS: "a guess",
        Confidence.LIKELY: "likely",
        Confidence.CERTAIN: "certain",
    }[confidence]


async def _fill_and_summarise(
    page: Page,
    result: FillResult,
    field_map: AtsFieldMap,
    application: ApplicationInput,
    library: AnswerLibrary | None,
) -> None:
    """Fill the form and turn what happened into an outcome and a sentence.

    Split out of ``drive_one`` because that function's job is the shape of one
    application, start to stop, and this is the part that varies by vendor.
    """
    filler = FormFiller(
        page,
        field_map,
        application.answers,
        resume_path=application.resume_path,
        cover_letter=application.cover_letter,
        library=library,
    )
    await filler.inject_styles()

    if result.detection.vendor is AtsVendor.WORKDAY:
        # A wizard rather than a page, so filling and advancing interleave.
        # See browser/workday.py for why that needs its own module.
        wizard = await run_wizard(page, filler, field_map)
        result.wizard_steps = tuple(
            {
                "step": step.index,
                "heading": step.heading,
                "filled": step.filled,
                "attention": step.attention,
                "advanced": step.advanced,
                "note": step.note,
            }
            for step in wizard.steps
        )
        result.note = wizard.stopped_because
    else:
        await filler.fill_known_fields()
        await settle(page)
        await filler.fill_custom_questions()

    result.filled = filler.filled
    result.attention = filler.attention
    result.submit_control_found = await filler.find_submit_without_touching_it()

    workday_note = result.note if result.detection.vendor is AtsVendor.WORKDAY else ""

    if not result.filled:
        result.outcome = Outcome.BLOCKED
        result.blocked_by = BlockReason.NO_FORM
        result.note = (
            "the vendor was recognised but not one field could be filled, which usually "
            "means the form is inside an iframe or had not rendered. Nothing was guessed."
        )
    elif result.attention:
        result.outcome = Outcome.NEEDS_ATTENTION
        result.note = (
            f"{len(result.filled)} fields filled, {len(result.attention)} left for you. "
            f"They are outlined in red on the page."
        )
    else:
        result.outcome = Outcome.PREPARED
        result.note = f"{len(result.filled)} fields filled. Read it, then submit it yourself."

    if workday_note:
        result.note = f"{result.note} {workday_note}"
