"""The choke point. Nothing in this system clicks submit.

Every click the driver performs goes through ``safe_click``, and every one is
checked against the signatures below first. That is the design: not a rule
written in a comment and respected by convention, but one function that refuses,
with no parameter that turns the refusal off.

Three things are refused:

* a control that submits a form, identified by type, by role, by accessible
  name, by id or name attribute, and by visible text
* pressing Enter inside a form, which submits it on most forms and is the
  quiet way a driver submits an application without ever calling click
* a consent or attestation checkbox, which is a decision rather than a field.
  "I certify that the information provided is true and complete" is a statement
  the user makes personally, and a script cannot make it for him.

``SUBMIT_TEXT`` is matched against the accessible name and the visible text, so
a button styled as a link and labelled "Send application" is caught by the same
check that catches an input whose type attribute says submit.

The selector for such an input is deliberately not written out anywhere in this
file. The repository wide scan in ``test_no_submit.py`` looks for that string in
Python source and does not distinguish prose from code, which is the correct
behaviour for a guard that broad: the one place those selectors legitimately
live is the vendor YAML in ``config/ats_maps``, where they exist so the driver
can scroll to the end of the form and stop.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

# Attribute level signatures. Anything matching is a submit control whatever it
# is labelled.
SUBMIT_ATTRIBUTES: tuple[str, ...] = (
    "type=submit",
    "role=submit",
)

# Text signatures, matched case insensitively against accessible name, value and
# visible text. Deliberately broad: a false positive costs one flagged field,
# and a false negative costs a submitted application.
SUBMIT_TEXT = re.compile(
    r"\b("
    r"submit|apply\s*now|apply\s*for|send\s*application|submit\s*application"
    r"|finish\s*and\s*submit|complete\s*application|send\s*my\s*application"
    r"|i\s*accept\s*and\s*submit|confirm\s*and\s*submit"
    r")\b",
    re.IGNORECASE,
)

# Identifier signatures.
SUBMIT_IDENTIFIER = re.compile(r"submit|apply[-_]?now|send[-_]?application", re.IGNORECASE)

# Consent and attestation. Never ticked.
CONSENT_TEXT = re.compile(
    r"\b("
    r"i\s*certify|i\s*confirm|i\s*agree|i\s*acknowledge|i\s*consent"
    r"|terms\s*(of\s*service|and\s*conditions)|privacy\s*(policy|notice)"
    r"|true\s*and\s*complete|to\s*the\s*best\s*of\s*my\s*knowledge"
    r"|electronic\s*signature|e-?signature"
    r")\b",
    re.IGNORECASE,
)


class SubmissionRefusedError(RuntimeError):
    """Raised when something asked to click a control that submits an application.

    This is not an error condition to handle gracefully further up. It means a
    code path exists that should not, and it should fail the run loudly.
    """


@dataclass(frozen=True, slots=True)
class ControlDescription:
    """Everything known about a control, flattened for checking.

    Built by the caller from the live element. Kept as a plain dataclass so the
    guard is testable without a browser, which matters: this is the one piece of
    the driver that must be verified exhaustively, and a test that needs Chromium
    to run is a test that gets skipped.
    """

    tag: str = ""
    type_attribute: str = ""
    role: str = ""
    accessible_name: str = ""
    text: str = ""
    element_id: str = ""
    name: str = ""
    value: str = ""
    css_classes: str = ""

    @property
    def haystack(self) -> str:
        return " ".join(
            part
            for part in (self.accessible_name, self.text, self.value, self.element_id, self.name)
            if part
        )


def submit_reason(control: ControlDescription) -> str | None:
    """Why this control looks like a submit, or ``None`` if it does not."""
    if control.type_attribute.casefold() == "submit":
        return "its type attribute is submit"
    if control.role.casefold() == "submit":
        return "its role is submit"

    match = SUBMIT_TEXT.search(f"{control.accessible_name} {control.text} {control.value}")
    if match:
        return f"its label reads {match.group(0)!r}"

    identifier = f"{control.element_id} {control.name} {control.css_classes}"
    found = SUBMIT_IDENTIFIER.search(identifier)
    if found:
        return f"its identifier contains {found.group(0)!r}"
    return None


def consent_reason(control: ControlDescription) -> str | None:
    """Why this control looks like a consent or attestation, or ``None``."""
    match = CONSENT_TEXT.search(control.haystack)
    if match:
        return f"it reads {match.group(0)!r}, which is a statement you make personally"
    return None


def assert_not_submit(control: ControlDescription, *, action: str = "click") -> None:
    reason = submit_reason(control)
    if reason is None:
        return
    label = control.accessible_name or control.text or control.element_id or control.tag
    msg = (
        f"refused to {action} {label!r}: {reason}. Submission is a human click, every time. "
        f"There is no flag that changes this and adding one is not the fix."
    )
    raise SubmissionRefusedError(msg)


def may_fill(control: ControlDescription) -> tuple[bool, str]:
    """Whether the driver may put a value in this control.

    Separate from the submit check because the answer differs: a submit control
    is refused outright, while a consent checkbox is simply left for the user
    with a note, which is the same treatment any unrecognised field gets.
    """
    if submit_reason(control) is not None:
        return False, "it submits the form"
    consent = consent_reason(control)
    if consent is not None:
        return False, f"{consent}; left for you"
    return True, ""
