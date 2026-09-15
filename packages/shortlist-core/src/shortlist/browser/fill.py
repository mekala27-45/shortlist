"""The fill loop: open, detect, fill what is certain, flag the rest, stop.

The shape of this module follows from one decision. A field the driver is not
certain about is left empty, outlined in red, and listed, because a blank costs
the user ten seconds and a confident wrong answer costs him an application he
will never know he lost. Everything here is arranged around making that the easy
path: fills go through one function that can refuse, refusals are recorded with
a reason in the user's language, and the run record is a list of what was filled
and what was not rather than a success flag.

Order matters and is not alphabetical. The resume goes first on Workday because
its parser rewrites fields after upload, and last everywhere else because
uploading is the slowest step and a form that rejects the identity fields should
fail before a file crosses the wire. Custom questions go last everywhere,
because they are the only pass that has to reason about text.

Nothing here clicks a submit control. Every click goes through ``safe_click``,
which describes the element and hands it to the guard first.
"""

from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import TYPE_CHECKING, Any

from shortlist.answers.library import AnswerLibrary
from shortlist.answers.sheet import AnswerKind, AnswerSheet
from shortlist.browser.detect import Detection, combine, detect_from_url
from shortlist.browser.fieldmap import AtsFieldMap, FieldKind, FieldSpec
from shortlist.browser.guard import ControlDescription, assert_not_submit, may_fill
from shortlist.logging_setup import get_logger
from shortlist.schema.enums import AtsVendor

if TYPE_CHECKING:  # pragma: no cover - typing only
    from playwright.async_api import Locator, Page

log = get_logger(__name__)

# Injected once per page. The outline is the whole point of the flag: the user
# sees on the screenshot and on the live tab exactly which boxes are his.
HIGHLIGHT_CSS = """
[data-shortlist-attention] {
  outline: 2px solid #e5484d !important;
  outline-offset: 2px !important;
  background-color: rgba(229, 72, 77, 0.06) !important;
}
[data-shortlist-filled] {
  outline: 2px solid #22d3ee !important;
  outline-offset: 2px !important;
}
"""

# Signs the page is not an application form at all.
LOGIN_WALL = re.compile(
    r"(sign\s*in|log\s*in|create\s*an?\s*account|password)\b.{0,80}(continue|to\s*apply|required)"
    r"|you\s*must\s*(sign\s*in|log\s*in|create\s*an\s*account)",
    re.IGNORECASE,
)
CAPTCHA_MARKERS = (
    "iframe[src*='recaptcha']",
    "iframe[src*='hcaptcha']",
    "div.g-recaptcha",
    "div[class*='cf-turnstile']",
    "iframe[title*='challenge' i]",
)
MFA_TEXT = re.compile(
    r"(verification\s*code|two[- ]factor|2fa|one[- ]time\s*(code|passcode)|authenticator\s*app)",
    re.IGNORECASE,
)

SETTLE_MS = 400


class Outcome(StrEnum):
    PREPARED = "prepared"
    NEEDS_ATTENTION = "needs_attention"
    BLOCKED = "blocked"
    UNSUPPORTED = "unsupported"
    FAILED = "failed"


class BlockReason(StrEnum):
    LOGIN_WALL = "login_wall"
    CAPTCHA = "captcha"
    MFA = "mfa"
    NO_FORM = "no_form"
    NO_FIELD_MAP = "no_field_map"
    UNRECOGNISED_ATS = "unrecognised_ats"


@dataclass(frozen=True, slots=True)
class FilledField:
    name: str
    selector: str
    value: str
    kind: str

    @property
    def redacted(self) -> str:
        """What goes in a log line. The value went on a form, not into a log."""
        return f"{self.name}={len(self.value)} chars"


@dataclass(frozen=True, slots=True)
class AttentionItem:
    """One thing the user has to do himself, in language he can act on."""

    name: str
    reason: str
    label: str = ""
    selector: str = ""

    def as_dict(self) -> dict[str, str]:
        return {
            "name": self.name,
            "label": self.label,
            "reason": self.reason,
            "selector": self.selector,
        }


@dataclass(slots=True)
class FillResult:
    url: str
    detection: Detection
    outcome: Outcome = Outcome.FAILED
    filled: list[FilledField] = field(default_factory=list)
    attention: list[AttentionItem] = field(default_factory=list)
    screenshot_path: Path | None = None
    blocked_by: BlockReason | None = None
    note: str = ""
    submit_control_found: bool = False
    wizard_steps: tuple[dict[str, Any], ...] = ()
    started_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    finished_at: datetime | None = None

    @property
    def vendor(self) -> AtsVendor:
        return self.detection.vendor

    @property
    def ready_for_review(self) -> bool:
        return self.outcome in {Outcome.PREPARED, Outcome.NEEDS_ATTENTION}

    def as_dict(self) -> dict[str, Any]:
        return {
            "url": self.url,
            "vendor": self.vendor.value,
            "detection": {
                "confidence": int(self.detection.confidence),
                "reason": self.detection.reason,
            },
            "outcome": self.outcome.value,
            "filled": [
                {"name": f.name, "kind": f.kind, "selector": f.selector} for f in self.filled
            ],
            "filled_count": len(self.filled),
            "attention": [item.as_dict() for item in self.attention],
            "screenshot": str(self.screenshot_path) if self.screenshot_path else None,
            "blocked_by": self.blocked_by.value if self.blocked_by else None,
            "note": self.note,
            "submit_control_found": self.submit_control_found,
            "wizard_steps": [dict(step) for step in self.wizard_steps],
            "submitted": False,
            "started_at": self.started_at.isoformat(),
            "finished_at": self.finished_at.isoformat() if self.finished_at else None,
        }


async def describe(locator: Locator) -> ControlDescription:
    """Flatten a live element into the shape the guard checks.

    Every attribute the guard looks at is read here, in one round trip per
    element, before anything is done to it.
    """
    # Typed as always returning a handle, and it does not: an element that was
    # detached between the locator resolving and this call returns None at
    # runtime, which is common on a React form mid-render.
    handle: Any = await locator.element_handle()
    if handle is None:
        return ControlDescription()
    data: dict[str, str] = await handle.evaluate(
        """el => ({
            tag: el.tagName ? el.tagName.toLowerCase() : "",
            type_attribute: el.getAttribute("type") || "",
            role: el.getAttribute("role") || "",
            accessible_name: el.getAttribute("aria-label") || "",
            text: (el.innerText || el.textContent || "").slice(0, 300),
            element_id: el.id || "",
            name: el.getAttribute("name") || "",
            value: el.getAttribute("value") || "",
            css_classes: el.className && el.className.baseVal !== undefined
                ? el.className.baseVal
                : (typeof el.className === "string" ? el.className : ""),
        })"""
    )
    return ControlDescription(**data)


async def safe_click(locator: Locator, *, what: str = "control") -> None:
    """The only way anything in this package clicks.

    Describes the element, hands it to the guard, and raises rather than clicks
    if the guard says no.
    """
    control = await describe(locator)
    assert_not_submit(control, action=f"click the {what}")
    await locator.click()


class FormFiller:
    """One application, one page."""

    def __init__(
        self,
        page: Page,
        field_map: AtsFieldMap,
        answers: AnswerSheet,
        *,
        resume_path: Path | None = None,
        cover_letter: str | None = None,
        library: AnswerLibrary | None = None,
    ) -> None:
        self.page = page
        self.map = field_map
        self.answers = answers
        self.resume_path = resume_path
        self.cover_letter = cover_letter
        self.library = library or AnswerLibrary(())
        self.filled: list[FilledField] = []
        self.attention: list[AttentionItem] = []
        self._seen_selectors: set[str] = set()

    # --- helpers ----------------------------------------------------------

    def _flag(self, name: str, reason: str, *, label: str = "", selector: str = "") -> None:
        self.attention.append(AttentionItem(name, reason, label=label, selector=selector))

    async def _first_visible(self, selectors: tuple[str, ...]) -> tuple[Locator | None, str]:
        """The first selector that matches something a person could type into.

        Visible and enabled, both checked, because a form that renders a hidden
        duplicate of every field is common enough that filling the hidden one
        and reporting success is a real failure mode.
        """
        for selector in selectors:
            try:
                locator = self.page.locator(selector).first
                if await locator.count() == 0:
                    continue
                if not await locator.is_visible():
                    # A file input is routinely hidden behind a styled button
                    # and is still the right element to set files on.
                    if not await self._is_file_input(locator):
                        continue
                elif not await locator.is_enabled():
                    continue
            except Exception as exc:  # noqa: BLE001 - a bad selector must not stop the run
                log.debug("fill.selector_rejected", selector=selector, error=type(exc).__name__)
                continue
            return locator, selector
        return None, ""

    async def _is_file_input(self, locator: Locator) -> bool:
        try:
            return (await locator.get_attribute("type") or "").casefold() == "file"
        except Exception:  # noqa: BLE001
            return False

    async def _mark(self, locator: Locator, attribute: str) -> None:
        try:
            handle = await locator.element_handle()
            if handle is not None:
                await handle.evaluate(f"el => el.setAttribute('{attribute}', 'true')")
        except Exception:  # noqa: BLE001 - marking is cosmetic, never fatal
            return

    async def inject_styles(self) -> None:
        try:
            await self.page.add_style_tag(content=HIGHLIGHT_CSS)
        except Exception:  # noqa: BLE001
            log.debug("fill.style_injection_failed")

    # --- the passes -------------------------------------------------------

    async def fill_known_fields(self) -> None:
        """Every field in the vendor map, in the order the map declares them."""
        order = list(self.map.fields)
        if self.map.vendor is AtsVendor.WORKDAY:
            # Its resume parser overwrites fields typed before the upload.
            order.sort(key=lambda name: 0 if name == "resume" else 1)
        else:
            order.sort(key=lambda name: 1 if name in {"resume", "cover_letter_file"} else 0)

        for name in order:
            spec = self.map.fields[name]
            await self._fill_one(name, spec)

    async def _fill_one(self, name: str, spec: FieldSpec) -> None:
        locator, selector = await self._first_visible(spec.selectors)
        if locator is None:
            if spec.required_by_form:
                self._flag(
                    name,
                    "the form should have this field and none of the known selectors found it. "
                    "The page may have changed; check config/ats_maps.",
                    selector=", ".join(spec.selectors[:2]),
                )
            return

        self._seen_selectors.add(selector)
        control = await describe(locator)
        allowed, why = may_fill(control)
        if not allowed:
            self._flag(
                name, why, label=control.accessible_name or control.text[:80], selector=selector
            )
            await self._mark(locator, "data-shortlist-attention")
            return

        value = self._value_for(name, spec)
        if value is None:
            self._flag(
                name,
                self._missing_reason(name, spec),
                label=control.accessible_name or name,
                selector=selector,
            )
            await self._mark(locator, "data-shortlist-attention")
            return

        try:
            await self._apply(locator, spec, value)
        except Exception as exc:  # noqa: BLE001 - one field must not stop the form
            self._flag(name, f"could not be filled: {type(exc).__name__}", selector=selector)
            await self._mark(locator, "data-shortlist-attention")
            return

        if spec.kind is FieldKind.COMBOBOX:
            # Typed, not selected. A half completed combobox posts as empty, so
            # it is filled for convenience and flagged anyway.
            self._flag(
                name,
                "this is a dropdown that wants a suggestion picked, not typed text. The value "
                "is in the box; choose it from the list before submitting.",
                selector=selector,
            )
            await self._mark(locator, "data-shortlist-attention")
        else:
            await self._mark(locator, "data-shortlist-filled")

        self.filled.append(
            FilledField(
                name=name,
                selector=selector,
                value=str(value),
                kind=spec.kind.value,
            )
        )

    def _value_for(self, name: str, spec: FieldSpec) -> str | None:
        key = spec.answer_key or name
        if spec.kind is FieldKind.FILE:
            if name.startswith("cover_letter"):
                return None
            return str(self.resume_path) if self.resume_path else None
        if key == "cover_letter" or name == "cover_letter":
            return self.cover_letter
        answer = self.answers.get(key)
        if answer is None or answer.value is None:
            return None
        return answer.value

    def _missing_reason(self, name: str, spec: FieldSpec) -> str:
        key = spec.answer_key or name
        if spec.kind is FieldKind.FILE:
            return "no tailored resume was passed to the driver for this application"
        if spec.note:
            return spec.note
        answer = self.answers.get(key)
        if answer is not None and answer.note:
            return answer.note
        return (
            f"nothing in config/profile.yaml answers {key!r}, so the box is left for you rather "
            f"than filled with a guess"
        )

    async def _apply(self, locator: Locator, spec: FieldSpec, value: str) -> None:
        if spec.kind is FieldKind.FILE:
            await locator.set_input_files(value)
            return
        if spec.kind is FieldKind.SELECT:
            await locator.select_option(label=value)
            return
        if spec.kind is FieldKind.CHECKBOX:
            await locator.check()
            return
        # fill dispatches the input and change events React and friends listen
        # for. Setting .value directly does nothing on half these forms.
        await locator.fill(value)

    # --- custom questions -------------------------------------------------

    async def fill_custom_questions(self) -> None:
        """Everything the field map did not name, matched by its label text.

        This is the pass that has to reason, so it is the pass most likely to be
        wrong, and it is the one where refusing is cheapest: a question with no
        confident answer is outlined and listed, and the user answers four boxes
        instead of twenty.
        """
        controls = await self._unfilled_controls()
        for entry in controls:
            locator = entry["locator"]
            label = entry["label"]
            # The label text is folded into the description before the guard
            # sees it. A consent checkbox carries no text of its own: the
            # sentence you are agreeing to lives in the label that wraps it, and
            # a guard reading only the input sees an unremarkable checkbox.
            described = await describe(locator)
            control = replace(described, text=f"{described.text} {label}".strip())

            allowed, why = may_fill(control)
            if not allowed:
                self._flag("custom", why, label=label, selector=entry["selector"])
                await self._mark(locator, "data-shortlist-attention")
                continue

            if not label:
                self._flag(
                    "custom",
                    "an input with no label the driver could read. Have a look at it.",
                    selector=entry["selector"],
                )
                await self._mark(locator, "data-shortlist-attention")
                continue

            match = self.answers.match(label)
            value = match.answer.value if match.answer else None
            source = match.reason

            if value is None:
                from_library = self.library.match(label)
                if from_library.answer is not None:
                    value = from_library.answer
                    source = from_library.reason
                else:
                    reason = from_library.reason if from_library.entry else match.reason
                    self._flag("custom", reason, label=label, selector=entry["selector"])
                    await self._mark(locator, "data-shortlist-attention")
                    continue

            if match.answer is not None and match.answer.kind is AnswerKind.REFUSAL:
                await self._decline(locator, label, entry["selector"])
                continue

            try:
                await self._apply_generic(locator, entry["tag"], entry["type"], value)
            except Exception as exc:  # noqa: BLE001
                self._flag(
                    "custom",
                    f"matched {source} but could not be filled: {type(exc).__name__}",
                    label=label,
                    selector=entry["selector"],
                )
                await self._mark(locator, "data-shortlist-attention")
                continue

            await self._mark(locator, "data-shortlist-filled")
            self.filled.append(
                FilledField(
                    name=f"question:{label[:60]}",
                    selector=entry["selector"],
                    value=value,
                    kind=entry["tag"],
                )
            )

    async def _decline(self, locator: Locator, label: str, selector: str) -> None:
        """A demographic question: choose the decline option, or leave it.

        Selecting "I do not wish to answer" is the specified behaviour and it is
        not the same thing as answering: it is the option the form offers for
        declining, and leaving four required selects empty simply stalls the
        form without protecting anything. When no decline option exists, the
        field is left alone and listed.
        """
        try:
            options = await locator.evaluate(
                "el => el.tagName === 'SELECT'"
                " ? Array.from(el.options).map(o => o.label || o.text || o.value) : []"
            )
        except Exception:  # noqa: BLE001
            options = []

        for option in options or []:
            text = str(option).casefold()
            if any(pattern in text for pattern in self.map.decline_option_patterns):
                await locator.select_option(label=str(option))
                await self._mark(locator, "data-shortlist-filled")
                self.filled.append(
                    FilledField(
                        name=f"demographic:{label[:50]}",
                        selector=selector,
                        value=str(option),
                        kind="select",
                    )
                )
                return

        self._flag(
            "demographic",
            "a demographic question with no decline option the driver could find. It is "
            "voluntary; leave it blank or answer it yourself.",
            label=label,
            selector=selector,
        )
        await self._mark(locator, "data-shortlist-attention")

    async def _apply_generic(self, locator: Locator, tag: str, kind: str, value: str) -> None:
        if tag == "select":
            await locator.select_option(label=value)
            return
        if kind == "file":
            await locator.set_input_files(value)
            return
        await locator.fill(value)

    async def _unfilled_controls(self) -> list[dict[str, Any]]:
        """Every visible, enabled, still empty input on the page, with its label.

        Read in one evaluate rather than by walking locators, because a long
        form has eighty of them and eighty round trips is most of a minute.
        """
        raw: list[dict[str, Any]] = await self.page.evaluate(
            """(seen) => {
                const out = [];
                const nodes = document.querySelectorAll(
                    "input, textarea, select"
                );
                let index = 0;
                for (const el of nodes) {
                    index += 1;
                    const type = (el.getAttribute("type") || "").toLowerCase();
                    if (["hidden", "submit", "button", "image", "reset"].includes(type)) continue;
                    if (el.disabled) continue;
                    if (el.hasAttribute("data-shortlist-filled")) continue;
                    if (el.hasAttribute("data-shortlist-attention")) continue;
                    const rect = el.getBoundingClientRect();
                    const styles = window.getComputedStyle(el);
                    const visible = (rect.width > 0 && rect.height > 0)
                        || styles.position === "absolute";
                    if (!visible && type !== "file") continue;
                    if (el.value && type !== "file" && type !== "checkbox") continue;

                    let label = "";
                    if (el.id) {
                        const byFor = document.querySelector(
                            `label[for="${CSS.escape(el.id)}"]`
                        );
                        if (byFor) label = byFor.innerText || byFor.textContent || "";
                    }
                    if (!label) {
                        const wrapping = el.closest("label");
                        if (wrapping) label = wrapping.innerText || wrapping.textContent || "";
                    }
                    if (!label) {
                        const group = el.closest(
                            "div, fieldset, li, section"
                        );
                        if (group) {
                            const near = group.querySelector("label, legend, .label");
                            if (near) label = near.innerText || near.textContent || "";
                        }
                    }
                    if (!label) label = el.getAttribute("aria-label") || el.placeholder || "";

                    if (!el.hasAttribute("data-shortlist-ref")) {
                        el.setAttribute("data-shortlist-ref", "sl-" + index);
                    }
                    out.push({
                        ref: el.getAttribute("data-shortlist-ref"),
                        tag: el.tagName.toLowerCase(),
                        type: type,
                        label: label.replace(/\\s+/g, " ").trim().slice(0, 160),
                    });
                }
                return out;
            }""",
            sorted(self._seen_selectors),
        )

        out: list[dict[str, Any]] = []
        for item in raw:
            selector = f"[data-shortlist-ref='{item['ref']}']"
            out.append(
                {
                    "locator": self.page.locator(selector).first,
                    "selector": selector,
                    "tag": item["tag"],
                    "type": item["type"],
                    "label": item["label"],
                }
            )
        return out

    # --- the end of the form ----------------------------------------------

    async def find_submit_without_touching_it(self) -> bool:
        """Confirm the end of the form exists, scroll there, and stop.

        Scrolled into view so the screenshot shows the user where the button is
        and that nothing pressed it. This function does not click, and the guard
        would refuse if it tried.
        """
        for selector in self.map.submit_selectors:
            try:
                locator = self.page.locator(selector).first
                if await locator.count() == 0:
                    continue
                await locator.scroll_into_view_if_needed(timeout=2000)
                control = await describe(locator)
                log.info(
                    "fill.stopping_at_submit",
                    selector=selector,
                    label=control.accessible_name or control.text[:60],
                )
                return True
            except Exception as exc:  # noqa: BLE001
                log.debug("fill.submit_probe_failed", selector=selector, error=type(exc).__name__)
                continue
        return False


async def detect_blockers(page: Page) -> tuple[BlockReason, str] | None:
    """A CAPTCHA, a login wall or an MFA prompt. Stop, do not try to get past it."""
    for selector in CAPTCHA_MARKERS:
        try:
            if await page.locator(selector).count() > 0:
                return BlockReason.CAPTCHA, (
                    "this page has a bot check on it. Nothing here tries to solve one. "
                    "Finish this application by hand."
                )
        except Exception as exc:  # noqa: BLE001
            log.debug("fill.captcha_probe_failed", selector=selector, error=type(exc).__name__)
            continue

    try:
        text = (await page.inner_text("body"))[:6000]
    except Exception:  # noqa: BLE001
        return None

    if MFA_TEXT.search(text):
        return BlockReason.MFA, "this page is asking for a verification code. That one is yours."
    if LOGIN_WALL.search(text):
        return BlockReason.LOGIN_WALL, (
            "this employer wants an account before it will show the form. The driver never "
            "creates one and never types a password. Sign in yourself in this tab, then re-run."
        )
    return None


async def settle(page: Page, milliseconds: int = SETTLE_MS) -> None:
    """A short pause for a React form to finish rendering its fields."""
    try:
        await page.wait_for_timeout(milliseconds)
    except Exception:  # noqa: BLE001
        await asyncio.sleep(milliseconds / 1000)


def detect_on_page_inputs(url: str, maps: dict[AtsVendor, AtsFieldMap]) -> Detection:
    """URL only detection, exposed for callers that have no page yet."""
    return detect_from_url(url, maps)


async def detect_vendor(page: Page, maps: dict[AtsVendor, AtsFieldMap]) -> Detection:
    """URL first, then the page markup, combined."""
    url_hit = detect_from_url(page.url, maps)
    hits: dict[AtsVendor, tuple[str, ...]] = {}
    for vendor, field_map in maps.items():
        matched: list[str] = []
        for signature in field_map.dom_signatures:
            try:
                if await page.locator(signature).count() > 0:
                    matched.append(signature)
            except Exception as exc:  # noqa: BLE001 - one the browser dislikes is not a match
                log.debug(
                    "detect.signature_rejected", signature=signature, error=type(exc).__name__
                )
                continue
        if matched:
            hits[vendor] = tuple(matched)
    return combine(url_hit, hits)
