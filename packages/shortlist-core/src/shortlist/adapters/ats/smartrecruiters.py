"""SmartRecruiters posting API.

    GET https://api.smartrecruiters.com/v1/companies/{company}/postings
    GET https://api.smartrecruiters.com/v1/companies/{company}/postings/{id}

The list endpoint does not carry the description. The detail endpoint does, in
four named sections. So this adapter makes one request per posting after the
list, which is why its rate limit is the most conservative of the six and why it
caps how many detail fetches one board can trigger. A company with eight hundred
open roles should not consume the entire run.
"""

from __future__ import annotations

from typing import Any

from shortlist.adapters.ats.base import AtsAdapter
from shortlist.adapters.http import HttpClient, HttpError
from shortlist.adapters.parsing import coerce_datetime, dig, first_text, join_sections
from shortlist.adapters.ratelimit import RateLimitPolicy
from shortlist.schema.enums import AtsVendor
from shortlist.schema.raw import RawPosting

LIST_URL = "https://api.smartrecruiters.com/v1/companies/{company}/postings"
DETAIL_URL = "https://api.smartrecruiters.com/v1/companies/{company}/postings/{posting_id}"

PAGE_LIMIT = 100
MAX_DETAIL_FETCHES_PER_BOARD = 120


class SmartRecruitersAdapter(AtsAdapter):
    name = "smartrecruiters"
    vendor = AtsVendor.SMARTRECRUITERS
    rate_limit = RateLimitPolicy(min_interval_seconds=0.35, max_concurrency=2)

    async def collect_target(self, client: HttpClient, target: str) -> list[RawPosting]:
        board = self.target_for(target)
        summaries = await self._list_postings(client, target)

        out: list[RawPosting] = []
        detail_budget = MAX_DETAIL_FETCHES_PER_BOARD
        for summary in summaries:
            detail: dict[str, Any] | None = None
            posting_id = first_text(summary.get("id"), summary.get("uuid"))
            if posting_id and detail_budget > 0:
                detail_budget -= 1
                detail = await self._fetch_detail(client, target, posting_id)
            posting = self._to_posting(
                summary, detail, company=board.company, domain=board.domain, token=target
            )
            if posting is not None:
                out.append(posting)
        if summaries and detail_budget == 0:
            self.record_error(
                "detail_budget_exhausted",
                f"stopped fetching descriptions after {MAX_DETAIL_FETCHES_PER_BOARD} postings "
                "on this board; remaining postings were kept with title only",
                target=target,
            )
        return out

    async def _list_postings(self, client: HttpClient, company: str) -> list[dict[str, Any]]:
        summaries: list[dict[str, Any]] = []
        offset = 0
        while True:
            payload = await client.get_json(
                LIST_URL.format(company=company), params={"limit": PAGE_LIMIT, "offset": offset}
            )
            if not isinstance(payload, dict):
                self.record_error(
                    "unexpected_payload",
                    "expected an object from the postings list",
                    target=company,
                )
                return summaries
            content = payload.get("content")
            if not isinstance(content, list):
                return summaries
            summaries.extend(item for item in content if isinstance(item, dict))
            total = payload.get("totalFound")
            offset += PAGE_LIMIT
            if not isinstance(total, int) or offset >= total or not content:
                return summaries

    async def _fetch_detail(
        self, client: HttpClient, company: str, posting_id: str
    ) -> dict[str, Any] | None:
        try:
            detail = await client.get_json(
                DETAIL_URL.format(company=company, posting_id=posting_id)
            )
        except HttpError as exc:
            # A posting that vanished between the list and the detail call is
            # normal on a busy board. Keep the summary rather than losing the row.
            self.record_http_error(exc, f"{company}:{posting_id}")
            return None
        return detail if isinstance(detail, dict) else None

    def _to_posting(
        self,
        summary: dict[str, Any],
        detail: dict[str, Any] | None,
        *,
        company: str,
        domain: str | None,
        token: str,
    ) -> RawPosting | None:
        merged: dict[str, Any] = {**summary, **(detail or {})}
        title = first_text(merged.get("name"))
        posting_id = first_text(merged.get("id"), merged.get("uuid"))
        if not title or not posting_id:
            self.record_error("incomplete_posting", "posting has no name or no id", target=token)
            return None

        sections: dict[str, Any] = dig(merged, "jobAd", "sections", default={}) or {}
        description = join_sections(
            dig(sections, "companyDescription", "text"),
            dig(sections, "jobDescription", "text"),
            dig(sections, "qualifications", "text"),
            dig(sections, "additionalInformation", "text"),
        )

        raw_location = merged.get("location")
        location: dict[str, Any] = raw_location if isinstance(raw_location, dict) else {}
        location_raw = (
            ", ".join(
                p
                for p in (
                    first_text(location.get("city")),
                    first_text(location.get("region")),
                    first_text(location.get("country")),
                )
                if p
            )
            or None
        )

        return self.safe_build(
            target=token,
            external_id=posting_id,
            company=first_text(dig(merged, "company", "name")) or company,
            company_domain=domain,
            title=title,
            apply_url=f"https://jobs.smartrecruiters.com/{token}/{posting_id}",
            listing_url=first_text(merged.get("ref")),
            location_raw=location_raw,
            is_remote_hint=(
                location.get("remote") if isinstance(location.get("remote"), bool) else None
            ),
            employment_type_raw=first_text(dig(merged, "typeOfEmployment", "label")),
            description_raw=description,
            description_is_html=True,
            posted_at=coerce_datetime(merged.get("releasedDate") or merged.get("createdOn")),
            department=first_text(dig(merged, "department", "label")),
            extra={
                "experience_level": first_text(dig(merged, "experienceLevel", "label")),
                "function": first_text(dig(merged, "function", "label")),
                "industry": first_text(dig(merged, "industry", "label")),
                "ref_number": first_text(merged.get("refNumber")),
                "board_token": token,
                "detail_fetched": detail is not None,
            },
        )
