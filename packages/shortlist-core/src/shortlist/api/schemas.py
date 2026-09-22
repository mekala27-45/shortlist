"""Response models for the API.

Separate from the canonical domain models on purpose. The dashboard should not
break because a column was renamed, and the domain model should not grow fields
because a chart wanted them.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class ScoreComponentOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    weight: float
    raw: float
    points: float
    detail: str


class SightingOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    adapter: str
    source_tier: str
    source_confidence: str
    url: str
    first_seen_at: datetime
    last_seen_at: datetime
    missed_runs: int


class JobSummary(BaseModel):
    """One card on the Today page or one row on the board."""

    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    company: str
    company_domain: str | None
    title: str
    role: str
    location: str
    remote_type: str
    employment_type: str
    apply_url: str
    status: str

    score: float | None
    band: str | None
    explanation: str | None
    strongest_matches: list[str] = Field(default_factory=list)
    missing_skills: list[str] = Field(default_factory=list)

    salary_min: float | None = None
    salary_max: float | None = None
    salary_currency: str | None = None
    salary_posted: bool = False

    # What the posting asks for, on the row rather than buried in the detail
    # payload. It is the figure that decides whether a job is reachable, so it
    # belongs where he is deciding. None means the posting named no number,
    # which is most of them.
    min_years_experience: int | None = None
    max_years_experience: int | None = None
    seniority: str | None = None

    posted_at: datetime | None
    first_seen_at: datetime
    last_seen_at: datetime
    closed_at: datetime | None
    days_live: int | None
    age_days_when_seen: int | None

    sources: list[str] = Field(default_factory=list)
    source_confidence: str
    is_agency_repost: bool = False
    flags: list[str] = Field(default_factory=list)
    extraction_method: str | None = None
    # Decided by the state machine, never by a list of status names kept in
    # the browser, so every list that offers a "mark sent" control agrees
    # with it and with every other list.
    already_sent: bool = False
    # The same score folded into the four dimensions a recruiter reads it in,
    # with the top five missing keywords. Arithmetic on the components above,
    # so it cannot disagree with them.
    recruiter_score: dict[str, Any] | None = None


class RequirementsOut(BaseModel):
    model_config = ConfigDict(extra="allow")


class JobDetail(JobSummary):
    """Everything the detail page shows."""

    description: str
    description_hash: str
    requirements: dict[str, Any] | None = None
    components: list[ScoreComponentOut] = Field(default_factory=list)
    matched_skills: list[str] = Field(default_factory=list)
    band_reason: str = ""
    sightings: list[SightingOut] = Field(default_factory=list)
    filter_rule: str | None = None
    filter_reason: str | None = None
    filter_flags: list[dict[str, Any]] = Field(default_factory=list)


class Page(BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: list[JobSummary]
    total: int
    limit: int
    offset: int


class TodayBatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: list[JobSummary]
    cap: int
    prepared_today: int
    submitted_today: int
    remaining: int
    generated_at: datetime
    # When the most recent ingestion run started. Anything first seen at or
    # after this came out of that run, which is what "new" means here: not
    # "today", because two runs in a day would blur together, and not "not yet
    # opened", because this system does not track what he has read.
    new_since: datetime | None = None
    new_count: int = 0


class AdapterRunOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    adapter: str
    outcome: str
    postings_returned: int
    requests_made: int
    duration_seconds: float
    disabled_reason: str | None
    error_count: int
    errors: list[dict[str, Any]] = Field(default_factory=list)


class RunOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    started_at: datetime
    finished_at: datetime | None
    status: str
    trigger: str
    raw_postings: int
    new_postings: int
    merged_postings: int
    reposts_detected: int
    closed_postings: int
    filtered_postings: int
    scored_postings: int
    extractions_performed: int
    extractions_cached: int
    notes: dict[str, Any] = Field(default_factory=dict)
    adapters: list[AdapterRunOut] = Field(default_factory=list)


class CompanyOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: int
    company: str
    company_domain: str | None
    careers_url: str | None
    tags: list[str]
    active: bool
    ats_vendor: str | None
    board_url: str | None
    ats_checked_at: datetime | None
    open_roles: int
    matching_roles: int


class PipelineCounts(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: str
    count: int


class StatsOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    open_postings: int
    closed_postings: int
    filtered_postings: int
    agency_reposts: int
    by_band: dict[str, int]
    by_status: dict[str, int]
    by_source: dict[str, int]
    score_histogram: list[dict[str, Any]]
    skill_gaps: list[dict[str, Any]]
    last_run: RunOut | None = None


class PreparedSummary(BaseModel):
    """One prepared application, as the Today page lists it."""

    model_config = ConfigDict(extra="forbid")

    job_id: uuid.UUID
    batch_id: str | None
    company: str
    title: str
    score_total: float | None
    score_band: str | None
    apply_url: str
    resume_variant: str
    resume_page_count: int
    bullets_selected: list[str]
    keyword_coverage_before: float
    keyword_coverage_after: float
    needs_attention: list[str]
    letter_needs_review: bool
    letter_review_note: str
    prepared_at: datetime
    # The Today list renders a "mark sent" control, and without these it had no
    # way to know the answer was already recorded. The control then reset on
    # every navigation and the user could not tell what he had already applied
    # to, which is the one thing that list exists to tell him.
    status: str
    # Decided by the state machine, not by the browser, so the two cannot drift.
    already_sent: bool


class PreparedDetail(PreparedSummary):
    """The same plus everything the detail page shows.

    The tailoring diff is the interesting one: which bullets were selected,
    which were dropped, and the reason for each. It is the only way to tell
    whether the engine is choosing sensibly, and reading it is how the tags in
    the master file get tuned.
    """

    tailoring_diff: dict[str, Any] = Field(default_factory=dict)
    answer_sheet: dict[str, Any] = Field(default_factory=dict)
    cover_letter: dict[str, Any] = Field(default_factory=dict)
    open_questions: list[str] = Field(default_factory=list)
