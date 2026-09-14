"""Workable account widget API.

    GET https://apply.workable.com/api/v1/widget/accounts/{subdomain}?details=true

``details=true`` splits the posting across description, requirements and
benefits. All three are joined; the requirements block is where every required
skill lives and dropping it would make the skill coverage component meaningless.
"""

from __future__ import annotations

from typing import Any

from shortlist.adapters.ats.base import AtsAdapter
from shortlist.adapters.http import HttpClient
from shortlist.adapters.parsing import coerce_datetime, first_text, join_sections
from shortlist.schema.enums import AtsVendor
from shortlist.schema.raw import RawPosting

BASE_URL = "https://apply.workable.com/api/v1/widget/accounts/{subdomain}"


class WorkableAdapter(AtsAdapter):
    name = "workable"
    vendor = AtsVendor.WORKABLE

    async def collect_target(self, client: HttpClient, target: str) -> list[RawPosting]:
        board = self.target_for(target)
        payload = await client.get_json(
            BASE_URL.format(subdomain=target), params={"details": "true"}
        )
        if not isinstance(payload, dict):
            self.record_error(
                "unexpected_payload",
                f"expected an object, got {type(payload).__name__}",
                target=target,
            )
            return []
        jobs = payload.get("jobs")
        if not isinstance(jobs, list):
            self.record_error(
                "unexpected_payload", "no 'jobs' list in the Workable response", target=target
            )
            return []

        account_name = first_text(payload.get("name")) or board.company
        out: list[RawPosting] = []
        for job in jobs:
            if not isinstance(job, dict):
                continue
            posting = self._to_posting(job, company=account_name, domain=board.domain, token=target)
            if posting is not None:
                out.append(posting)
        return out

    def _to_posting(
        self, job: dict[str, Any], *, company: str, domain: str | None, token: str
    ) -> RawPosting | None:
        title = first_text(job.get("title"))
        url = first_text(job.get("application_url"), job.get("url"), job.get("shortlink"))
        if not title or not url:
            self.record_error(
                "incomplete_posting",
                f"job {job.get('shortcode')} has no title or no URL",
                target=token,
            )
            return None

        location_parts = [
            first_text(job.get("city")),
            first_text(job.get("state")),
            first_text(job.get("country")),
        ]
        location = ", ".join(p for p in location_parts if p) or first_text(job.get("location"))

        return self.safe_build(
            target=token,
            external_id=first_text(job.get("shortcode"), job.get("id")) or url,
            company=company,
            company_domain=domain,
            title=title,
            apply_url=url,
            listing_url=first_text(job.get("url")),
            location_raw=location,
            is_remote_hint=(
                job.get("telecommuting") if isinstance(job.get("telecommuting"), bool) else None
            ),
            employment_type_raw=first_text(job.get("employment_type")),
            description_raw=join_sections(
                job.get("description"), job.get("requirements"), job.get("benefits")
            ),
            description_is_html=True,
            posted_at=coerce_datetime(job.get("published_on") or job.get("created_at")),
            department=_first_department(job.get("department")),
            extra={
                "function": first_text(job.get("function")),
                "experience": first_text(job.get("experience")),
                "education": first_text(job.get("education")),
                "board_token": token,
            },
        )


def _first_department(value: Any) -> str | None:
    if isinstance(value, list) and value:
        return first_text(value[0])
    return first_text(value)
