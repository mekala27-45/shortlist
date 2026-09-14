"""The structured requirement model extracted from a job description.

This is the response model handed to the extraction provider. It is deliberately
flat and deliberately closed: every list field is normalized against a
controlled vocabulary after extraction, so that scoring compares like with like
rather than comparing "PyTorch" to "pytorch" to "Torch".
"""

from __future__ import annotations

from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from shortlist.schema.enums import RemoteType, Seniority, SponsorshipStatement

# Free text the extractor may emit for these lists is capped so a pathological
# description cannot blow up a row.
_MAX_LIST = 60
_MAX_ITEM_CHARS = 80


class Requirements(BaseModel):
    """What a posting asks for.

    Every field is optional in the sense that a description may not state it.
    ``None`` means not stated. It never means zero.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    min_years_experience: Annotated[int | None, Field(ge=0, le=40)] = None
    max_years_experience: Annotated[int | None, Field(ge=0, le=40)] = None

    required_skills: list[str] = Field(default_factory=list)
    preferred_skills: list[str] = Field(default_factory=list)

    required_degree: str | None = None
    requires_clearance: bool = False
    requires_citizenship: bool = False
    sponsorship_statement: SponsorshipStatement = SponsorshipStatement.UNSPECIFIED

    seniority: Seniority = Seniority.UNSPECIFIED
    remote_policy: RemoteType = RemoteType.UNSPECIFIED
    onsite_days_per_week: Annotated[int | None, Field(ge=0, le=7)] = None

    domain_tags: list[str] = Field(default_factory=list)
    tech_stack: list[str] = Field(default_factory=list)
    red_flags: list[str] = Field(default_factory=list)

    @field_validator(
        "required_skills", "preferred_skills", "domain_tags", "tech_stack", "red_flags"
    )
    @classmethod
    def _clean_list(cls, value: list[str]) -> list[str]:
        seen: set[str] = set()
        out: list[str] = []
        for raw in value:
            item = " ".join(str(raw).split())[:_MAX_ITEM_CHARS].strip()
            if not item:
                continue
            key = item.casefold()
            if key in seen:
                continue
            seen.add(key)
            out.append(item)
            if len(out) >= _MAX_LIST:
                break
        return out

    @model_validator(mode="after")
    def _years_are_ordered(self) -> Requirements:
        lo, hi = self.min_years_experience, self.max_years_experience
        if lo is not None and hi is not None and lo > hi:
            # Descriptions do say "8 to 5 years". Swap rather than reject, and
            # do not lose the posting over a typo in someone else's copy.
            object.__setattr__(self, "min_years_experience", hi)
            object.__setattr__(self, "max_years_experience", lo)
        return self

    @property
    def is_onsite_only(self) -> bool:
        return self.remote_policy is RemoteType.ONSITE


# Values the extractor is allowed to emit in red_flags. Anything outside this
# set is dropped during normalization so the filter config stays meaningful.
KNOWN_RED_FLAGS: frozenset[str] = frozenset(
    {
        "unpaid",
        "commission_only",
        "agency_repost",
        "ghost_posting_signals",
        "excessive_requirements",
        "unpaid_trial",
        "pay_to_apply",
    }
)

# Domain tags the scorer understands. The extractor may emit others; they are
# kept on the row for reading but contribute nothing to the domain bonus.
KNOWN_DOMAIN_TAGS: frozenset[str] = frozenset(
    {
        "pricing",
        "forecasting",
        "recsys",
        "nlp",
        "llm_eval",
        "agent_eval",
        "platform",
        "mlops",
        "infra",
        "vision",
        "fraud",
        "healthcare",
        "retail",
        "search",
        "ads",
        "finance",
        "supply_chain",
        "robotics",
        "speech",
        "security",
    }
)
