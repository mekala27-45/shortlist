"""Lever postings API.

    GET https://api.lever.co/v0/postings/{company}?mode=json

Returns a bare list, not an object. Descriptions arrive split across
``description``, ``lists`` (named sections rendered as HTML) and
``additional``; all three have to be joined or the requirements section, which
is usually inside ``lists``, is lost.
"""

from __future__ import annotations

from typing import Any

from shortlist.adapters.ats.base import AtsAdapter
from shortlist.adapters.http import HttpClient
from shortlist.adapters.parsing import coerce_datetime, dig, first_text, join_sections
from shortlist.schema.enums import AtsVendor
from shortlist.schema.raw import RawPosting

BASE_URL = "https://api.lever.co/v0/postings/{company}"


class LeverAdapter(AtsAdapter):
    name = "lever"
    vendor = AtsVendor.LEVER

    async def collect_target(self, client: HttpClient, target: str) -> list[RawPosting]:
        board = self.target_for(target)
        payload = await client.get_json(BASE_URL.format(company=target), params={"mode": "json"})
        if not isinstance(payload, list):
            self.record_error(
                "unexpected_payload",
                f"expected a list of postings, got {type(payload).__name__}",
                target=target,
            )
            return []

        out: list[RawPosting] = []
        for job in payload:
            if not isinstance(job, dict):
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
        title = first_text(job.get("text"))
        url = first_text(job.get("applyUrl"), job.get("hostedUrl"))
        if not title or not url:
            self.record_error(
                "incomplete_posting", f"posting {job.get('id')} has no text or no URL", target=token
            )
            return None

        categories = job.get("categories") if isinstance(job.get("categories"), dict) else {}
        sections = [
            job.get("descriptionBody") or job.get("description") or "",
            *[
                f"<h3>{s.get('text', '')}</h3>{s.get('content', '')}"
                for s in job.get("lists", [])
                if isinstance(s, dict)
            ],
            job.get("additional") or "",
        ]

        workplace = first_text(job.get("workplaceType"))
        all_locations = (
            [x for x in job.get("categories", {}).get("allLocations", []) if x]
            if categories
            else []
        )

        return self.safe_build(
            target=token,
            external_id=first_text(job.get("id")) or url,
            company=company,
            company_domain=domain,
            title=title,
            apply_url=url,
            listing_url=first_text(job.get("hostedUrl")),
            location_raw=first_text(
                dig(categories, "location"),
                all_locations[0] if all_locations else None,
                job.get("country"),
            ),
            is_remote_hint=_remote_flag(workplace),
            employment_type_raw=first_text(dig(categories, "commitment")),
            description_raw=join_sections(*sections),
            description_is_html=True,
            posted_at=coerce_datetime(job.get("createdAt")),
            department=first_text(dig(categories, "department")),
            team=first_text(dig(categories, "team")),
            extra={
                "workplace_type": workplace,
                "all_locations": all_locations,
                "opening": first_text(job.get("openingPlain")),
                "board_token": token,
            },
        )


def _remote_flag(workplace_type: str | None) -> bool | None:
    if not workplace_type:
        return None
    lowered = workplace_type.strip().casefold()
    if lowered == "remote":
        return True
    if lowered in {"on-site", "onsite", "hybrid"}:
        return False
    return None
