"""Recruitee offers API.

    GET https://{company}.recruitee.com/api/offers/

Per company subdomain rather than a shared host, so pacing is per host and the
concurrency is low. Recruitee boards belong to smaller companies and hammering
one is both rude and pointless.
"""

from __future__ import annotations

from typing import Any

from shortlist.adapters.ats.base import AtsAdapter
from shortlist.adapters.http import HttpClient
from shortlist.adapters.parsing import coerce_datetime, first_text, join_sections
from shortlist.adapters.ratelimit import RateLimitPolicy
from shortlist.schema.enums import AtsVendor
from shortlist.schema.raw import RawPosting

BASE_URL = "https://{company}.recruitee.com/api/offers/"


class RecruiteeAdapter(AtsAdapter):
    name = "recruitee"
    vendor = AtsVendor.RECRUITEE
    rate_limit = RateLimitPolicy(min_interval_seconds=1.0, max_concurrency=2)

    def client(self, **kwargs: Any) -> HttpClient:
        kwargs.setdefault("pace_by_host", True)
        return super().client(**kwargs)

    async def collect_target(self, client: HttpClient, target: str) -> list[RawPosting]:
        board = self.target_for(target)
        payload = await client.get_json(BASE_URL.format(company=target))
        offers = payload.get("offers") if isinstance(payload, dict) else None
        if not isinstance(offers, list):
            self.record_error(
                "unexpected_payload",
                "expected an 'offers' list in the Recruitee response",
                target=target,
            )
            return []

        out: list[RawPosting] = []
        for offer in offers:
            if not isinstance(offer, dict):
                continue
            if str(offer.get("status", "published")).casefold() not in {
                "published",
                "internal",
                "",
            }:
                continue
            posting = self._to_posting(
                offer, company=board.company, domain=board.domain, token=target
            )
            if posting is not None:
                out.append(posting)
        return out

    def _to_posting(
        self, offer: dict[str, Any], *, company: str, domain: str | None, token: str
    ) -> RawPosting | None:
        title = first_text(offer.get("title"))
        url = first_text(offer.get("careers_apply_url"), offer.get("careers_url"))
        if not title or not url:
            self.record_error(
                "incomplete_posting",
                f"offer {offer.get('id')} has no title or no URL",
                target=token,
            )
            return None

        location = ", ".join(
            p
            for p in (
                first_text(offer.get("city")),
                first_text(offer.get("state_code"), offer.get("state_name")),
                first_text(offer.get("country_code")),
            )
            if p
        ) or first_text(offer.get("location"))

        return self.safe_build(
            target=token,
            external_id=first_text(offer.get("id"), offer.get("slug")) or url,
            company=first_text(offer.get("company_name")) or company,
            company_domain=domain,
            title=title,
            apply_url=url,
            listing_url=first_text(offer.get("careers_url")),
            location_raw=location,
            is_remote_hint=_remote_flag(offer),
            employment_type_raw=first_text(
                offer.get("employment_type_code"), offer.get("employment_type")
            ),
            description_raw=join_sections(offer.get("description"), offer.get("requirements")),
            description_is_html=True,
            posted_at=coerce_datetime(offer.get("published_at") or offer.get("created_at")),
            department=first_text(offer.get("department")),
            extra={
                "experience_code": first_text(offer.get("experience_code")),
                "education_code": first_text(offer.get("education_code")),
                "board_token": token,
            },
        )


def _remote_flag(offer: dict[str, Any]) -> bool | None:
    if isinstance(offer.get("remote"), bool):
        remote: bool = offer["remote"]
        return remote
    option = first_text(offer.get("remote_option"))
    if option:
        lowered = option.casefold()
        if "remote" in lowered and "hybrid" not in lowered:
            return True
        if "hybrid" in lowered or "office" in lowered:
            return False
    return None
