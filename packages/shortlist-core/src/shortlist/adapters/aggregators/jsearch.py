"""JSearch on RapidAPI, which aggregates Google Jobs.

    GET https://jsearch.p.rapidapi.com/search

The widest reach of any source here and the noisiest. It surfaces the same
requisition from several boards at once, which is exactly what the dedupe layer
is for, and it frequently attributes a posting to a staffing firm, which is what
the agency detector is for.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from shortlist.adapters.base import MultiTargetAdapter
from shortlist.adapters.http import HttpClient
from shortlist.adapters.parsing import coerce_datetime, coerce_float, first_text, join_sections
from shortlist.adapters.ratelimit import RateLimitPolicy
from shortlist.schema.enums import SourceTier
from shortlist.schema.raw import RawPosting

BASE_URL = "https://jsearch.p.rapidapi.com/search"
RAPIDAPI_HOST = "jsearch.p.rapidapi.com"
MAX_PAGES = 1

DEFAULT_QUERIES: tuple[str, ...] = (
    "machine learning engineer in United States",
    "mlops engineer in United States",
    "ml platform engineer in United States",
)


class JSearchAdapter(MultiTargetAdapter):
    name = "jsearch"
    source_tier = SourceTier.AGGREGATOR
    # The free tier is a few hundred calls a month. Pacing here is about the
    # quota, not the server.
    rate_limit = RateLimitPolicy(min_interval_seconds=2.0, max_concurrency=1)

    def __init__(self, queries: Sequence[str] = DEFAULT_QUERIES, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._queries = list(queries)

    def disabled_reason(self) -> str | None:
        if not self.settings.jsearch_rapidapi_key:
            return "SHORTLIST_JSEARCH_RAPIDAPI_KEY is not set"
        return None

    def targets(self) -> Sequence[str]:
        return self._queries

    def client(self, **kwargs: Any) -> HttpClient:
        assert self.settings.jsearch_rapidapi_key is not None
        kwargs.setdefault(
            "default_headers",
            {
                "X-RapidAPI-Key": self.settings.jsearch_rapidapi_key.get_secret_value(),
                "X-RapidAPI-Host": RAPIDAPI_HOST,
            },
        )
        return super().client(**kwargs)

    async def collect_target(self, client: HttpClient, target: str) -> list[RawPosting]:
        out: list[RawPosting] = []
        for page in range(1, MAX_PAGES + 1):
            payload = await client.get_json(
                BASE_URL,
                params={
                    "query": target,
                    "page": page,
                    "num_pages": 1,
                    "date_posted": "month",
                    "employment_types": "FULLTIME",
                },
            )
            data = payload.get("data") if isinstance(payload, dict) else None
            if not isinstance(data, list):
                if page == 1:
                    self.record_error(
                        "unexpected_payload", "no 'data' list from JSearch", target=target
                    )
                break
            for job in data:
                if isinstance(job, dict) and (posting := self._to_posting(job, target)):
                    out.append(posting)
            if not data:
                break
        return out

    def _to_posting(self, job: dict[str, Any], query: str) -> RawPosting | None:
        title = first_text(job.get("job_title"))
        company = first_text(job.get("employer_name"))
        url = first_text(job.get("job_apply_link"), job.get("job_google_link"))
        if not (title and company and url):
            return None

        raw_highlights = job.get("job_highlights")
        highlights: dict[str, Any] = raw_highlights if isinstance(raw_highlights, dict) else {}
        description = join_sections(
            job.get("job_description"),
            "\n".join(f"- {x}" for x in (highlights.get("Qualifications") or []) if x),
            "\n".join(f"- {x}" for x in (highlights.get("Responsibilities") or []) if x),
        )
        location = ", ".join(
            p
            for p in (
                first_text(job.get("job_city")),
                first_text(job.get("job_state")),
                first_text(job.get("job_country")),
            )
            if p
        )

        return self.safe_build(
            target=query,
            external_id=first_text(job.get("job_id")) or url,
            company=company,
            company_domain=first_text(job.get("employer_website")),
            title=title,
            apply_url=url,
            location_raw=location or None,
            is_remote_hint=(
                job.get("job_is_remote") if isinstance(job.get("job_is_remote"), bool) else None
            ),
            employment_type_raw=first_text(job.get("job_employment_type")),
            description_raw=description,
            description_is_html=False,
            salary_min=coerce_float(job.get("job_min_salary")),
            salary_max=coerce_float(job.get("job_max_salary")),
            salary_currency=first_text(job.get("job_salary_currency")) or "USD",
            salary_period_raw=first_text(job.get("job_salary_period")),
            posted_at=coerce_datetime(
                job.get("job_posted_at_datetime_utc") or job.get("job_posted_at_timestamp")
            ),
            extra={"query": query, "publisher": first_text(job.get("job_publisher"))},
        )
