"""SQLModel tables.

These are storage shapes, not domain shapes. The domain shape is
``shortlist.schema.canonical.JobPosting`` and the repository layer converts
between the two. Keeping them apart means a column rename is a migration and a
mapper change, not a change to every module that reads a posting.

Structured sub-objects live in JSONB. Postgres indexes into JSONB well enough
for the queries this system runs, and the alternative is eleven more tables for
data that is always read as a whole.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import (
    Boolean,
    Column,
    DateTime,
    Float,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel

# Constraint names, defined once and imported wherever an upsert names one.
# A hand-typed constraint name in an ON CONFLICT clause fails only at runtime,
# on the first write, which on a cron schedule means at 3am.
UQ_COMPANY_ATS = "uq_company_ats_company"
UQ_COMPANY_ALIAS = "uq_company_alias"
UQ_TARGET_COMPANY = "uq_target_company"
UQ_SIGHTING_IDENTITY = "uq_sighting_identity"
UQ_ADAPTER_RUN = "uq_adapter_run"
UQ_PREPARED_APPLICATION = "uq_prepared_application_job"


def utcnow() -> datetime:
    return datetime.now(UTC)


def _ts(**kwargs: Any) -> Column[Any]:
    return Column(DateTime(timezone=True), **kwargs)


class JobPostingRow(SQLModel, table=True):
    """One requisition."""

    __tablename__ = "job_posting"
    __table_args__ = (
        Index("ix_job_posting_dedupe_key", "dedupe_key", unique=True),
        Index("ix_job_posting_title_location", "title_key", "location_key"),
        Index("ix_job_posting_company_domain", "company_domain"),
        Index("ix_job_posting_status_score", "status", "score_total"),
        Index("ix_job_posting_open_seen", "closed_at", "last_seen_at"),
        Index("ix_job_posting_description_hash", "description_hash"),
    )

    id: uuid.UUID = Field(primary_key=True)
    dedupe_key: str = Field(sa_column=Column(String(64), nullable=False))

    source: str = Field(sa_column=Column(String(64), nullable=False))
    source_url: str = Field(sa_column=Column(Text, nullable=False))
    source_confidence: str = Field(sa_column=Column(String(16), nullable=False))

    company: str = Field(sa_column=Column(String(300), nullable=False))
    company_raw: str = Field(sa_column=Column(String(300), nullable=False))
    company_domain: str | None = Field(default=None, sa_column=Column(String(253)))

    title: str = Field(sa_column=Column(String(400), nullable=False))
    title_normalized: str = Field(sa_column=Column(String(64), nullable=False))
    title_key: str = Field(sa_column=Column(String(400), nullable=False))

    location_key: str = Field(sa_column=Column(String(200), nullable=False, default="unspecified"))
    location: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSONB, nullable=False))
    employment_type: str = Field(sa_column=Column(String(24), nullable=False))

    description_raw: str = Field(default="", sa_column=Column(Text, nullable=False, default=""))
    description_hash: str = Field(
        default="", sa_column=Column(String(64), nullable=False, default="")
    )

    salary: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSONB, nullable=False))
    salary_is_posted: bool = Field(
        default=False, sa_column=Column(Boolean, nullable=False, default=False)
    )

    posted_at: datetime | None = Field(default=None, sa_column=_ts())
    first_seen_at: datetime = Field(sa_column=_ts(nullable=False))
    last_seen_at: datetime = Field(sa_column=_ts(nullable=False))
    closed_at: datetime | None = Field(default=None, sa_column=_ts())

    requirements: dict[str, Any] | None = Field(default=None, sa_column=Column(JSONB))
    extraction_method: str | None = Field(default=None, sa_column=Column(String(24)))

    score: dict[str, Any] | None = Field(default=None, sa_column=Column(JSONB))
    score_total: float | None = Field(default=None, sa_column=Column(Float))
    score_band: str | None = Field(default=None, sa_column=Column(String(16)))

    # Hard filter outcome. Kept on the row rather than in a side table so that
    # "why did this never reach me" is one query and never a join.
    filtered: bool = Field(default=False, sa_column=Column(Boolean, nullable=False, default=False))
    filter_rule: str | None = Field(default=None, sa_column=Column(String(64)))
    filter_reason: str | None = Field(default=None, sa_column=Column(Text))
    filter_flags: list[dict[str, Any]] = Field(
        default_factory=list, sa_column=Column(JSONB, nullable=False, default=list)
    )

    status: str = Field(sa_column=Column(String(24), nullable=False))

    is_agency_repost: bool = Field(
        default=False, sa_column=Column(Boolean, nullable=False, default=False)
    )
    agency_repost_of: uuid.UUID | None = Field(default=None)
    agency_similarity: float | None = Field(default=None, sa_column=Column(Float))

    created_at: datetime = Field(default_factory=utcnow, sa_column=_ts(nullable=False))
    updated_at: datetime = Field(default_factory=utcnow, sa_column=_ts(nullable=False))


class PostingSightingRow(SQLModel, table=True):
    """One source's observation of one posting.

    ``missed_runs`` is incremented only when the owning adapter succeeded in a
    run and did not return this posting. An adapter that failed must never be
    allowed to close every posting it owns, which is why the increment is
    conditional and lives next to the adapter identity.
    """

    __tablename__ = "posting_sighting"
    __table_args__ = (
        UniqueConstraint("job_id", "adapter", "source_ref", name=UQ_SIGHTING_IDENTITY),
        Index("ix_sighting_adapter_seen", "adapter", "last_seen_at"),
    )

    id: int | None = Field(default=None, primary_key=True)
    job_id: uuid.UUID = Field(foreign_key="job_posting.id", index=True)
    adapter: str = Field(sa_column=Column(String(64), nullable=False))
    source_ref: str = Field(sa_column=Column(String(512), nullable=False))
    source_tier: str = Field(sa_column=Column(String(24), nullable=False))
    source_confidence: str = Field(sa_column=Column(String(16), nullable=False))
    url: str = Field(sa_column=Column(Text, nullable=False))
    external_id: str | None = Field(default=None, sa_column=Column(String(256)))
    first_seen_at: datetime = Field(sa_column=_ts(nullable=False))
    last_seen_at: datetime = Field(sa_column=_ts(nullable=False))
    missed_runs: int = Field(default=0, sa_column=Column(Integer, nullable=False, default=0))


class CompanyAtsRow(SQLModel, table=True):
    """Resolver cache: company name to ATS board token.

    Misses are cached too, with a shorter TTL. Without negative caching the
    resolver re-probes six endpoints for every unresolvable company on every
    run, which is both slow and rude.
    """

    __tablename__ = "company_ats"
    __table_args__ = (
        UniqueConstraint("company_normalized", name=UQ_COMPANY_ATS),
        Index("ix_company_ats_expires", "expires_at"),
    )

    id: int | None = Field(default=None, primary_key=True)
    company_normalized: str = Field(sa_column=Column(String(300), nullable=False))
    company_raw: str = Field(sa_column=Column(String(300), nullable=False))
    company_domain: str | None = Field(default=None, sa_column=Column(String(253)))
    ats_vendor: str | None = Field(default=None, sa_column=Column(String(32)))
    board_token: str | None = Field(default=None, sa_column=Column(String(200)))
    board_url: str | None = Field(default=None, sa_column=Column(Text))
    resolved: bool = Field(default=False, sa_column=Column(Boolean, nullable=False, default=False))
    attempts: dict[str, Any] = Field(
        default_factory=dict, sa_column=Column(JSONB, nullable=False, default=dict)
    )
    careers_url: str | None = Field(default=None, sa_column=Column(Text))
    checked_at: datetime = Field(default_factory=utcnow, sa_column=_ts(nullable=False))
    expires_at: datetime = Field(sa_column=_ts(nullable=False))


class CompanyAliasRow(SQLModel, table=True):
    """Name to domain mapping, used to merge clusters after a rename or rebrand.

    Populated by the resolver and by any sighting that carries both a name and a
    domain. This is the only place two different company names are ever allowed
    to become one identity, and it always requires a domain as corroboration.
    """

    __tablename__ = "company_alias"
    __table_args__ = (UniqueConstraint("alias_normalized", name=UQ_COMPANY_ALIAS),)

    id: int | None = Field(default=None, primary_key=True)
    alias_normalized: str = Field(sa_column=Column(String(300), nullable=False))
    alias_raw: str = Field(sa_column=Column(String(300), nullable=False))
    company_domain: str = Field(sa_column=Column(String(253), nullable=False, index=True))
    evidence: str = Field(sa_column=Column(String(64), nullable=False))
    created_at: datetime = Field(default_factory=utcnow, sa_column=_ts(nullable=False))


class RequirementCacheRow(SQLModel, table=True):
    """Extraction output keyed by description hash. Each posting is parsed once."""

    __tablename__ = "requirement_cache"

    description_hash: str = Field(sa_column=Column(String(64), primary_key=True))
    requirements: dict[str, Any] = Field(sa_column=Column(JSONB, nullable=False))
    method: str = Field(sa_column=Column(String(24), nullable=False))
    model: str | None = Field(default=None, sa_column=Column(String(128)))
    prompt_version: str = Field(sa_column=Column(String(16), nullable=False))
    input_tokens: int | None = Field(default=None, sa_column=Column(Integer))
    output_tokens: int | None = Field(default=None, sa_column=Column(Integer))
    created_at: datetime = Field(default_factory=utcnow, sa_column=_ts(nullable=False))


class EmbeddingCacheRow(SQLModel, table=True):
    """Embedding keyed by description hash, with the producing model recorded.

    The model name is part of the primary key. Mixing vectors from two encoders
    in one cosine comparison produces numbers that look fine and mean nothing.
    """

    __tablename__ = "embedding_cache"

    content_hash: str = Field(sa_column=Column(String(64), primary_key=True))
    model: str = Field(sa_column=Column(String(128), primary_key=True))
    method: str = Field(sa_column=Column(String(32), nullable=False))
    dimensions: int = Field(sa_column=Column(Integer, nullable=False))
    vector: list[float] = Field(sa_column=Column(JSONB, nullable=False))
    created_at: datetime = Field(default_factory=utcnow, sa_column=_ts(nullable=False))


class SemanticCalibrationRow(SQLModel, table=True):
    """Observed cosine similarity distribution, per encoder.

    The semantic component is rescaled against this rather than used raw,
    because raw cosine against a resume sits in a narrow band and a raw score
    would make the component nearly constant across postings.
    """

    __tablename__ = "semantic_calibration"

    model: str = Field(sa_column=Column(String(128), primary_key=True))
    sample_count: int = Field(default=0, sa_column=Column(Integer, nullable=False, default=0))
    sum_value: float = Field(default=0.0, sa_column=Column(Float, nullable=False, default=0.0))
    sum_squares: float = Field(default=0.0, sa_column=Column(Float, nullable=False, default=0.0))
    minimum: float | None = Field(default=None, sa_column=Column(Float))
    maximum: float | None = Field(default=None, sa_column=Column(Float))
    quantiles: list[float] = Field(
        default_factory=list, sa_column=Column(JSONB, nullable=False, default=list)
    )
    updated_at: datetime = Field(default_factory=utcnow, sa_column=_ts(nullable=False))


class IngestionRunRow(SQLModel, table=True):
    """One ingestion run."""

    __tablename__ = "ingestion_run"
    __table_args__ = (Index("ix_run_started", "started_at"),)

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    started_at: datetime = Field(default_factory=utcnow, sa_column=_ts(nullable=False))
    finished_at: datetime | None = Field(default=None, sa_column=_ts())
    status: str = Field(sa_column=Column(String(16), nullable=False))
    trigger: str = Field(sa_column=Column(String(32), nullable=False))

    raw_postings: int = Field(default=0, sa_column=Column(Integer, nullable=False, default=0))
    new_postings: int = Field(default=0, sa_column=Column(Integer, nullable=False, default=0))
    merged_postings: int = Field(default=0, sa_column=Column(Integer, nullable=False, default=0))
    reposts_detected: int = Field(default=0, sa_column=Column(Integer, nullable=False, default=0))
    closed_postings: int = Field(default=0, sa_column=Column(Integer, nullable=False, default=0))
    filtered_postings: int = Field(default=0, sa_column=Column(Integer, nullable=False, default=0))
    scored_postings: int = Field(default=0, sa_column=Column(Integer, nullable=False, default=0))
    extractions_performed: int = Field(
        default=0, sa_column=Column(Integer, nullable=False, default=0)
    )
    extractions_cached: int = Field(default=0, sa_column=Column(Integer, nullable=False, default=0))
    notes: dict[str, Any] = Field(
        default_factory=dict, sa_column=Column(JSONB, nullable=False, default=dict)
    )


class AdapterRunRow(SQLModel, table=True):
    """Per adapter outcome inside a run. The first thing to read when a run looks wrong."""

    __tablename__ = "adapter_run"
    __table_args__ = (
        UniqueConstraint("run_id", "adapter", name=UQ_ADAPTER_RUN),
        Index("ix_adapter_run_outcome", "adapter", "outcome"),
    )

    id: int | None = Field(default=None, primary_key=True)
    run_id: uuid.UUID = Field(foreign_key="ingestion_run.id", index=True)
    adapter: str = Field(sa_column=Column(String(64), nullable=False))
    outcome: str = Field(sa_column=Column(String(16), nullable=False))
    postings_returned: int = Field(default=0, sa_column=Column(Integer, nullable=False, default=0))
    requests_made: int = Field(default=0, sa_column=Column(Integer, nullable=False, default=0))
    duration_seconds: float = Field(
        default=0.0, sa_column=Column(Float, nullable=False, default=0.0)
    )
    disabled_reason: str | None = Field(default=None, sa_column=Column(Text))
    errors: list[dict[str, Any]] = Field(
        default_factory=list, sa_column=Column(JSONB, nullable=False, default=list)
    )


class RobotsCacheRow(SQLModel, table=True):
    """robots.txt per host, with the crawl delay it declared.

    Fetched before any request to a generic career page and honoured. A host
    that disallows the path is not fetched, and the refusal is recorded on the
    run so it is visible rather than silent.
    """

    __tablename__ = "robots_cache"

    host: str = Field(sa_column=Column(String(253), primary_key=True))
    body: str = Field(default="", sa_column=Column(Text, nullable=False, default=""))
    fetched_at: datetime = Field(default_factory=utcnow, sa_column=_ts(nullable=False))
    status_code: int | None = Field(default=None, sa_column=Column(Integer))
    crawl_delay_seconds: float | None = Field(default=None, sa_column=Column(Float))
    reachable: bool = Field(default=True, sa_column=Column(Boolean, nullable=False, default=True))


class HttpCacheRow(SQLModel, table=True):
    """Conditional request state for the generic career page adapter."""

    __tablename__ = "http_cache"

    url: str = Field(sa_column=Column(String(1024), primary_key=True))
    etag: str | None = Field(default=None, sa_column=Column(String(256)))
    last_modified: str | None = Field(default=None, sa_column=Column(String(128)))
    body_hash: str | None = Field(default=None, sa_column=Column(String(64)))
    status_code: int | None = Field(default=None, sa_column=Column(Integer))
    fetched_at: datetime = Field(default_factory=utcnow, sa_column=_ts(nullable=False))


class GmailMessageRow(SQLModel, table=True):
    """Alert emails already parsed, so a message is never processed twice."""

    __tablename__ = "gmail_message"
    __table_args__ = (Index("ix_gmail_message_received", "received_at"),)

    message_id: str = Field(sa_column=Column(String(128), primary_key=True))
    thread_id: str | None = Field(default=None, sa_column=Column(String(128)))
    sender: str = Field(sa_column=Column(String(320), nullable=False))
    subject: str = Field(default="", sa_column=Column(Text, nullable=False, default=""))
    parser: str | None = Field(default=None, sa_column=Column(String(64)))
    postings_extracted: int = Field(default=0, sa_column=Column(Integer, nullable=False, default=0))
    parse_error: str | None = Field(default=None, sa_column=Column(Text))
    received_at: datetime | None = Field(default=None, sa_column=_ts())
    processed_at: datetime = Field(default_factory=utcnow, sa_column=_ts(nullable=False))


class TargetCompanyRow(SQLModel, table=True):
    """The watchlist. Editable from the dashboard, seeded from config."""

    __tablename__ = "target_company"
    __table_args__ = (UniqueConstraint("company_normalized", name=UQ_TARGET_COMPANY),)

    id: int | None = Field(default=None, primary_key=True)
    company_normalized: str = Field(sa_column=Column(String(300), nullable=False))
    company_raw: str = Field(sa_column=Column(String(300), nullable=False))
    company_domain: str | None = Field(default=None, sa_column=Column(String(253)))
    careers_url: str | None = Field(default=None, sa_column=Column(Text))
    tags: list[str] = Field(
        default_factory=list, sa_column=Column(JSONB, nullable=False, default=list)
    )
    source: str = Field(
        default="config", sa_column=Column(String(32), nullable=False, default="config")
    )
    active: bool = Field(default=True, sa_column=Column(Boolean, nullable=False, default=True))
    last_checked_at: datetime | None = Field(default=None, sa_column=_ts())
    open_role_count: int = Field(default=0, sa_column=Column(Integer, nullable=False, default=0))
    matching_role_count: int = Field(
        default=0, sa_column=Column(Integer, nullable=False, default=0)
    )
    created_at: datetime = Field(default_factory=utcnow, sa_column=_ts(nullable=False))


__all__ = [
    "UQ_ADAPTER_RUN",
    "UQ_COMPANY_ALIAS",
    "UQ_COMPANY_ATS",
    "UQ_SIGHTING_IDENTITY",
    "UQ_TARGET_COMPANY",
    "AdapterRunRow",
    "CompanyAliasRow",
    "CompanyAtsRow",
    "EmbeddingCacheRow",
    "GmailMessageRow",
    "HttpCacheRow",
    "IngestionRunRow",
    "JobPostingRow",
    "PostingSightingRow",
    "RequirementCacheRow",
    "RobotsCacheRow",
    "SemanticCalibrationRow",
    "TargetCompanyRow",
    "utcnow",
]


class PreparedApplicationRow(SQLModel, table=True):
    """One posting, prepared: tailored resume, answer sheet, cover letter.

    One row per posting rather than one per attempt. Re-preparing a posting
    replaces the row and rewrites the artifacts, because the interesting history
    is the application's outcome, not how many times the resume was rebuilt.

    The file paths point into the artifact directory rather than at bytes in the
    database. A resume is an artifact of a run: it is reproducible from the
    posting and the master file, and putting a few hundred kilobytes of PDF in
    every row buys nothing that a rebuild does not.
    """

    __tablename__ = "prepared_application"
    __table_args__ = (
        UniqueConstraint("job_id", name=UQ_PREPARED_APPLICATION),
        Index("ix_prepared_application_prepared_at", "prepared_at"),
        Index("ix_prepared_application_batch", "batch_id"),
    )

    id: int | None = Field(default=None, primary_key=True)
    job_id: uuid.UUID = Field(foreign_key="job_posting.id", index=True)
    batch_id: str | None = Field(default=None, sa_column=Column(String(64)))

    resume_variant: str = Field(sa_column=Column(String(40), nullable=False))
    resume_docx_path: str = Field(sa_column=Column(Text, nullable=False))
    resume_pdf_path: str = Field(sa_column=Column(Text, nullable=False))
    resume_page_count: int = Field(default=0, sa_column=Column(Integer, nullable=False, default=0))
    bullets_selected: list[str] = Field(
        default_factory=list, sa_column=Column(JSONB, nullable=False, default=list)
    )
    tailoring_diff: dict[str, Any] = Field(
        default_factory=dict, sa_column=Column(JSONB, nullable=False, default=dict)
    )
    keyword_coverage_before: float = Field(
        default=0.0, sa_column=Column(Float, nullable=False, default=0.0)
    )
    keyword_coverage_after: float = Field(
        default=0.0, sa_column=Column(Float, nullable=False, default=0.0)
    )

    answer_sheet: dict[str, Any] = Field(
        default_factory=dict, sa_column=Column(JSONB, nullable=False, default=dict)
    )
    needs_attention: list[str] = Field(
        default_factory=list, sa_column=Column(JSONB, nullable=False, default=list)
    )
    open_questions: list[str] = Field(
        default_factory=list, sa_column=Column(JSONB, nullable=False, default=list)
    )

    cover_letter: dict[str, Any] = Field(
        default_factory=dict, sa_column=Column(JSONB, nullable=False, default=dict)
    )
    cover_letter_path: str | None = Field(default=None, sa_column=Column(Text))
    letter_needs_review: bool = Field(
        default=True, sa_column=Column(Boolean, nullable=False, default=True)
    )

    prepared_at: datetime = Field(default_factory=utcnow, sa_column=_ts(nullable=False))
