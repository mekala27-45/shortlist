"""Himalayas remote jobs API.

    GET https://himalayas.app/jobs/api?limit=...&offset=...

Salary figures arrive as annual USD integers. Location comes as a list of
restrictions rather than a place, so a role open to the whole US and one open
only to California both read as remote and the restriction list is kept in
``extra`` for the filter to look at.
"""

from __future__ import annotations

from typing import Any

from shortlist.adapters.base import Adapter
from shortlist.adapters.http import HttpClient
from shortlist.adapters.parsing import as_list, coerce_datetime, coerce_float, first_text
from shortlist.adapters.ratelimit import RateLimitPolicy
from shortlist.schema.enums import SourceTier
from shortlist.schema.raw import RawPosting

BASE_URL = "https://himalayas.app/jobs/api"
PAGE_SIZE = 100
MAX_PAGES = 3


class HimalayasAdapter(Adapter):
    name = "himalayas"
    source_tier = SourceTier.AGGREGATOR
    rate_limit = RateLimitPolicy(min_interval_seconds=1.5, max_concurrency=1)

    async def collect(self, client: HttpClient) -> list[RawPosting]:
        out: list[RawPosting] = []
        for page in range(MAX_PAGES):
            payload = await client.get_json(
                BASE_URL, params={"limit": PAGE_SIZE, "offset": page * PAGE_SIZE}
            )
            jobs = payload.get("jobs") if isinstance(payload, dict) else None
            if not isinstance(jobs, list):
                if page == 0:
                    self.record_error(
                        "unexpected_payload", "no 'jobs' list in the Himalayas response"
                    )
                break
            for job in jobs:
                if isinstance(job, dict) and (posting := self._to_posting(job)):
                    out.append(posting)
            if len(jobs) < PAGE_SIZE:
                break
        return out

    def _to_posting(self, job: dict[str, Any]) -> RawPosting | None:
        title = first_text(job.get("title"))
        company = first_text(job.get("companyName"))
        url = first_text(job.get("applicationLink"), job.get("guid"))
        if not (title and company and url):
            return None
        restrictions = [str(r) for r in as_list(job.get("locationRestrictions")) if r]
        return self.safe_build(
            external_id=first_text(job.get("guid")) or url,
            company=company,
            title=title,
            apply_url=url,
            location_raw=", ".join(restrictions) if restrictions else "Remote",
            is_remote_hint=True,
            employment_type_raw=first_text(*as_list(job.get("employmentType")) or [None]),
            description_raw=job.get("description") or job.get("excerpt") or "",
            description_is_html=True,
            salary_min=coerce_float(job.get("minSalary")),
            salary_max=coerce_float(job.get("maxSalary")),
            salary_currency="USD",
            salary_period_raw="year",
            posted_at=coerce_datetime(job.get("pubDate")),
            extra={
                "location_restrictions": restrictions,
                "seniority": [str(s) for s in as_list(job.get("seniority")) if s],
                "categories": [str(c) for c in as_list(job.get("categories")) if c],
            },
        )
