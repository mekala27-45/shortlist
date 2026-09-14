"""Closed vocabularies used across the canonical schema.

These are str enums so they land in Postgres as readable text and survive a
psql session without a decoder ring.
"""

from __future__ import annotations

from enum import StrEnum


class SourceConfidence(StrEnum):
    """How complete the posting is as received.

    ``partial`` means the source gave a truncated description, which is what an
    alert email carries. A partial posting is scored on title alone until it is
    enriched from a full source.
    """

    FULL = "full"
    PARTIAL = "partial"


class SourceTier(StrEnum):
    """Ranking used to choose between competing sightings of one requisition.

    Lower ordinal wins. A direct ATS apply URL always beats an aggregator
    redirect, because redirects expire and sometimes land on a signup wall.
    """

    ATS = "ats"
    COMPANY_SITE = "company_site"
    AGGREGATOR = "aggregator"
    EMAIL_ALERT = "email_alert"


SOURCE_TIER_RANK: dict[SourceTier, int] = {
    SourceTier.ATS: 0,
    SourceTier.COMPANY_SITE: 1,
    SourceTier.AGGREGATOR: 2,
    SourceTier.EMAIL_ALERT: 3,
}


class RemoteType(StrEnum):
    ONSITE = "onsite"
    HYBRID = "hybrid"
    REMOTE = "remote"
    UNSPECIFIED = "unspecified"


class EmploymentType(StrEnum):
    FULL_TIME = "full_time"
    CONTRACT = "contract"
    INTERN = "intern"
    PART_TIME = "part_time"
    TEMPORARY = "temporary"
    UNSPECIFIED = "unspecified"


class Seniority(StrEnum):
    INTERN = "intern"
    JUNIOR = "junior"
    MID = "mid"
    SENIOR = "senior"
    STAFF = "staff"
    PRINCIPAL = "principal"
    MANAGER = "manager"
    DIRECTOR = "director"
    VP = "vp"
    UNSPECIFIED = "unspecified"


SENIORITY_ORDER: dict[Seniority, int] = {
    Seniority.INTERN: 0,
    Seniority.JUNIOR: 1,
    Seniority.MID: 2,
    Seniority.SENIOR: 3,
    Seniority.STAFF: 4,
    Seniority.PRINCIPAL: 5,
    Seniority.MANAGER: 6,
    Seniority.DIRECTOR: 7,
    Seniority.VP: 8,
    Seniority.UNSPECIFIED: 2,
}


class SponsorshipStatement(StrEnum):
    NONE = "none"
    WILL_SPONSOR = "will_sponsor"
    WILL_NOT_SPONSOR = "will_not_sponsor"
    UNSPECIFIED = "unspecified"


class SalaryPeriod(StrEnum):
    YEAR = "year"
    MONTH = "month"
    WEEK = "week"
    DAY = "day"
    HOUR = "hour"


class ScoreBand(StrEnum):
    """What the score triggers downstream.

    ``TIER_A`` gets full tailoring and a custom letter and is held for careful
    review. ``ARCHIVE`` is stored but never surfaced.
    """

    TIER_A = "tier_a"
    TIER_B = "tier_b"
    TIER_C = "tier_c"
    ARCHIVE = "archive"


class ApplicationStatus(StrEnum):
    """The state machine.

    Forward transitions are driven by the pipeline and the Gmail watcher.
    ``ghosted`` is automatic at 21 days after ``submitted`` with no classified
    inbound mail.
    """

    DISCOVERED = "discovered"
    SCORED = "scored"
    QUEUED = "queued"
    PREPARED = "prepared"
    SUBMITTED = "submitted"
    ACKNOWLEDGED = "acknowledged"
    ASSESSMENT = "assessment"
    SCREEN = "screen"
    INTERVIEWING = "interviewing"
    ONSITE = "onsite"
    OFFER = "offer"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"
    GHOSTED = "ghosted"
    CLOSED = "closed"


TERMINAL_STATUSES: frozenset[ApplicationStatus] = frozenset(
    {
        ApplicationStatus.REJECTED,
        ApplicationStatus.WITHDRAWN,
        ApplicationStatus.GHOSTED,
        ApplicationStatus.CLOSED,
    }
)


class AtsVendor(StrEnum):
    GREENHOUSE = "greenhouse"
    LEVER = "lever"
    ASHBY = "ashby"
    WORKABLE = "workable"
    SMARTRECRUITERS = "smartrecruiters"
    RECRUITEE = "recruitee"
    BAMBOOHR = "bamboohr"
    ICIMS = "icims"
    TALEO = "taleo"
    WORKDAY = "workday"
    UNKNOWN = "unknown"


class ExtractionMethod(StrEnum):
    """Which extractor produced a Requirements row.

    Stored on every row. An analytics query that mixes the two without knowing
    which is which is measuring the extractor, not the market.
    """

    LLM = "llm"
    VOCABULARY = "vocabulary"


class EmbeddingMethod(StrEnum):
    SENTENCE_TRANSFORMERS = "sentence_transformers"
    HASHED_LEXICAL = "hashed_lexical"


class RunStatus(StrEnum):
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    PARTIAL = "partial"
    FAILED = "failed"


class AdapterOutcome(StrEnum):
    """Per-adapter result inside a run.

    This distinction carries real weight: closed-posting detection only counts
    a posting as missing when its source adapter actually succeeded. An adapter
    that timed out must not silently close every job it owns.
    """

    SUCCEEDED = "succeeded"
    FAILED = "failed"
    SKIPPED = "skipped"
    DISABLED = "disabled"
