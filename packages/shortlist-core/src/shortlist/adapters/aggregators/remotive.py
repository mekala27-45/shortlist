"""Remotive remote jobs API.

    GET https://remotive.com/api/remote-jobs?category=software-dev

Free, no key, full descriptions. Remote only, which is fine: remote is one of
the target arrangements and the location filter handles the rest.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from shortlist.adapters.base import MultiTargetAdapter
from shortlist.adapters.http import HttpClient
from shortlist.adapters.parsing import coerce_datetime, first_text
from shortlist.adapters.ratelimit import RateLimitPolicy
from shortlist.schema.enums import SourceTier
from shortlist.schema.raw import RawPosting

BASE_URL = "https://remotive.com/api/remote-jobs"
CATEGORIES: tuple[str, ...] = ("software-dev", "data")


class RemotiveAdapter(MultiTargetAdapter):
    name = "remotive"
    source_tier = SourceTier.AGGREGATOR
    rate_limit = RateLimitPolicy(min_interval_seconds=2.0, max_concurrency=1)

    def targets(self) -> Sequence[str]:
        return CATEGORIES

    async def collect_target(self, client: HttpClient, target: str) -> list[RawPosting]:
        payload = await client.get_json(BASE_URL, params={"category": target})
        jobs = payload.get("jobs") if isinstance(payload, dict) else None
        if not isinstance(jobs, list):
            self.record_error(
                "unexpected_payload", "no 'jobs' list in the Remotive response", target=target
            )
            return []

        out: list[RawPosting] = []
        for job in jobs:
            if isinstance(job, dict) and (posting := self._to_posting(job, target)):
                out.append(posting)
        return out

    def _to_posting(self, job: dict[str, Any], category: str) -> RawPosting | None:
        title = first_text(job.get("title"))
        company = first_text(job.get("company_name"))
        url = first_text(job.get("url"))
        if not (title and company and url):
            return None
        return self.safe_build(
            target=category,
            external_id=first_text(job.get("id")) or url,
            company=company,
            title=title,
            apply_url=url,
            location_raw=first_text(job.get("candidate_required_location")) or "Remote",
            is_remote_hint=True,
            employment_type_raw=first_text(job.get("job_type")),
            description_raw=job.get("description") or "",
            description_is_html=True,
            posted_at=coerce_datetime(job.get("publication_date")),
            extra={
                "category": category,
                "tags": job.get("tags") or [],
                "salary_text": first_text(job.get("salary")),
            },
        )
