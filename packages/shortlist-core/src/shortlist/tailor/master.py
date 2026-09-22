"""The master resume: the only place resume content is allowed to come from.

Every sentence that can ever appear on a generated resume lives in this file's
YAML source. The tailoring engine selects, orders and formats. It does not
write. That boundary is the whole point of the design, and three things here
exist to keep it from eroding:

``Bullet.text`` and every other prose field are validated at load, so the file
the user hand edits cannot drift into the shapes that break the guard. Tags are
validated against the live vocabularies rather than accepted as free strings,
because a typo in a tag does not raise, it just quietly never matches, and a
bullet that never matches is a bullet that silently stopped existing.

``MasterResume.allowed_sentences`` is what the no-invention test checks the
rendered PDF against. It is computed from the same objects the renderer reads,
so the two cannot disagree about what the user actually wrote.
"""

from __future__ import annotations

import datetime as dt
import re
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Any, Literal, Self

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from shortlist.config_files import read_private_config
from shortlist.extract.vocabulary import load_vocabulary
from shortlist.score.config import load_scoring_config
from shortlist.settings import Settings, get_settings
from shortlist.tailor.sentences import normalize_line, split_sentences

# Tags that describe the shape of a bullet rather than a skill or a domain.
# Kept here rather than in a config file because the selection code reads them
# by name, so a new one is a code change either way.
STRUCTURAL_TAGS: frozenset[str] = frozenset(
    {
        "leadership",
        "mentoring",
        "documentation",
        "stakeholders",
        "cost_savings",
        "revenue",
        "scale",
        "reliability",
        "research",
        "benchmarks",
        "open_source",
        "startup",
        "enterprise",
    }
)

MIN_BULLETS = 30
MAX_PRIORITY = 3
_EM_DASH = "\u2014"
_EN_DASH = "\u2013"
_SMART_QUOTES = {"‘", "’", "“", "”"}
_MONTH = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")

Tag = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]*$", max_length=40)]


def _reject_em_dash(value: str, field_name: str) -> str:
    """The one hard formatting rule, enforced where the text is authored.

    Checked on the master file rather than on the rendered output because by the
    time it reaches a PDF the user has already sent it somewhere. Called on the
    raw value, before ``normalize_line`` touches it: that function folds a dash
    into a hyphen on purpose, for comparing text pulled out of a PDF, and
    running it first would quietly repair the thing this is looking for.
    """
    if _EM_DASH in value or _EN_DASH in value:
        msg = (
            f"{field_name} contains a dash character that is not allowed: "
            f"{value[:70]!r}. Use a comma, a colon, parentheses, or the word 'to' for a range."
        )
        raise ValueError(msg)
    for quote in _SMART_QUOTES:
        if quote in value:
            msg = (
                f"{field_name} contains a typographic quote {quote!r}. Use a straight "
                f"quote so the rendered PDF, the extracted text and this file all agree."
            )
            raise ValueError(msg)
    return value


class Bullet(BaseModel):
    """One achievement, written by the user, selected or not selected by the engine."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str = Field(pattern=r"^[a-z][a-z0-9-]*$", max_length=60)
    text: str = Field(min_length=40, max_length=700)
    tags: tuple[Tag, ...] = ()
    priority: int = Field(default=2, ge=1, le=MAX_PRIORITY)

    @field_validator("text")
    @classmethod
    def _clean_text(cls, value: str) -> str:
        return normalize_line(_reject_em_dash(value, "bullet text"))

    @property
    def sentences(self) -> tuple[str, ...]:
        return split_sentences(self.text)

    @property
    def tag_set(self) -> frozenset[str]:
        return frozenset(self.tags)


class SummaryVariant(BaseModel):
    """One opening paragraph. The engine picks exactly one, never blends two."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str = Field(pattern=r"^[a-z][a-z0-9_]*$", max_length=40)
    tags: tuple[Tag, ...] = ()
    text: str = Field(min_length=80, max_length=1200)
    default: bool = False

    @field_validator("text")
    @classmethod
    def _clean_text(cls, value: str) -> str:
        return normalize_line(_reject_em_dash(value, "summary text"))

    @property
    def sentences(self) -> tuple[str, ...]:
        return split_sentences(self.text)

    @property
    def tag_set(self) -> frozenset[str]:
        return frozenset(self.tags)


class Role(BaseModel):
    """One position, or one project. Holds more bullets than will fit, deliberately.

    A project is a Role with ``kind: project`` rather than a type of its own, and
    that is a deliberate choice about safety rather than about taste. Four
    separate checks prove the tailoring engine writes no sentence the user did
    not write, and every one of them walks the experience list. A parallel
    Project model would have needed each of those extended by hand, and the cost
    of forgetting one is a resume section nothing verifies. Sharing the type
    means projects inherit the guarantee by construction.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str = Field(pattern=r"^[a-z][a-z0-9-]*$", max_length=60)
    kind: Literal["role", "project"] = "role"
    company: str = Field(min_length=1, max_length=120)
    role: str = Field(min_length=1, max_length=120)
    location: str = Field(min_length=1, max_length=120)
    start: str
    end: str | None = None
    clients: str | None = None
    # Projects only. Printed after the name so a reader can go and look, which is
    # the entire reason a project is on a resume rather than a bullet.
    link: str | None = None
    locked_bullets: tuple[str, ...] = ()
    min_bullets: int = Field(default=2, ge=1, le=12)
    max_bullets: int = Field(default=7, ge=1, le=12)
    bullets: tuple[Bullet, ...]

    @field_validator("start", "end")
    @classmethod
    def _month_shape(cls, value: str | None) -> str | None:
        if value is None:
            return None
        if not _MONTH.match(value):
            msg = f"date {value!r} must be YYYY-MM, or null for a role still held"
            raise ValueError(msg)
        return value

    @field_validator("company", "role", "location", "clients")
    @classmethod
    def _clean(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return normalize_line(_reject_em_dash(value, "role field"))

    @model_validator(mode="after")
    def _check(self) -> Self:
        ids = [b.id for b in self.bullets]
        if len(ids) != len(set(ids)):
            duplicates = sorted({i for i in ids if ids.count(i) > 1})
            msg = f"role {self.id!r} repeats bullet ids {duplicates}"
            raise ValueError(msg)
        missing = [b for b in self.locked_bullets if b not in set(ids)]
        if missing:
            msg = f"role {self.id!r} locks bullet ids that do not exist in it: {missing}"
            raise ValueError(msg)
        if len(self.locked_bullets) > self.max_bullets:
            msg = (
                f"role {self.id!r} locks {len(self.locked_bullets)} bullets but caps at "
                f"{self.max_bullets}. A lock the cap cannot honour would drop silently."
            )
            raise ValueError(msg)
        if self.min_bullets > self.max_bullets:
            msg = f"role {self.id!r} has min_bullets above max_bullets"
            raise ValueError(msg)
        if self.end is not None and self.end < self.start:
            msg = f"role {self.id!r} ends before it starts"
            raise ValueError(msg)
        return self

    def bullet(self, bullet_id: str) -> Bullet | None:
        for item in self.bullets:
            if item.id == bullet_id:
                return item
        return None

    def date_range(self) -> str:
        """The rendered date line, in one unambiguous format.

        Spelled month and full year, because an ATS parser reading 03/04 has to
        guess a locale and a human reading it has to guess too.

        A plain hyphen between the two, not the word "to". Parsers look for a
        date, a separator and a date, and the separators they know are a hyphen
        and a dash; "November 2024 to Present" reads as one string to several of
        them and the role loses its dates. A hyphen rather than an en dash because
        the dash characters are banned from this document outright.
        """
        end = _spell_month(self.end) if self.end else "Present"
        return f"{_spell_month(self.start)} - {end}"

    def header_line(self) -> str:
        """The bold line above the bullets.

        A job is a role at a company in a place over a period. A project is a
        name, a one line description of what it is, and somewhere to go and look
        at it, and putting a location on one would be noise.
        """
        if self.kind == "project":
            tail = f" | {self.link}" if self.link else ""
            return f"{self.company} | {self.role}{tail}"
        return f"{self.role} | {self.company} | {self.location} | {self.date_range()}"


class SkillItem(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    name: str = Field(min_length=1, max_length=80)
    tags: tuple[Tag, ...] = ()

    @field_validator("name")
    @classmethod
    def _clean(cls, value: str) -> str:
        return normalize_line(_reject_em_dash(value, "skill name"))

    @property
    def tag_set(self) -> frozenset[str]:
        return frozenset(self.tags)


class SkillGroup(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    name: str = Field(min_length=1, max_length=60)
    items: tuple[SkillItem, ...] = Field(min_length=1)

    @model_validator(mode="after")
    def _unique(self) -> Self:
        names = [i.name.casefold() for i in self.items]
        if len(names) != len(set(names)):
            duplicates = sorted({n for n in names if names.count(n) > 1})
            msg = f"skill group {self.name!r} repeats {duplicates}"
            raise ValueError(msg)
        return self


class EducationEntry(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    degree: str = Field(min_length=1, max_length=160)
    institution: str = Field(min_length=1, max_length=160)
    location: str = Field(min_length=1, max_length=120)
    date: str

    @field_validator("date")
    @classmethod
    def _month_shape(cls, value: str) -> str:
        if not _MONTH.match(value):
            msg = f"education date {value!r} must be YYYY-MM"
            raise ValueError(msg)
        return value

    @field_validator("degree", "institution", "location")
    @classmethod
    def _clean(cls, value: str) -> str:
        return normalize_line(_reject_em_dash(value, "education field"))

    def line(self) -> str:
        return f"{self.degree} | {self.institution}, {self.location} | {_spell_month(self.date)}"


class Identity(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    name: str
    signature: str
    title: str
    subtitle: str
    location: str
    email: str
    phone: str
    linkedin: str
    github: str
    portfolio: str

    @field_validator("*")
    @classmethod
    def _clean(cls, value: str) -> str:
        return normalize_line(_reject_em_dash(value, "identity field"))

    def contact_line(self) -> str:
        return f"{self.location} | {self.phone} | {self.email}"

    def links_line(self) -> str:
        return f"{self.linkedin} | {self.github} | {self.portfolio}"


class LetterBlock(BaseModel):
    """One sentence or short paragraph the user wrote for cover letters.

    Letters are assembled from these plus facts quoted out of the posting. No
    part of a letter is generated prose, for the same reason no part of a
    resume is.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str = Field(pattern=r"^[a-z][a-z0-9-]*$", max_length=60)
    slot: str
    tags: tuple[Tag, ...] = ()
    text: str = Field(min_length=20, max_length=900)

    @field_validator("slot")
    @classmethod
    def _known_slot(cls, value: str) -> str:
        allowed = {"opening", "why_company", "systems", "closing", "signoff"}
        if value not in allowed:
            msg = f"letter block slot {value!r} must be one of {sorted(allowed)}"
            raise ValueError(msg)
        return value

    @field_validator("text")
    @classmethod
    def _clean(cls, value: str) -> str:
        return normalize_line(_reject_em_dash(value, "letter block text"))

    @property
    def sentences(self) -> tuple[str, ...]:
        return split_sentences(self.text)

    @property
    def tag_set(self) -> frozenset[str]:
        return frozenset(self.tags)


class MasterResume(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    version: int = Field(ge=1)
    identity: Identity
    summary_variants: tuple[SummaryVariant, ...] = Field(min_length=1)
    experience: tuple[Role, ...] = Field(min_length=1)
    skills: tuple[SkillGroup, ...] = Field(min_length=1)
    education: tuple[EducationEntry, ...] = Field(min_length=1)
    letter_blocks: tuple[LetterBlock, ...] = ()
    # How many projects one resume shows. The file can hold more than fit, the
    # same way it holds more bullets than fit, and the engine picks the ones
    # most relevant to the posting. Positions are never subject to this: a job
    # is a fact about the career, a project is a choice about the pitch.
    max_projects: int = Field(default=3, ge=0)

    @model_validator(mode="after")
    def _check(self) -> Self:
        bullet_ids = [b.id for role in self.experience for b in role.bullets]
        if len(bullet_ids) != len(set(bullet_ids)):
            duplicates = sorted({i for i in bullet_ids if bullet_ids.count(i) > 1})
            msg = (
                f"bullet ids must be unique across the whole file, because provenance is "
                f"recorded by id. Repeated: {duplicates}"
            )
            raise ValueError(msg)
        if len(bullet_ids) < MIN_BULLETS:
            msg = (
                f"the master resume holds {len(bullet_ids)} bullets. It is meant to hold more "
                f"content than fits on two pages, so tailoring has something to choose between. "
                f"Minimum is {MIN_BULLETS}."
            )
            raise ValueError(msg)
        variant_ids = [v.id for v in self.summary_variants]
        if len(variant_ids) != len(set(variant_ids)):
            msg = "summary variant ids must be unique"
            raise ValueError(msg)
        if sum(1 for v in self.summary_variants if v.default) != 1:
            msg = (
                "exactly one summary variant must be marked default. It is what a posting "
                "with no matching tags falls back to, and there is always such a posting."
            )
            raise ValueError(msg)
        role_ids = [r.id for r in self.experience]
        if len(role_ids) != len(set(role_ids)):
            msg = "role ids must be unique"
            raise ValueError(msg)
        if not any(r.kind == "role" for r in self.experience):
            msg = (
                "the file has projects and no paid positions. Projects support the "
                "experience section, they do not replace it."
            )
            raise ValueError(msg)
        for slot in ("opening", "closing", "signoff"):
            if not any(b.slot == slot for b in self.letter_blocks):
                msg = f"letter_blocks needs at least one block in the {slot!r} slot"
                raise ValueError(msg)
        return self

    def role(self, role_id: str) -> Role | None:
        for item in self.experience:
            if item.id == role_id:
                return item
        return None

    def bullet(self, bullet_id: str) -> tuple[Role, Bullet] | None:
        for role in self.experience:
            found = role.bullet(bullet_id)
            if found is not None:
                return role, found
        return None

    def variant(self, variant_id: str) -> SummaryVariant | None:
        for item in self.summary_variants:
            if item.id == variant_id:
                return item
        return None

    @property
    def default_variant(self) -> SummaryVariant:
        for item in self.summary_variants:
            if item.default:
                return item
        return self.summary_variants[0]

    @property
    def positions(self) -> tuple[Role, ...]:
        """Paid work, in file order."""
        return tuple(r for r in self.experience if r.kind == "role")

    @property
    def projects(self) -> tuple[Role, ...]:
        """Projects, in file order. Empty is a normal state."""
        return tuple(r for r in self.experience if r.kind == "project")

    @property
    def all_bullets(self) -> tuple[Bullet, ...]:
        """Every bullet in the file, positions and projects alike.

        What the no-invention checks compare a rendered PDF against, which is why
        projects had to live in the same list.
        """
        return tuple(b for role in self.experience for b in role.bullets)

    @property
    def all_tags(self) -> frozenset[str]:
        tags: set[str] = set()
        for bullet in self.all_bullets:
            tags |= bullet.tag_set
        for variant in self.summary_variants:
            tags |= variant.tag_set
        for group in self.skills:
            for item in group.items:
                tags |= item.tag_set
        for block in self.letter_blocks:
            tags |= block.tag_set
        return frozenset(tags)

    def allowed_sentences(self) -> frozenset[str]:
        """Every prose sentence the renderer is permitted to write.

        The no-invention test compares the sentences it reads back out of the
        generated PDF against this set. Structural lines, meaning the contact
        line, the role headers, the skills lines and the education lines, are
        assembled from fields rather than written as prose and are checked
        separately by ``allowed_structural_lines``.
        """
        out: set[str] = set()
        for variant in self.summary_variants:
            out.update(variant.sentences)
        for bullet in self.all_bullets:
            out.update(bullet.sentences)
        for block in self.letter_blocks:
            out.update(block.sentences)
        return frozenset(out)

    def allowed_structural_lines(self) -> frozenset[str]:
        """Every non-prose line the renderer may write, exactly as it may write it."""
        out: set[str] = {
            self.identity.name,
            self.identity.signature,
            self.identity.subtitle,
            self.identity.contact_line(),
            self.identity.links_line(),
        }
        for role in self.experience:
            out.add(role.header_line())
            if role.clients:
                out.add(role.clients)
        for entry in self.education:
            out.add(entry.line())
        return frozenset(out)

    def allowed_skill_items(self) -> frozenset[str]:
        return frozenset(item.name for group in self.skills for item in group.items)

    def skill_group(self, name: str) -> SkillGroup | None:
        for group in self.skills:
            if group.name == name:
                return group
        return None


def _spell_month(value: str) -> str:
    year, month = value.split("-")
    return f"{dt.date(int(year), int(month), 1):%B} {year}"


def known_tags(settings: Settings | None = None) -> frozenset[str]:
    """The tag vocabulary a master resume may draw on.

    Union of the canonical skill ids, the scoring domain tags and the structural
    tags above. Validated rather than trusted because an unrecognised tag does
    not fail loudly, it just never matches anything, and a bullet that never
    matches has quietly left the resume.
    """
    resolved = settings or get_settings()
    config_dir = Path(resolved.config_dir)
    vocabulary = load_vocabulary(config_dir / "skills.yaml")
    scoring = load_scoring_config(config_dir / "scoring.yaml")
    return frozenset(vocabulary.skills) | frozenset(scoring.domain_bonus) | STRUCTURAL_TAGS


def load_master_resume(
    path: Path, *, validate_tags: bool = True, settings: Settings | None = None
) -> MasterResume:
    raw: Any = yaml.safe_load(read_private_config(path)) or {}
    if not isinstance(raw, dict):
        msg = f"{path} does not contain a YAML mapping"
        raise ValueError(msg)
    resume = MasterResume.model_validate(raw)
    if validate_tags:
        unknown = sorted(resume.all_tags - known_tags(settings))
        if unknown:
            msg = (
                f"{path} uses tags that are in neither config/skills.yaml, the scoring domain "
                f"list, nor the structural tag set: {unknown}. A tag that matches nothing is a "
                f"bullet that silently stopped competing for a slot."
            )
            raise ValueError(msg)
    return resume


@lru_cache(maxsize=4)
def get_master_resume(path: Path) -> MasterResume:
    return load_master_resume(path)
