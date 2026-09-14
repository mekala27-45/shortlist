"""Pydantic models used at every boundary in the system."""

from shortlist.schema.canonical import (
    FilterVerdict,
    JobPosting,
    Location,
    Salary,
    Score,
    ScoreComponent,
    Sighting,
    content_hash,
)
from shortlist.schema.enums import (
    AdapterOutcome,
    ApplicationStatus,
    AtsVendor,
    EmbeddingMethod,
    EmploymentType,
    ExtractionMethod,
    RemoteType,
    RunStatus,
    SalaryPeriod,
    ScoreBand,
    Seniority,
    SourceConfidence,
    SourceTier,
    SponsorshipStatement,
)
from shortlist.schema.raw import AdapterError, AdapterResult, RawPosting
from shortlist.schema.requirements import Requirements

__all__ = [
    "AdapterError",
    "AdapterOutcome",
    "AdapterResult",
    "ApplicationStatus",
    "AtsVendor",
    "EmbeddingMethod",
    "EmploymentType",
    "ExtractionMethod",
    "FilterVerdict",
    "JobPosting",
    "Location",
    "RawPosting",
    "RemoteType",
    "Requirements",
    "RunStatus",
    "Salary",
    "SalaryPeriod",
    "Score",
    "ScoreBand",
    "ScoreComponent",
    "Seniority",
    "Sighting",
    "SourceConfidence",
    "SourceTier",
    "SponsorshipStatement",
    "content_hash",
]
