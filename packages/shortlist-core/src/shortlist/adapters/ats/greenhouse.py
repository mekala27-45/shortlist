"""Greenhouse job boards API.

    GET https://boards-api.greenhouse.io/v1/boards/{token}/jobs?content=true

Public, unauthenticated, one request per board. ``content=true`` returns the
full description, HTML escaped inside a JSON string, which is why every
description goes through ``to_plain_text`` rather than being stored raw.

Greenhouse does not return a company name on the job object, so the employer
comes from the target. That is correct: the board token belongs to the employer.
"""

from __future__ import annotations

from typing import Any

from shortlist.adapters.ats.base import AtsAdapter
from shortlist.adapters.http import HttpClient
from shortlist.adapters.parsing import coerce_datetime, dig, first_text
from shortlist.schema.enums import AtsVendor
from shortlist.schema.raw import RawPosting

BASE_URL = "https://boards-api.greenhouse.io/v1/boards/{token}/jobs"


class GreenhouseAdapter(AtsAdapter):
    name = "greenhouse"
    vendor = AtsVendor.GREENHOUSE

    async def collect_target(self, client: HttpClient, target: str) -> list[RawPosting]:
        board = self.target_for(target)
        payload = await client.get_json(BASE_URL.format(token=target), params={"content": "true"})
        jobs = payload.get("jobs") if isinstance(payload, dict) else None
        if not isinstance(jobs, list):
            self.record_error(
                "unexpected_payload",
                f"expected a 'jobs' list, got keys {sorted(payload)[:8] if isinstance(payload, dict) else type(payload).__name__}",
                target=target,
            )
            return []

        out: list[RawPosting] = []
        for job in jobs:
            if not isinstance(job, dict):
                continue
            posting = self._to_posting(
                job, board_company=board.company, domain=board.domain, token=target
            )
            if posting is not None:
                out.append(posting)
        return out

    def _to_posting(
        self, job: dict[str, Any], *, board_company: str, domain: str | None, token: str
    ) -> RawPosting | None:
        title = first_text(job.get("title"))
        url = first_text(job.get("absolute_url"))
        if not title or not url:
            self.record_error(
                "incomplete_posting",
                f"job {job.get('id')} has no title or no absolute_url",
                target=token,
            )
            return None

        location = dig(job, "location", "name")
        offices = [
            o.get("name")
            for o in job.get("offices", [])
            if isinstance(o, dict) and o.get("name") and o.get("name") != "No Office"
        ]
        departments = [
            d.get("name")
            for d in job.get("departments", [])
            if isinstance(d, dict) and d.get("name")
        ]

        # Greenhouse puts pay ranges, remote flags and employment type in a
        # free-form metadata array whose keys the employer chooses.
        metadata = {
            str(m.get("name", "")).strip().casefold(): m.get("value")
            for m in job.get("metadata", [])
            if isinstance(m, dict)
        }
        remote_hint = _metadata_remote_flag(metadata, location, offices)

        return self.safe_build(
            target=token,
            external_id=str(job.get("id") or job.get("internal_job_id") or url),
            company=board_company,
            company_domain=domain,
            title=title,
            apply_url=url,
            listing_url=url,
            location_raw=location or (offices[0] if offices else None),
            is_remote_hint=remote_hint,
            employment_type_raw=_metadata_text(metadata, ("employment type", "job type", "type")),
            description_raw=job.get("content") or "",
            description_is_html=True,
            posted_at=coerce_datetime(job.get("first_published") or job.get("updated_at")),
            department=departments[0] if departments else None,
            extra={
                "requisition_id": job.get("requisition_id"),
                "offices": offices,
                "departments": departments,
                "board_token": token,
            },
        )


def _metadata_text(metadata: dict[str, Any], keys: tuple[str, ...]) -> str | None:
    for key in keys:
        value = metadata.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
        if isinstance(value, list) and value and isinstance(value[0], str):
            return value[0].strip()
    return None


def _metadata_remote_flag(
    metadata: dict[str, Any], location: str | None, offices: list[Any]
) -> bool | None:
    for key in ("remote", "is remote", "remote eligible", "workplace type", "work location"):
        value = metadata.get(key)
        if isinstance(value, bool):
            return value
        if isinstance(value, str):
            lowered = value.strip().casefold()
            if lowered in {"yes", "true", "remote", "fully remote"}:
                return True
            if lowered in {"no", "false", "onsite", "on-site", "in office"}:
                return False
    blob = " ".join(str(x) for x in [location, *offices] if x).casefold()
    if "remote" in blob:
        return True
    return None
