"""RawPosting to JobPosting.

One function, one place. Every adapter's output passes through here, so a
normalization change lands on every source at once and an adapter never has to
know what the canonical shape looks like.
"""

from __future__ import annotations

from datetime import UTC, datetime

from shortlist.dedupe.key import build_identity
from shortlist.normalize.company import normalize_company, normalize_domain
from shortlist.normalize.location import parse_location
from shortlist.normalize.text import to_plain_text
from shortlist.normalize.title import canonical_role, clean_title
from shortlist.normalize.url import canonicalize_url, domain_of, is_aggregator_url
from shortlist.schema.canonical import JobPosting, Salary, Sighting, content_hash
from shortlist.schema.enums import EmploymentType, SalaryPeriod
from shortlist.schema.raw import RawPosting

_EMPLOYMENT_MAP: dict[str, EmploymentType] = {
    "full_time": EmploymentType.FULL_TIME,
    "fulltime": EmploymentType.FULL_TIME,
    "full-time": EmploymentType.FULL_TIME,
    "full time": EmploymentType.FULL_TIME,
    "permanent": EmploymentType.FULL_TIME,
    "regular": EmploymentType.FULL_TIME,
    "part_time": EmploymentType.PART_TIME,
    "parttime": EmploymentType.PART_TIME,
    "part-time": EmploymentType.PART_TIME,
    "part time": EmploymentType.PART_TIME,
    "contract": EmploymentType.CONTRACT,
    "contractor": EmploymentType.CONTRACT,
    "c2c": EmploymentType.CONTRACT,
    "freelance": EmploymentType.CONTRACT,
    "consultant": EmploymentType.CONTRACT,
    "temporary": EmploymentType.TEMPORARY,
    "temp": EmploymentType.TEMPORARY,
    "seasonal": EmploymentType.TEMPORARY,
    "intern": EmploymentType.INTERN,
    "internship": EmploymentType.INTERN,
    "co-op": EmploymentType.INTERN,
    "coop": EmploymentType.INTERN,
    "apprenticeship": EmploymentType.INTERN,
}

_PERIOD_MAP: dict[str, SalaryPeriod] = {
    "year": SalaryPeriod.YEAR,
    "yearly": SalaryPeriod.YEAR,
    "annual": SalaryPeriod.YEAR,
    "annually": SalaryPeriod.YEAR,
    "per year": SalaryPeriod.YEAR,
    "yr": SalaryPeriod.YEAR,
    "month": SalaryPeriod.MONTH,
    "monthly": SalaryPeriod.MONTH,
    "mo": SalaryPeriod.MONTH,
    "week": SalaryPeriod.WEEK,
    "weekly": SalaryPeriod.WEEK,
    "day": SalaryPeriod.DAY,
    "daily": SalaryPeriod.DAY,
    "hour": SalaryPeriod.HOUR,
    "hourly": SalaryPeriod.HOUR,
    "hr": SalaryPeriod.HOUR,
}

# Below this, a yearly figure is almost certainly an hourly rate a source
# mislabelled. Above the upper bound it is almost certainly a typo or a
# lifetime figure. Both are recorded as unposted rather than believed.
_MIN_CREDIBLE_ANNUAL = 20_000.0
_MAX_CREDIBLE_ANNUAL = 2_000_000.0


def map_employment_type(raw: str | None, title: str = "") -> EmploymentType:
    """Employment type from the source field, falling back to the title."""
    if raw:
        key = raw.strip().casefold().replace("_", " ").replace("-", " ")
        for candidate, mapped in _EMPLOYMENT_MAP.items():
            normalized_candidate = candidate.replace("_", " ").replace("-", " ")
            if key == normalized_candidate:
                return mapped
        for candidate, mapped in _EMPLOYMENT_MAP.items():
            if candidate.replace("_", " ").replace("-", " ") in key:
                return mapped
    lowered = title.casefold()
    if any(w in lowered for w in ("intern", "co-op", "coop")):
        return EmploymentType.INTERN
    if "contract" in lowered:
        return EmploymentType.CONTRACT
    return EmploymentType.UNSPECIFIED


def map_salary(raw: RawPosting) -> Salary:
    """Salary, with implausible figures discarded rather than stored.

    A source that reports 45 as salary_min for an annual role is reporting an
    hourly rate without saying so. Storing that as posted compensation would
    poison every analytics query that groups by whether salary was posted.
    """
    period = _PERIOD_MAP.get((raw.salary_period_raw or "").strip().casefold())
    lo, hi = raw.salary_min, raw.salary_max

    if period is None and lo is not None:
        # Infer from magnitude. This is the only inference made here and it is
        # conservative: values that could be either are left unlabelled.
        if lo < 500:
            period = SalaryPeriod.HOUR
        elif lo >= _MIN_CREDIBLE_ANNUAL:
            period = SalaryPeriod.YEAR

    salary = Salary(minimum=lo, maximum=hi, currency=(raw.salary_currency or None), period=period)
    annual_lo, annual_hi = salary.annualized()
    for value in (annual_lo, annual_hi):
        if value is not None and not (_MIN_CREDIBLE_ANNUAL <= value <= _MAX_CREDIBLE_ANNUAL):
            return Salary()
    return salary


def normalize_posting(raw: RawPosting, *, now: datetime | None = None) -> JobPosting:
    """Canonical posting from one adapter's output."""
    seen_at = now or datetime.now(UTC)

    description = to_plain_text(raw.description_raw, is_html=raw.description_is_html)
    location = parse_location(
        raw.location_raw,
        remote_hint=raw.is_remote_hint,
        extra_text=f"{raw.title} {description[:600]}",
    )

    apply_url = canonicalize_url(raw.apply_url)
    # A domain the adapter asserted beats one guessed from the URL, and a URL
    # domain is only usable when the URL is not an aggregator redirect.
    domain = normalize_domain(raw.company_domain)
    if domain is None and not is_aggregator_url(apply_url):
        domain = normalize_domain(domain_of(apply_url))

    identity = build_identity(
        company=raw.company,
        company_domain=domain,
        title=raw.title,
        location=location,
    )

    sighting = Sighting(
        adapter=raw.adapter,
        source_tier=raw.source_tier,
        source_confidence=raw.source_confidence,
        url=apply_url,
        external_id=raw.external_id,
        first_seen_at=seen_at,
        last_seen_at=seen_at,
    )

    return JobPosting(
        id=identity.posting_id,
        dedupe_key=identity.dedupe_key,
        source=raw.adapter,
        source_url=apply_url,
        source_confidence=raw.source_confidence,
        sightings=[sighting],
        company=normalize_company(raw.company) or raw.company.casefold(),
        company_raw=raw.company,
        company_domain=domain,
        title=clean_title(raw.title) or raw.title,
        title_normalized=canonical_role(raw.title),
        title_key=identity.title_key,
        location=location,
        employment_type=map_employment_type(raw.employment_type_raw, raw.title),
        description_raw=description,
        description_hash=content_hash(description) if description else "",
        salary=map_salary(raw),
        posted_at=_as_utc(raw.posted_at),
        first_seen_at=seen_at,
        last_seen_at=seen_at,
    )


def _as_utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value.astimezone(UTC) if value.tzinfo else value.replace(tzinfo=UTC)
