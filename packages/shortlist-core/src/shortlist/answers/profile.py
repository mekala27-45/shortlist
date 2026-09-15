"""Every answer the application forms keep asking for, written down once.

Filling this in is the single highest leverage hour in the whole system. A
prepared application is only quick to review if the twenty small fields are
already right, and most of them are the same twenty fields on every form.

Two parts of this file are load bearing rather than convenient.

The EEO block is locked. Every demographic question answers "I do not wish to
answer" and the profile file is not allowed to say otherwise: a value other than
the refusal in ``config/profile.yaml`` fails validation with a message pointing
at the override file, which is gitignored and has to be written deliberately.
Self identification is voluntary by law and it is the applicant's to give, not a
default for an automation to carry.

Years of experience are derived rather than typed. A form asking how many years
of Kubernetes you have is asking for a number that goes on a document you
personally attest to, so it is computed from the role dates in the master resume
rather than estimated. A skill with no role behind it has no answer, and the
field comes back needing attention instead of a plausible guess.
"""

from __future__ import annotations

import datetime as dt
import re
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Any, Literal, Self

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from shortlist.logging_setup import get_logger
from shortlist.tailor.master import MasterResume

log = get_logger(__name__)

REFUSAL = "prefer_not_to_answer"
REFUSAL_TEXT = "I do not wish to answer"
EEO_FIELDS: tuple[str, ...] = ("gender", "race_ethnicity", "veteran_status", "disability_status")
MONTHS_PER_YEAR = 12


def today_utc() -> dt.date:
    """Today, in UTC, stated rather than inherited from the machine.

    Years of experience are computed from this, and a number that changes with
    the timezone a container happens to run in is a number nobody can check.
    """
    return dt.datetime.now(dt.UTC).date()


class Personal(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    legal_name: str
    preferred_name: str | None = None
    email: str
    phone: str
    address_line1: str | None = None
    address_line2: str | None = None
    city: str
    state: str
    postal_code: str | None = None
    country: str = "United States"

    @property
    def missing(self) -> tuple[str, ...]:
        """Fields a form will ask for that nobody has filled in yet."""
        return tuple(name for name in ("address_line1", "postal_code") if not getattr(self, name))


class Links(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    linkedin: str
    github: str
    portfolio: str


# Phrases that assert no sponsorship is needed. Narrow on purpose: this only has
# to catch the disclosure that shipped in the template, not police free prose.
_NO_SPONSORSHIP_CLAIM = re.compile(
    r"no sponsorship"
    r"|without sponsorship"
    r"|sponsorship (?:is )?not (?:required|needed)"
    r"|(?:do(?:es)? not|will not|never) require sponsorship",
    re.IGNORECASE,
)


class Authorization(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    authorized_to_work_us: bool
    requires_sponsorship_now: bool
    requires_sponsorship_future: bool | None = None
    visa_status_disclosure: str

    @model_validator(mode="after")
    def _future_sponsorship_is_a_decision(self) -> Self:
        """``None`` is a valid, deliberate state and it is the default.

        The question "will you now or in the future require sponsorship" has a
        different right answer depending on status and on how the employer reads
        it. It stays unanswered until the user decides, and an unanswered field
        is surfaced for him to fill rather than defaulted either way.
        """
        return self

    @model_validator(mode="after")
    def _the_disclosure_agrees_with_the_answer(self) -> Self:
        """The prose goes onto forms verbatim, so it cannot contradict the flag.

        ``visa_status_disclosure`` is written straight into any field asking
        about visa, immigration or work status. Answering the future
        sponsorship question yes and leaving a disclosure that says no
        sponsorship is required puts a false statement on an application the
        user signs. Nothing else in the system reads that prose, so this is the
        only place the contradiction can be caught.
        """
        if self.requires_sponsorship_future and _NO_SPONSORSHIP_CLAIM.search(
            self.visa_status_disclosure
        ):
            msg = (
                "authorization.requires_sponsorship_future is true but "
                "visa_status_disclosure still says no sponsorship is required. That text "
                "is written onto application forms verbatim. Rewrite it to match."
            )
            raise ValueError(msg)
        return self


class Preferences(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    remote_preference: str
    willing_to_relocate: bool
    preferred_locations: tuple[str, ...]
    earliest_start_date: str
    notice_period_weeks: Annotated[int, Field(ge=0, le=26)]


class Compensation(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    target_base: int | None = None
    acceptable_range: tuple[int, int] | None = None
    currency: str = "USD"
    disclosure_policy: Literal[
        "state_range_when_required_else_defer", "always_state_range", "always_defer"
    ] = "state_range_when_required_else_defer"
    deferral_text: str

    @model_validator(mode="after")
    def _range_is_ordered(self) -> Self:
        if self.acceptable_range and self.acceptable_range[0] > self.acceptable_range[1]:
            msg = "compensation.acceptable_range is reversed"
            raise ValueError(msg)
        return self

    @property
    def is_set(self) -> bool:
        return self.acceptable_range is not None or self.target_base is not None

    def range_text(self) -> str | None:
        if self.acceptable_range is None:
            return None
        low, high = self.acceptable_range
        return f"${low:,} to ${high:,} {self.currency}"


class SkillYears(BaseModel):
    """How long the user has worked with one skill, and where the number comes from.

    ``from_role`` may name several roles. The answer is then the calendar span
    from the earliest start to the latest end, not the sum of the durations:
    the contract evaluation work runs alongside the full time roles, and adding
    those months together would produce a number larger than the career.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    years: int | None = None
    from_role: tuple[str, ...] = ()

    @field_validator("from_role", mode="before")
    @classmethod
    def _as_tuple(cls, value: Any) -> Any:
        if isinstance(value, str):
            return (value,)
        return value

    @model_validator(mode="after")
    def _one_source(self) -> Self:
        if self.years is None and not self.from_role:
            msg = "a skill needs either an explicit 'years' or a 'from_role' to derive it from"
            raise ValueError(msg)
        return self


class Education(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    highest_degree: str
    field: str
    institution: str
    graduation_date: str


class Eeo(BaseModel):
    """Locked. Every value is the refusal and the file may not say otherwise."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    gender: str = REFUSAL
    race_ethnicity: str = REFUSAL
    veteran_status: str = REFUSAL
    disability_status: str = REFUSAL

    @field_validator("*")
    @classmethod
    def _locked(cls, value: str) -> str:
        if value != REFUSAL:
            msg = (
                f"demographic answers are locked to {REFUSAL!r} in config/profile.yaml. "
                "Self identification is voluntary and it is yours to give, so if you want to "
                "answer one of these, write it in config/eeo_override.yaml, which is "
                "gitignored and has to name each field explicitly."
            )
            raise ValueError(msg)
        return value


class Profile(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    version: int = Field(ge=1)
    personal: Personal
    links: Links
    authorization: Authorization
    preferences: Preferences
    compensation: Compensation
    experience_years: dict[str, SkillYears] = Field(default_factory=dict)
    education: Education
    eeo: Eeo = Eeo()
    referral_source: str = "Company website"
    work_authorization_note: str | None = None

    def years_for(
        self, skill_id: str, master: MasterResume, today: dt.date | None = None
    ) -> int | None:
        """Years of experience with one skill, or ``None`` when nothing backs it.

        ``None`` is the important return value. A form field left blank costs
        thirty seconds of the user's attention; a wrong number on a document he
        attests to costs considerably more.
        """
        entry = self.experience_years.get(skill_id)
        if entry is None:
            return None
        if entry.years is not None:
            return entry.years
        spans: list[tuple[str, str | None]] = []
        for role_id in entry.from_role:
            role = master.role(role_id)
            if role is None:
                log.warning(
                    "profile.unknown_role",
                    skill=skill_id,
                    role=role_id,
                    detail="experience_years points at a role id that is not in the master resume",
                )
                continue
            spans.append((role.start, role.end))
        if not spans:
            return None
        start = min(span[0] for span in spans)
        end = None if any(span[1] is None for span in spans) else max(str(s[1]) for s in spans)
        return _years_between(start, end, today or today_utc())


def _years_between(start: str, end: str | None, today: dt.date) -> int:
    """Years, to the nearest whole one, never below one.

    Rounded rather than truncated because that is how the question is answered
    by anyone filling the form by hand: three years and ten months of Python is
    four years of Python, and entering three understates the resume sitting
    attached to the same application.
    """
    start_year, start_month = (int(part) for part in start.split("-"))
    if end is None:
        end_year, end_month = today.year, today.month
    else:
        end_year, end_month = (int(part) for part in end.split("-"))
    months = (end_year - start_year) * MONTHS_PER_YEAR + (end_month - start_month)
    return max(1, round(months / MONTHS_PER_YEAR))


class EeoOverride(BaseModel):
    """One deliberately answered demographic question.

    Requires the field name, the answer, and an acknowledgement, because the
    point of the override file is that answering has to be an act rather than a
    default that got inherited from somewhere.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    field: str
    answer: str
    acknowledged: bool = False

    @field_validator("field")
    @classmethod
    def _known(cls, value: str) -> str:
        if value not in EEO_FIELDS:
            msg = f"{value!r} is not a demographic field; expected one of {list(EEO_FIELDS)}"
            raise ValueError(msg)
        return value


def load_eeo_overrides(path: Path) -> dict[str, str]:
    """Read the gitignored override file, if it exists.

    Absent by default, and its absence means every demographic question is
    answered with the refusal. An entry without ``acknowledged: true`` is
    ignored and logged, so a half written file cannot start answering these on
    the user's behalf.
    """
    if not path.exists():
        return {}
    raw: Any = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    entries = raw.get("overrides") or []
    out: dict[str, str] = {}
    for item in entries:
        override = EeoOverride.model_validate(item)
        if not override.acknowledged:
            log.warning(
                "eeo.override_ignored",
                field=override.field,
                detail=(
                    "the override is missing 'acknowledged: true', so the field keeps the "
                    "refusal. Answering a demographic question has to be deliberate."
                ),
            )
            continue
        out[override.field] = override.answer
    if out:
        log.info("eeo.overrides_active", fields=sorted(out))
    return out


def load_profile(path: Path) -> Profile:
    raw: Any = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    if not isinstance(raw, dict):
        msg = f"{path} does not contain a YAML mapping"
        raise ValueError(msg)
    return Profile.model_validate(raw)


@lru_cache(maxsize=4)
def get_profile(path: Path) -> Profile:
    return load_profile(path)
