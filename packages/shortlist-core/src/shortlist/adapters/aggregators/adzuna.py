"""Adzuna search API.

    GET https://api.adzuna.com/v1/api/jobs/us/search/{page}

Free tier, needs an app id and key. Good US coverage and it carries salary more
often than most aggregators, including predicted salaries. Predicted values are
recorded in ``extra`` and deliberately not stored as posted compensation: a
model's guess about pay is not the employer posting pay, and conflating the two
would corrupt the "did they post salary" analytics permanently.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from shortlist.adapters.base import MultiTargetAdapter
from shortlist.adapters.http import HttpClient
from shortlist.adapters.parsing import coerce_datetime, coerce_float, dig, first_text
from shortlist.adapters.ratelimit import RateLimitPolicy
from shortlist.schema.enums import SourceTier
from shortlist.schema.raw import RawPosting

BASE_URL = "https://api.adzuna.com/v1/api/jobs/us/search/{page}"
RESULTS_PER_PAGE = 50
MAX_PAGES = 2

DEFAULT_QUERIES: tuple[str, ...] = (
    "machine learning engineer",
    "mlops engineer",
    "ml platform engineer",
    "applied machine learning",
)


class AdzunaAdapter(MultiTargetAdapter):
    name = "adzuna"
    source_tier = SourceTier.AGGREGATOR
    rate_limit = RateLimitPolicy(min_interval_seconds=1.2, max_concurrency=1)

    def __init__(self, queries: Sequence[str] = DEFAULT_QUERIES, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._queries = list(queries)

    def disabled_reason(self) -> str | None:
        if not (self.settings.adzuna_app_id and self.settings.adzuna_app_key):
            return "SHORTLIST_ADZUNA_APP_ID and SHORTLIST_ADZUNA_APP_KEY are not set"
        return None

    def targets(self) -> Sequence[str]:
        return self._queries

    async def collect_target(self, client: HttpClient, target: str) -> list[RawPosting]:
        assert self.settings.adzuna_app_id is not None
        assert self.settings.adzuna_app_key is not None
        out: list[RawPosting] = []
        for page in range(1, MAX_PAGES + 1):
            payload = await client.get_json(
                BASE_URL.format(page=page),
                params={
                    "app_id": self.settings.adzuna_app_id.get_secret_value(),
                    "app_key": self.settings.adzuna_app_key.get_secret_value(),
                    "what": target,
                    "results_per_page": RESULTS_PER_PAGE,
                    "max_days_old": 30,
                    "content-type": "application/json",
                },
            )
            results = payload.get("results") if isinstance(payload, dict) else None
            if not isinstance(results, list):
                if page == 1:
                    self.record_error("unexpected_payload", "no 'results' list", target=target)
                break
            for job in results:
                if isinstance(job, dict) and (posting := self._to_posting(job, target)):
                    out.append(posting)
            if len(results) < RESULTS_PER_PAGE:
                break
        return out

    def _to_posting(self, job: dict[str, Any], query: str) -> RawPosting | None:
        title = first_text(job.get("title"))
        company = first_text(dig(job, "company", "display_name"))
        url = first_text(job.get("redirect_url"))
        if not (title and company and url):
            return None

        predicted = str(job.get("salary_is_predicted", "0")) in {"1", "true", "True"}
        return self.safe_build(
            target=query,
            external_id=first_text(job.get("id")) or url,
            company=company,
            title=title,
            apply_url=url,
            location_raw=first_text(dig(job, "location", "display_name")),
            employment_type_raw=first_text(job.get("contract_time"), job.get("contract_type")),
            description_raw=job.get("description") or "",
            description_is_html=False,
            salary_min=None if predicted else coerce_float(job.get("salary_min")),
            salary_max=None if predicted else coerce_float(job.get("salary_max")),
            salary_currency=None if predicted else "USD",
            salary_period_raw=None if predicted else "year",
            posted_at=coerce_datetime(job.get("created")),
            extra={
                "query": query,
                "category": first_text(dig(job, "category", "label")),
                "salary_is_predicted": predicted,
                "predicted_salary_min": coerce_float(job.get("salary_min")) if predicted else None,
                "predicted_salary_max": coerce_float(job.get("salary_max")) if predicted else None,
            },
        )
