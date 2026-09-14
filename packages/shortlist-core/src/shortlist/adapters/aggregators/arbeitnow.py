"""Arbeitnow job board API.

    GET https://arbeitnow.com/api/job-board-api

Paginated through a ``links.next`` cursor. Heavily European, which means most
of what it returns fails the location filter, and that is a correct outcome
rather than a reason to skip the source: it also carries US remote roles.
"""

from __future__ import annotations

from typing import Any

from shortlist.adapters.base import Adapter
from shortlist.adapters.http import HttpClient
from shortlist.adapters.parsing import as_list, coerce_datetime, first_text
from shortlist.adapters.ratelimit import RateLimitPolicy
from shortlist.schema.enums import SourceTier
from shortlist.schema.raw import RawPosting

BASE_URL = "https://arbeitnow.com/api/job-board-api"
MAX_PAGES = 5


class ArbeitnowAdapter(Adapter):
    name = "arbeitnow"
    source_tier = SourceTier.AGGREGATOR
    rate_limit = RateLimitPolicy(min_interval_seconds=1.5, max_concurrency=1)

    async def collect(self, client: HttpClient) -> list[RawPosting]:
        out: list[RawPosting] = []
        url: str | None = BASE_URL
        pages = 0

        while url and pages < MAX_PAGES:
            payload = await client.get_json(url)
            pages += 1
            if not isinstance(payload, dict):
                self.record_error("unexpected_payload", "expected an object from Arbeitnow")
                break
            data = payload.get("data")
            if not isinstance(data, list):
                self.record_error("unexpected_payload", "no 'data' list in the Arbeitnow response")
                break
            for job in data:
                if isinstance(job, dict) and (posting := self._to_posting(job)):
                    out.append(posting)
            next_url = (
                payload.get("links", {}).get("next")
                if isinstance(payload.get("links"), dict)
                else None
            )
            url = next_url if isinstance(next_url, str) and next_url else None
        return out

    def _to_posting(self, job: dict[str, Any]) -> RawPosting | None:
        title = first_text(job.get("title"))
        company = first_text(job.get("company_name"))
        url = first_text(job.get("url"))
        if not (title and company and url):
            return None
        job_types = [str(t) for t in as_list(job.get("job_types")) if t]
        return self.safe_build(
            external_id=first_text(job.get("slug")) or url,
            company=company,
            title=title,
            apply_url=url,
            location_raw=first_text(job.get("location")),
            is_remote_hint=job.get("remote") if isinstance(job.get("remote"), bool) else None,
            employment_type_raw=job_types[0] if job_types else None,
            description_raw=job.get("description") or "",
            description_is_html=True,
            posted_at=coerce_datetime(job.get("created_at")),
            extra={"tags": job.get("tags") or [], "job_types": job_types},
        )
