"""USAJOBS search API.

    GET https://data.usajobs.gov/api/search

Free with a registered key. The API requires the registered email in the
User-Agent header and the key in Authorization-Key, which is why the settings
class refuses to start with one and not the other.

Federal postings carry clearance and citizenship requirements far more often
than private ones, and the hard filters reject on both, so most of what this
source returns will be filtered. That is the point: it costs one request and
occasionally surfaces a role nothing else carries.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from shortlist.adapters.base import MultiTargetAdapter
from shortlist.adapters.http import HttpClient
from shortlist.adapters.parsing import coerce_datetime, coerce_float, dig, first_text, join_sections
from shortlist.adapters.ratelimit import RateLimitPolicy
from shortlist.schema.enums import SourceTier
from shortlist.schema.raw import RawPosting

BASE_URL = "https://data.usajobs.gov/api/search"
RESULTS_PER_PAGE = 50

DEFAULT_KEYWORDS: tuple[str, ...] = ("machine learning engineer", "data scientist")

_PAY_INTERVAL = {
    "PA": "year",
    "PH": "hour",
    "PD": "day",
    "PW": "week",
    "PM": "month",
    "BW": "week",
}


class UsaJobsAdapter(MultiTargetAdapter):
    name = "usajobs"
    source_tier = SourceTier.AGGREGATOR
    rate_limit = RateLimitPolicy(min_interval_seconds=1.0, max_concurrency=1)

    def __init__(self, keywords: Sequence[str] = DEFAULT_KEYWORDS, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._keywords = list(keywords)

    def disabled_reason(self) -> str | None:
        if not (self.settings.usajobs_api_key and self.settings.usajobs_user_agent_email):
            return "SHORTLIST_USAJOBS_API_KEY and SHORTLIST_USAJOBS_USER_AGENT_EMAIL are not set"
        return None

    def targets(self) -> Sequence[str]:
        return self._keywords

    def client(self, **kwargs: Any) -> HttpClient:
        assert self.settings.usajobs_api_key is not None
        assert self.settings.usajobs_user_agent_email is not None
        kwargs.setdefault(
            "default_headers",
            {
                "Authorization-Key": self.settings.usajobs_api_key.get_secret_value(),
                "User-Agent": self.settings.usajobs_user_agent_email,
                "Host": "data.usajobs.gov",
            },
        )
        return super().client(**kwargs)

    async def collect_target(self, client: HttpClient, target: str) -> list[RawPosting]:
        payload = await client.get_json(
            BASE_URL,
            params={
                "Keyword": target,
                "ResultsPerPage": RESULTS_PER_PAGE,
                "WhoMayApply": "public",
            },
        )
        items = dig(payload, "SearchResult", "SearchResultItems", default=None)
        if not isinstance(items, list):
            self.record_error(
                "unexpected_payload", "no SearchResultItems in the USAJOBS response", target=target
            )
            return []

        out: list[RawPosting] = []
        for item in items:
            descriptor = item.get("MatchedObjectDescriptor") if isinstance(item, dict) else None
            if isinstance(descriptor, dict) and (posting := self._to_posting(descriptor, target)):
                out.append(posting)
        return out

    def _to_posting(self, job: dict[str, Any], keyword: str) -> RawPosting | None:
        title = first_text(job.get("PositionTitle"))
        company = first_text(job.get("OrganizationName"), job.get("DepartmentName"))
        apply_uris = [u for u in (job.get("ApplyURI") or []) if isinstance(u, str)]
        url = first_text(*apply_uris, job.get("PositionURI"))
        if not (title and company and url):
            return None

        locations = [
            first_text(loc.get("LocationName"))
            for loc in job.get("PositionLocation", [])
            if isinstance(loc, dict)
        ]
        details = dig(job, "UserArea", "Details", default={}) or {}
        remuneration = job.get("PositionRemuneration") or []
        pay = remuneration[0] if remuneration and isinstance(remuneration[0], dict) else {}

        return self.safe_build(
            target=keyword,
            external_id=first_text(job.get("PositionID")) or url,
            company=company,
            title=title,
            apply_url=url,
            listing_url=first_text(job.get("PositionURI")),
            location_raw=first_text(*[loc for loc in locations if loc]),
            employment_type_raw=first_text(
                *[s.get("Name") for s in job.get("PositionSchedule", []) if isinstance(s, dict)]
            ),
            description_raw=join_sections(
                first_text(details.get("JobSummary"), job.get("QualificationSummary")),
                "\n".join(f"- {d}" for d in (details.get("MajorDuties") or []) if d),
                first_text(details.get("Requirements")),
                first_text(details.get("Evaluations")),
            ),
            description_is_html=True,
            salary_min=coerce_float(pay.get("MinimumRange")),
            salary_max=coerce_float(pay.get("MaximumRange")),
            salary_currency="USD",
            salary_period_raw=_PAY_INTERVAL.get(
                str(pay.get("RateIntervalCode", "")).upper(), "year"
            ),
            posted_at=coerce_datetime(
                job.get("PublicationStartDate") or job.get("PositionStartDate")
            ),
            closes_at=coerce_datetime(job.get("ApplicationCloseDate")),
            department=first_text(job.get("DepartmentName")),
            extra={
                "keyword": keyword,
                "all_locations": [loc for loc in locations if loc],
                "job_grade": [
                    g.get("Code") for g in job.get("JobGrade", []) if isinstance(g, dict)
                ],
                "security_clearance": first_text(details.get("SecurityClearance")),
                "low_grade": first_text(details.get("LowGrade")),
                "high_grade": first_text(details.get("HighGrade")),
            },
        )
