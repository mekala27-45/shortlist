"""The canonical posting.

One requisition, one row, however many sources saw it. Everything downstream
reads this shape and nothing downstream reads an adapter's output directly.

A note on ``title_normalized`` and ``title_key``, because they look redundant
and are not. ``title_normalized`` is the canonical role from the taxonomy and
is what the scorer compares. ``title_key`` is the cleaned posting title with
seniority retained, and is what the dedupe hash uses. Deduping on the taxonomy
alone would collapse "ML Engineer" and "Senior ML Engineer" at the same company
into one row, and those are two different requisitions with two different
hiring managers.
"""

from __future__ import annotations

import hashlib
import uuid
from datetime import UTC, datetime
from typing import Annotated, Any, Self

from pydantic import BaseModel, ConfigDict, Field, computed_field, model_validator

from shortlist.schema.enums import (
    ApplicationStatus,
    EmploymentType,
    RemoteType,
    SalaryPeriod,
    ScoreBand,
    SourceConfidence,
    SourceTier,
)
from shortlist.schema.requirements import Requirements

# Stable namespace for uuid5. Changing this value renumbers every posting in
# the database, so it is frozen for the life of the project.
SHORTLIST_UUID_NAMESPACE = uuid.UUID("6f2c1d3e-9a44-5b7c-8e21-0c5f7a9b4d13")

# Below this many characters a description is a snippet, not a job description.
# The extractor and the partial-posting enricher both read this constant so that
# "worth enriching" and "worth extracting" cannot drift apart.
MIN_DESCRIPTION_CHARS = 240


class Location(BaseModel):
    """Structured location.

    ``remote_type`` is the field that matters for filtering. ``raw`` is kept
    because location strings carry information no parser recovers, such as
    "Hybrid, 3 days in our Jersey City office".
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    raw: str | None = None
    city: str | None = None
    state: str | None = None
    country: str | None = None
    remote_type: RemoteType = RemoteType.UNSPECIFIED

    @model_validator(mode="before")
    @classmethod
    def _drop_computed(cls, value: Any) -> Any:
        """Allow a serialized Location to round trip.

        ``key`` is a computed field, so it appears in ``model_dump`` output and
        would be rejected on the way back in by ``extra="forbid"``. Persisted
        rows are written without it, but a row written by an older build still
        has it and must still load.
        """
        if isinstance(value, dict) and "key" in value:
            return {k: v for k, v in value.items() if k != "key"}
        return value

    @computed_field  # type: ignore[prop-decorator]
    @property
    def key(self) -> str:
        """The component of the dedupe hash that represents place.

        Remote roles key on the word remote rather than on whatever city the
        posting happens to name, because the same remote requisition is listed
        as "Remote", "Remote, US" and "New York, NY (Remote)" across sources.
        """
        if self.remote_type is RemoteType.REMOTE:
            return "remote"
        parts = [p for p in (self.city, self.state, self.country) if p]
        return "|".join(p.strip().casefold() for p in parts) if parts else "unspecified"

    @property
    def display(self) -> str:
        if self.remote_type is RemoteType.REMOTE and not self.city:
            return "Remote"
        parts = [p for p in (self.city, self.state) if p]
        base = ", ".join(parts) if parts else (self.raw or "Unspecified")
        if self.remote_type is RemoteType.HYBRID:
            return f"{base} (hybrid)"
        if self.remote_type is RemoteType.REMOTE:
            return f"{base} (remote)"
        return base


class Salary(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    minimum: float | None = None
    maximum: float | None = None
    currency: str | None = None
    period: SalaryPeriod | None = None

    @property
    def is_posted(self) -> bool:
        """Whether the employer published compensation.

        Tracked as a first class signal because response rate by whether salary
        was posted is one of the more useful things this system can measure.
        """
        return self.minimum is not None or self.maximum is not None

    def annualized(self) -> tuple[float | None, float | None]:
        """Both bounds converted to a yearly figure, for comparison only."""
        factor = {
            SalaryPeriod.YEAR: 1.0,
            SalaryPeriod.MONTH: 12.0,
            SalaryPeriod.WEEK: 52.0,
            SalaryPeriod.DAY: 260.0,
            SalaryPeriod.HOUR: 2080.0,
        }.get(self.period or SalaryPeriod.YEAR, 1.0)
        lo = self.minimum * factor if self.minimum is not None else None
        hi = self.maximum * factor if self.maximum is not None else None
        return lo, hi


class Sighting(BaseModel):
    """One source's view of a posting.

    A requisition that appears on Greenhouse, Adzuna, JSearch and a LinkedIn
    alert email is one row with four sightings, not four rows.
    """

    model_config = ConfigDict(extra="forbid")

    adapter: str
    source_tier: SourceTier
    source_confidence: SourceConfidence
    url: str
    external_id: str | None = None
    first_seen_at: datetime
    last_seen_at: datetime
    missed_runs: int = 0


class ScoreComponent(BaseModel):
    """One term of the weighted score, stored so the dashboard can explain it."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    name: str
    weight: float
    raw: float = Field(ge=0.0, le=1.0)
    points: float
    detail: str = ""


class FilterVerdict(BaseModel):
    """Why a posting was rejected or flagged, recorded so nothing vanishes silently."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    rule: str
    action: str  # reject | flag
    reason: str


class Score(BaseModel):
    """The fit score and everything needed to justify it."""

    model_config = ConfigDict(extra="forbid")

    total: Annotated[float, Field(ge=0.0, le=100.0)]
    band: ScoreBand
    components: list[ScoreComponent] = Field(default_factory=list)
    matched_skills: list[str] = Field(default_factory=list)
    missing_skills: list[str] = Field(default_factory=list)
    strongest_matches: list[str] = Field(default_factory=list)
    band_reason: str = ""
    flags: list[FilterVerdict] = Field(default_factory=list)
    scored_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    scorer_version: str = "1"

    @property
    def explanation(self) -> str:
        """The one field you will read more than any other."""
        strong = "; ".join(self.strongest_matches[:3]) or "no standout matches"
        missing = ", ".join(self.missing_skills[:3]) or "nothing material missing"
        return (
            f"{self.total:.0f}/100 {self.band.value}. "
            f"Strongest: {strong}. Missing: {missing}. {self.band_reason}"
        )


class JobPosting(BaseModel):
    """The canonical posting. One requisition."""

    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    dedupe_key: str

    # Provenance. ``source`` is the adapter whose description we kept.
    source: str
    source_url: str
    source_confidence: SourceConfidence
    sightings: list[Sighting] = Field(default_factory=list)

    company: str
    company_raw: str
    company_domain: str | None = None

    title: str
    title_normalized: str
    title_key: str

    location: Location = Field(default_factory=Location)
    employment_type: EmploymentType = EmploymentType.UNSPECIFIED

    description_raw: str = ""
    description_hash: str = ""

    salary: Salary = Field(default_factory=Salary)

    posted_at: datetime | None = None
    first_seen_at: datetime
    last_seen_at: datetime
    closed_at: datetime | None = None

    requirements: Requirements | None = None
    score: Score | None = None
    status: ApplicationStatus = ApplicationStatus.DISCOVERED

    is_agency_repost: bool = False
    agency_repost_of: uuid.UUID | None = None

    @model_validator(mode="after")
    def _identity_matches_key(self) -> Self:
        expected = uuid.uuid5(SHORTLIST_UUID_NAMESPACE, self.dedupe_key)
        if self.id != expected:
            msg = (
                f"JobPosting.id {self.id} does not derive from dedupe_key "
                f"{self.dedupe_key!r}. Build postings through "
                "shortlist.dedupe.key.build_identity so the two never drift."
            )
            raise ValueError(msg)
        return self

    @property
    def days_live(self) -> int | None:
        """Days between the posting going up and now, or between up and close.

        Time to apply against response rate is one of the more interesting
        things this system can measure, and it needs this number.
        """
        if self.posted_at is None:
            return None
        end = self.closed_at or datetime.now(UTC)
        return max(0, (end - self.posted_at).days)

    @property
    def age_days_when_seen(self) -> int | None:
        if self.posted_at is None:
            return None
        return max(0, (self.first_seen_at - self.posted_at).days)

    @property
    def has_full_description(self) -> bool:
        """Whether there is enough text to extract requirements from.

        The threshold matches the extractor's, so "worth enriching" and "worth
        extracting" cannot drift apart.
        """
        return len(self.description_raw.strip()) >= MIN_DESCRIPTION_CHARS

    @property
    def source_adapters(self) -> list[str]:
        return sorted({s.adapter for s in self.sightings})

    @property
    def is_open(self) -> bool:
        return self.closed_at is None


def content_hash(text: str) -> str:
    """sha256 over normalized description text.

    The cache key for both requirement extraction and embeddings. Whitespace is
    collapsed first so that an unchanged description reformatted by a source
    does not force a re-extraction.
    """
    collapsed = " ".join(text.split())
    return hashlib.sha256(collapsed.encode("utf-8")).hexdigest()
