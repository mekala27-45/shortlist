"""Hard filters.

Cheap, applied before scoring, and they remove most of the volume. Every rule
records a verdict with a reason, and the verdict is stored on the posting row,
so a posting that never reached the user can always be asked about.

Two rules deserve their reasoning stated where someone will read it.

``onsite_outside_commute`` rejects an onsite role only when the location parsed
into something recognisable and that something is outside the commute set. An
unparsed location is a gap in the parser, and rejecting a good role because of
one is the expensive failure; the posting is kept and the parse gap is visible.

``will_not_sponsor`` flags rather than rejects. That is deliberate and it is the
setting to tune once the future sponsorship question is settled. The dashboard
shows the count of flagged roles so the cost of the setting stays visible.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime

from shortlist.logging_setup import get_logger
from shortlist.normalize.title import extract_seniority
from shortlist.schema.canonical import FilterVerdict, JobPosting
from shortlist.schema.enums import (
    EmploymentType,
    RemoteType,
    Seniority,
    SponsorshipStatement,
)
from shortlist.schema.requirements import Requirements
from shortlist.score.config import FilterConfig, FilterRule

log = get_logger(__name__)


@dataclass(slots=True)
class FilterOutcome:
    """What the filters concluded about one posting."""

    rejected_by: FilterVerdict | None
    flags: list[FilterVerdict]

    @property
    def rejected(self) -> bool:
        return self.rejected_by is not None


def apply_filters(
    posting: JobPosting, config: FilterConfig, *, now: datetime | None = None
) -> FilterOutcome:
    """Run every enabled rule. The first rejection wins and stops the rest."""
    moment = now or datetime.now(UTC)
    flags: list[FilterVerdict] = []
    requirements = posting.requirements

    for rule in config.rules:
        if not rule.enabled:
            continue
        verdict = _evaluate(rule, posting, requirements, moment)
        if verdict is None:
            continue
        if rule.action == "reject":
            log.debug(
                "filter.rejected",
                job_id=str(posting.id),
                company=posting.company_raw,
                title=posting.title,
                rule=rule.id,
            )
            return FilterOutcome(rejected_by=verdict, flags=flags)
        flags.append(verdict)

    return FilterOutcome(rejected_by=None, flags=flags)


def _evaluate(  # noqa: PLR0911, PLR0912
    # One branch per rule and one early return per fire. Splitting a dispatcher
    # like this into helpers moves the logic away from the config it mirrors.
    rule: FilterRule,
    posting: JobPosting,
    reqs: Requirements | None,
    now: datetime,
) -> FilterVerdict | None:
    """Return a verdict when the rule fires, None when it does not."""

    def verdict(detail: str) -> FilterVerdict:
        return FilterVerdict(rule=rule.id, action=rule.action, reason=f"{rule.reason}: {detail}")

    match rule.id:
        case "requires_clearance":
            if reqs and reqs.requires_clearance:
                return verdict("the description states a clearance requirement")

        case "requires_citizenship":
            if reqs and reqs.requires_citizenship:
                return verdict("the description states a citizenship requirement")

        case "seniority_out_of_band":
            levels = {str(s) for s in rule.params.get("reject_seniority", [])}
            level = _effective_seniority(posting, reqs)
            if level.value in levels:
                return verdict(f"seniority reads as {level.value}")

        case "experience_ceiling":
            ceiling = rule.params.get("max_min_years")
            if (
                reqs
                and isinstance(ceiling, int)
                and reqs.min_years_experience is not None
                and reqs.min_years_experience > ceiling
            ):
                return verdict(f"asks for {reqs.min_years_experience} years, ceiling is {ceiling}")

        case "onsite_outside_commute":
            return _commute_verdict(rule, posting, reqs, verdict)

        case "work_outside_us":
            # The gap the commute rule leaves open. That one returns early for
            # anything remote, so a remote role in Berlin was never examined
            # again and went straight through to scoring. Arbeitnow alone is
            # heavily European and returned 800 postings in one run.
            #
            # An unknown country is still never a rejection: most postings do
            # not name one, and a parser gap is not evidence of a foreign job.
            # That is the same rule the commute filter follows, for the same
            # reason.
            country = (posting.location.country or "").upper()
            if country and country not in _ALLOWED_COUNTRIES:
                return verdict(f"{posting.location.display} is outside the US")

        case "posting_too_old":
            limit = rule.params.get("max_age_days")
            if isinstance(limit, int) and posting.posted_at is not None:
                age = (now - posting.posted_at).days
                if age > limit:
                    return verdict(f"posted {age} days ago")

        case "disqualifying_red_flag":
            disqualifying = {str(f) for f in rule.params.get("red_flags", [])}
            if reqs:
                hit = sorted(set(reqs.red_flags) & disqualifying)
                if hit:
                    return verdict(", ".join(hit))

        case "employment_type_intern":
            reject = {str(t) for t in rule.params.get("reject_employment_types", ["intern"])}
            if posting.employment_type.value in reject:
                return verdict(f"employment type is {posting.employment_type.value}")
            if reqs and reqs.seniority is Seniority.INTERN:
                return verdict("the description describes an internship")

        case "will_not_sponsor":
            if reqs and reqs.sponsorship_statement is SponsorshipStatement.WILL_NOT_SPONSOR:
                return verdict("stated in the description")

        case "agency_repost":
            if posting.is_agency_repost:
                return verdict(f"{posting.company_raw} is on the agency list")

        case "salary_below_floor":
            floor = rule.params.get("minimum_annual")
            if isinstance(floor, int | float) and posting.salary is not None:
                low, high = posting.salary.annualized()
                # The top of the band is what is judged, not the bottom. A range
                # of 80k to 130k is a job worth having and its floor is only the
                # number they open at.
                top = high if high is not None else low
                if top is not None and top < floor:
                    return verdict(f"tops out at {top:,.0f}, below {floor:,.0f}")

        case "non_target_role":
            if posting.title_normalized == "non_target":
                return verdict(f"{posting.title!r} is not an engineering role")

        case _:
            log.warning("filter.unknown_rule", rule=rule.id)

    return None


def _effective_seniority(posting: JobPosting, reqs: Requirements | None) -> Seniority:
    """Seniority from the extracted requirements, falling back to the title."""
    if reqs is not None and reqs.seniority is not Seniority.UNSPECIFIED:
        return reqs.seniority
    return extract_seniority(posting.title)


# Where he can take a job. US only, and the territories, which are US employment
# for every purpose that matters here.
_ALLOWED_COUNTRIES = frozenset({"US", "USA", "PR", "GU", "VI", "MP", "AS"})


def _commute_verdict(  # noqa: PLR0911
    rule: FilterRule,
    posting: JobPosting,
    reqs: Requirements | None,
    make: Callable[[str], FilterVerdict],
) -> FilterVerdict | None:
    remote_type = posting.location.remote_type
    if reqs is not None and reqs.remote_policy is not RemoteType.UNSPECIFIED:
        remote_type = reqs.remote_policy

    if remote_type is RemoteType.REMOTE:
        return None

    country = (posting.location.country or "").upper()
    state = (posting.location.state or "").upper()
    city = (posting.location.city or "").casefold()

    # A role outside the US that is not remote is not commutable from Teaneck,
    # whether or not the posting bothered to say "onsite". This is the one place
    # the rule fires on an unspecified arrangement, because the country alone
    # settles it.
    if country and country != "US":
        return make(f"{posting.location.display} is outside the US and is not remote")

    if remote_type is RemoteType.UNSPECIFIED:
        return None

    if not state and not city:
        # Unparsed location. Never reject on a parser gap.
        return None

    states = {str(s).upper() for s in rule.params.get("commute_states", [])}
    cities = {str(c).casefold() for c in rule.params.get("commute_cities", [])}

    if state and state in states:
        return None
    if city and city in cities:
        return None
    if state or city:
        return make(f"{posting.location.display} is outside the commute set")
    return None


def rejection_counts(outcomes: list[FilterOutcome]) -> dict[str, int]:
    """Rejections grouped by rule, for the run report."""
    counts: dict[str, int] = {}
    for outcome in outcomes:
        if outcome.rejected_by is not None:
            counts[outcome.rejected_by.rule] = counts.get(outcome.rejected_by.rule, 0) + 1
    return counts


def flag_counts(outcomes: list[FilterOutcome]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for outcome in outcomes:
        for flag in outcome.flags:
            counts[flag.rule] = counts.get(flag.rule, 0) + 1
    return counts


EMPLOYMENT_TYPES_THAT_ARE_JOBS = frozenset(
    {EmploymentType.FULL_TIME, EmploymentType.CONTRACT, EmploymentType.UNSPECIFIED}
)
