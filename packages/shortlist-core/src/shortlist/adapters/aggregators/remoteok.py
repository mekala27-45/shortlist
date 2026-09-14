"""RemoteOK API.

    GET https://remoteok.com/api

Returns a bare list whose first element is a legal notice rather than a job.
Dropping element zero by index would break the day they reorder it, so the
notice is identified by its shape instead.
"""

from __future__ import annotations

from typing import Any

from shortlist.adapters.base import Adapter
from shortlist.adapters.http import HttpClient
from shortlist.adapters.parsing import coerce_datetime, coerce_float, first_text
from shortlist.adapters.ratelimit import RateLimitPolicy
from shortlist.schema.enums import SourceTier
from shortlist.schema.raw import RawPosting

BASE_URL = "https://remoteok.com/api"


class RemoteOkAdapter(Adapter):
    name = "remoteok"
    source_tier = SourceTier.AGGREGATOR
    rate_limit = RateLimitPolicy(min_interval_seconds=2.0, max_concurrency=1)

    async def collect(self, client: HttpClient) -> list[RawPosting]:
        payload = await client.get_json(BASE_URL)
        if not isinstance(payload, list):
            self.record_error(
                "unexpected_payload", f"expected a list, got {type(payload).__name__}"
            )
            return []

        out: list[RawPosting] = []
        for entry in payload:
            if not isinstance(entry, dict):
                continue
            # The legal notice carries a 'legal' key and no position.
            if "legal" in entry and not entry.get("position"):
                continue
            posting = self._to_posting(entry)
            if posting is not None:
                out.append(posting)
        return out

    def _to_posting(self, job: dict[str, Any]) -> RawPosting | None:
        title = first_text(job.get("position"), job.get("title"))
        company = first_text(job.get("company"))
        url = first_text(job.get("apply_url"), job.get("url"))
        if not (title and company and url):
            return None
        return self.safe_build(
            external_id=first_text(job.get("id"), job.get("slug")) or url,
            company=company,
            title=title,
            apply_url=url,
            listing_url=first_text(job.get("url")),
            location_raw=first_text(job.get("location")) or "Remote",
            is_remote_hint=True,
            description_raw=job.get("description") or "",
            description_is_html=True,
            salary_min=coerce_float(job.get("salary_min")),
            salary_max=coerce_float(job.get("salary_max")),
            salary_currency="USD",
            salary_period_raw="year",
            posted_at=coerce_datetime(job.get("date") or job.get("epoch")),
            extra={"tags": job.get("tags") or []},
        )
