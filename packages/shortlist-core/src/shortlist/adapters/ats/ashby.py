"""Ashby job board posting API.

    GET https://api.ashbyhq.com/posting-api/job-board/{company}?includeCompensation=true

The compensation flag is worth passing: Ashby boards post salary more often than
most, and response rate by whether salary was posted is one of the numbers this
system exists to measure.
"""

from __future__ import annotations

from typing import Any

from shortlist.adapters.ats.base import AtsAdapter
from shortlist.adapters.http import HttpClient
from shortlist.adapters.parsing import coerce_datetime, coerce_float, first_text
from shortlist.schema.enums import AtsVendor
from shortlist.schema.raw import RawPosting

BASE_URL = "https://api.ashbyhq.com/posting-api/job-board/{company}"


class AshbyAdapter(AtsAdapter):
    name = "ashby"
    vendor = AtsVendor.ASHBY

    async def collect_target(self, client: HttpClient, target: str) -> list[RawPosting]:
        board = self.target_for(target)
        payload = await client.get_json(
            BASE_URL.format(company=target), params={"includeCompensation": "true"}
        )
        jobs = payload.get("jobs") if isinstance(payload, dict) else None
        if not isinstance(jobs, list):
            self.record_error(
                "unexpected_payload",
                "expected a 'jobs' list in the Ashby response",
                target=target,
            )
            return []

        out: list[RawPosting] = []
        for job in jobs:
            if not isinstance(job, dict):
                continue
            # Ashby returns unlisted drafts on some boards. They are not
            # applyable and including them would inflate every count.
            if job.get("isListed") is False:
                continue
            posting = self._to_posting(
                job, company=board.company, domain=board.domain, token=target
            )
            if posting is not None:
                out.append(posting)
        return out

    def _to_posting(
        self, job: dict[str, Any], *, company: str, domain: str | None, token: str
    ) -> RawPosting | None:
        title = first_text(job.get("title"))
        url = first_text(job.get("applyUrl"), job.get("jobUrl"))
        if not title or not url:
            self.record_error(
                "incomplete_posting", f"job {job.get('id')} has no title or no URL", target=token
            )
            return None

        low, high, currency, interval = _compensation(job.get("compensation"))
        secondary = [
            loc.get("location")
            for loc in job.get("secondaryLocations", [])
            if isinstance(loc, dict) and loc.get("location")
        ]

        return self.safe_build(
            target=token,
            external_id=first_text(job.get("id"), job.get("jobId")) or url,
            company=first_text(job.get("organizationName")) or company,
            company_domain=domain,
            title=title,
            apply_url=url,
            listing_url=first_text(job.get("jobUrl")),
            location_raw=first_text(job.get("location")),
            is_remote_hint=job.get("isRemote") if isinstance(job.get("isRemote"), bool) else None,
            employment_type_raw=first_text(job.get("employmentType")),
            description_raw=first_text(job.get("descriptionHtml"))
            or job.get("descriptionPlain")
            or "",
            description_is_html=bool(job.get("descriptionHtml")),
            salary_min=low,
            salary_max=high,
            salary_currency=currency,
            salary_period_raw=interval,
            posted_at=coerce_datetime(job.get("publishedAt") or job.get("updatedAt")),
            department=first_text(job.get("department")),
            team=first_text(job.get("team")),
            extra={"secondary_locations": secondary, "board_token": token},
        )


def _compensation(block: Any) -> tuple[float | None, float | None, str | None, str | None]:
    """Pull a salary band out of Ashby's compensation structure.

    Ashby nests bands under compensationTiers, each with components that may be
    salary, equity or bonus. Only the salary component is compensation for the
    purpose of a salary filter; treating an equity range as pay would produce
    nonsense numbers on the dashboard.
    """
    if not isinstance(block, dict):
        return None, None, None, None

    summaries = block.get("compensationTiers") or block.get("compensationTierSummary") or []
    if isinstance(summaries, dict):
        summaries = [summaries]

    for tier in summaries if isinstance(summaries, list) else []:
        if not isinstance(tier, dict):
            continue
        for component in tier.get("components", []) or []:
            if not isinstance(component, dict):
                continue
            if str(component.get("compensationType", "")).strip().casefold() != "salary":
                continue
            low = coerce_float(component.get("minValue"))
            high = coerce_float(component.get("maxValue"))
            if low is None and high is None:
                continue
            return (
                low,
                high,
                first_text(component.get("currencyCode")),
                first_text(component.get("interval")),
            )
    return None, None, None, None
