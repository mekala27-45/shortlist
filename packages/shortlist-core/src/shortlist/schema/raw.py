"""What an adapter returns.

``RawPosting`` is the boundary between a source and the rest of the system. It
holds what the source actually said, plus the minimum the adapter can assert
about the source itself. Nothing here is normalized; that happens once, in one
place, so that a normalization bug is one bug rather than fourteen.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, Field, field_validator

from shortlist.schema.enums import SourceConfidence, SourceTier


class RawPosting(BaseModel):
    """One posting as a single source described it."""

    model_config = ConfigDict(extra="forbid")

    # --- Provenance -------------------------------------------------------
    adapter: Annotated[str, Field(min_length=1, max_length=64)]
    source_tier: SourceTier
    source_confidence: SourceConfidence = SourceConfidence.FULL
    external_id: str | None = None
    fetched_at: datetime

    # --- The posting ------------------------------------------------------
    company: Annotated[str, Field(min_length=1, max_length=300)]
    company_domain: str | None = None
    title: Annotated[str, Field(min_length=1, max_length=400)]
    apply_url: Annotated[str, Field(min_length=1)]
    listing_url: str | None = None

    location_raw: str | None = None
    is_remote_hint: bool | None = None
    employment_type_raw: str | None = None

    description_raw: str = ""
    description_is_html: bool = False

    salary_min: float | None = None
    salary_max: float | None = None
    salary_currency: str | None = None
    salary_period_raw: str | None = None

    posted_at: datetime | None = None
    closes_at: datetime | None = None

    department: str | None = None
    team: str | None = None

    # Anything a source gives that has no home above. Kept so an adapter can be
    # improved later without a re-fetch, and so a shape change is inspectable.
    extra: dict[str, Any] = Field(default_factory=dict)

    @field_validator("company", "title")
    @classmethod
    def _collapse_whitespace(cls, value: str) -> str:
        return " ".join(value.split())

    @field_validator("company_domain")
    @classmethod
    def _bare_domain(cls, value: str | None) -> str | None:
        if not value:
            return None
        cleaned = value.strip().lower()
        for prefix in ("https://", "http://"):
            cleaned = cleaned.removeprefix(prefix)
        cleaned = cleaned.split("/")[0].removeprefix("www.")
        return cleaned or None

    @property
    def has_description(self) -> bool:
        return len(self.description_raw.strip()) >= 200


class AdapterError(BaseModel):
    """A failure an adapter chose to record rather than raise.

    A source that refuses one company must not take down a run that is pulling
    from forty. These accumulate on the run record and are printed at the end.
    """

    model_config = ConfigDict(extra="forbid")

    adapter: str
    target: str | None = None
    kind: str
    message: str
    status_code: int | None = None
    retryable: bool = False


class AdapterResult(BaseModel):
    """Everything one adapter produced in one run."""

    model_config = ConfigDict(extra="forbid")

    adapter: str
    postings: list[RawPosting] = Field(default_factory=list)
    errors: list[AdapterError] = Field(default_factory=list)
    requests_made: int = 0
    duration_seconds: float = 0.0
    disabled_reason: str | None = None

    #: False when the adapter could not observe its full listing this run. That
    #: happens when a conditional request answered 304 and the body was not
    #: re-sent, and when a target failed for a transport reason rather than
    #: because it is gone. A run like that must not be allowed to close
    #: anything: "I did not see it" and "it is gone" are different statements.
    enumerated_fully: bool = True

    #: How many boards, companies or queries this adapter tried, and how many
    #: of those failed outright. An adapter where every target failed returned
    #: zero postings and succeeded at nothing, and reporting it as a success
    #: would let it close every posting it owns.
    targets_attempted: int = 0
    targets_failed: int = 0

    @property
    def succeeded(self) -> bool:
        """True when the adapter ran and got something out of its sources.

        A failure against one board out of forty is not an unsuccessful run.
        Every board failing is, even though no exception escaped: the adapter
        returned nothing and observed nothing, and calling that a success would
        let the closer treat a total outage as forty closed requisitions.
        """
        if self.disabled_reason is not None:
            return False
        if any(e.kind == "adapter_failed" for e in self.errors):
            return False
        return not (self.targets_attempted > 0 and self.targets_failed >= self.targets_attempted)
