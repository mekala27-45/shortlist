"""Per-vendor field maps: semantic names to selectors, with fallbacks.

Selectors live in YAML rather than in code because they are the part of this
system most certain to be wrong tomorrow. An ATS ships a redesign, one selector
stops matching, and the fix should be a one line edit by someone looking at the
page in devtools rather than a Python change and a release.

Every field carries a list of selectors tried in order. The first one that
matches a visible, enabled element wins. The order is deliberate: the most
specific and most stable selector first, a name attribute second, an
autocomplete hint last. Autocomplete hints are the most portable and the least
reliable, which is exactly the right shape for a last resort.

``submit_selectors`` is the field nobody should misread. The driver never clicks
them. They are listed so it can confirm it found the end of the form, scroll
there, and stop, and so the screenshot shows the user where the button is.
"""

from __future__ import annotations

from enum import StrEnum
from functools import lru_cache
from pathlib import Path
from typing import Any, Self

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator

from shortlist.schema.enums import AtsVendor


class FieldKind(StrEnum):
    """How a field is filled, which is not the same as what it holds."""

    TEXT = "text"
    TEXTAREA = "textarea"
    EMAIL = "email"
    PHONE = "phone"
    URL = "url"
    FILE = "file"
    SELECT = "select"
    RADIO = "radio"
    CHECKBOX = "checkbox"
    # A React combobox that looks like a select and is a text input with a
    # listbox. Filling one by setting a value does nothing, which is why it is
    # its own kind rather than a select with a note.
    COMBOBOX = "combobox"


class FieldSpec(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    selectors: tuple[str, ...] = Field(min_length=1)
    kind: FieldKind = FieldKind.TEXT
    # Semantic key into the answer sheet. Defaults to the field's own name,
    # which is the case for almost every field; the exceptions are forms that
    # ask for one thing and want another, like a single "name" box.
    answer_key: str | None = None
    required_by_form: bool = False
    note: str = ""


class AtsFieldMap(BaseModel):
    """Everything the driver knows about one vendor's application form."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    vendor: AtsVendor
    url_patterns: tuple[str, ...] = ()
    dom_signatures: tuple[str, ...] = ()
    form_selector: str = "form"
    fields: dict[str, FieldSpec] = Field(default_factory=dict)

    # Where a custom question lives, for the generic pass that runs after the
    # known fields are filled.
    question_container: str = ""
    question_label: str = "label"

    # Listed, never clicked. See the module docstring.
    submit_selectors: tuple[str, ...] = ()
    # Controls that advance a multi step form without submitting it. Workday is
    # the reason this exists.
    next_selectors: tuple[str, ...] = ()
    # Demographic blocks, so the driver can find the decline option rather than
    # leaving four required selects empty and stalling the form.
    eeo_container: str = ""
    decline_option_patterns: tuple[str, ...] = (
        "decline to self identify",
        "i do not wish to answer",
        "prefer not to say",
        "prefer not to answer",
        "i don't wish to answer",
        "do not wish to disclose",
        "decline to answer",
    )
    notes: str = ""

    @model_validator(mode="after")
    def _identifiable(self) -> Self:
        if not self.url_patterns and not self.dom_signatures:
            msg = (
                f"the {self.vendor} map gives neither a url pattern nor a dom signature, so "
                f"nothing can ever detect it"
            )
            raise ValueError(msg)
        return self

    def spec(self, name: str) -> FieldSpec | None:
        return self.fields.get(name)

    def answer_key_for(self, name: str) -> str:
        spec = self.fields.get(name)
        return (spec.answer_key or name) if spec else name

    @property
    def file_fields(self) -> tuple[str, ...]:
        return tuple(k for k, v in self.fields.items() if v.kind is FieldKind.FILE)


def load_field_map(path: Path) -> AtsFieldMap:
    raw: Any = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    if not isinstance(raw, dict):
        msg = f"{path} does not contain a YAML mapping"
        raise ValueError(msg)
    return AtsFieldMap.model_validate(raw)


@lru_cache(maxsize=1)
def load_all_field_maps(directory: Path) -> dict[AtsVendor, AtsFieldMap]:
    """Every map in the directory, keyed by vendor.

    Loaded once at startup rather than per application, so a malformed selector
    file is a startup error rather than a failure halfway through a batch with
    six tabs already open.
    """
    out: dict[AtsVendor, AtsFieldMap] = {}
    for path in sorted(directory.glob("*.yaml")):
        field_map = load_field_map(path)
        if field_map.vendor in out:
            msg = f"two field maps claim vendor {field_map.vendor}: {path} is the second"
            raise ValueError(msg)
        out[field_map.vendor] = field_map
    return out
