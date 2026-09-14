"""Merging two sightings of one requisition.

The rules, in priority order, and why each one is what it is.

Description: keep the highest confidence source's text. A full description from
Greenhouse beats a truncated snippet from a LinkedIn alert email, always, even
when the email arrived first.

Apply URL: prefer the direct ATS link over an aggregator redirect, always.
Redirects expire and sometimes drop you on a signup wall.

Dates: earliest ``posted_at`` wins, because an aggregator's "posted" date is
usually the date it indexed the posting rather than the date it went live, and
the earliest observation is the closest to the truth. Latest ``last_seen_at``
wins for the opposite reason.

Salary: keep any posted figure over none. Two posted figures that disagree keep
the one from the higher confidence source, because aggregators guess.
"""

from __future__ import annotations

from datetime import datetime

from shortlist.normalize.url import apply_url_rank
from shortlist.schema.canonical import JobPosting, Sighting, content_hash
from shortlist.schema.enums import EmploymentType, RemoteType, SourceConfidence

_CONFIDENCE_RANK: dict[SourceConfidence, int] = {
    SourceConfidence.FULL: 0,
    SourceConfidence.PARTIAL: 1,
}


def _description_rank(posting: JobPosting) -> tuple[int, int]:
    """Sort key for choosing a description. Lower is better."""
    return (
        _CONFIDENCE_RANK[posting.source_confidence],
        -len(posting.description_raw),
    )


def merge_sightings(existing: list[Sighting], incoming: list[Sighting]) -> list[Sighting]:
    """Union by (adapter, external_id or url), widening the seen window."""
    by_key: dict[tuple[str, str], Sighting] = {}
    for sighting in [*existing, *incoming]:
        key = (sighting.adapter, sighting.external_id or sighting.url)
        current = by_key.get(key)
        if current is None:
            by_key[key] = sighting.model_copy()
            continue
        current.first_seen_at = min(current.first_seen_at, sighting.first_seen_at)
        if sighting.last_seen_at >= current.last_seen_at:
            current.last_seen_at = sighting.last_seen_at
            current.url = sighting.url
            current.source_confidence = sighting.source_confidence
            # A fresh sighting clears the miss counter. A posting that came back
            # was never closed.
            current.missed_runs = 0
    return sorted(by_key.values(), key=lambda s: (s.adapter, s.url))


def merge_postings(existing: JobPosting, incoming: JobPosting) -> JobPosting:
    """Fold a new sighting into the stored posting. Returns a new object."""
    merged = existing.model_copy(deep=True)

    best = min((existing, incoming), key=_description_rank)
    if best.description_raw and best.description_raw != merged.description_raw:
        merged.description_raw = best.description_raw
        merged.description_hash = content_hash(best.description_raw)
        merged.source = best.source
        merged.source_confidence = best.source_confidence
        # The stored requirements were extracted from the old description. Drop
        # them so the pipeline re-extracts against the text we actually kept.
        merged.requirements = None
        merged.score = None
    elif _CONFIDENCE_RANK[incoming.source_confidence] < _CONFIDENCE_RANK[merged.source_confidence]:
        merged.source_confidence = incoming.source_confidence
        merged.source = incoming.source

    merged.sightings = merge_sightings(merged.sightings, incoming.sightings)
    merged.source_url = _best_apply_url(merged)

    merged.first_seen_at = min(existing.first_seen_at, incoming.first_seen_at)
    merged.last_seen_at = max(existing.last_seen_at, incoming.last_seen_at)
    merged.posted_at = _earliest(existing.posted_at, incoming.posted_at)

    if not merged.company_domain and incoming.company_domain:
        merged.company_domain = incoming.company_domain

    if (not merged.salary.is_posted and incoming.salary.is_posted) or (
        merged.salary.is_posted
        and incoming.salary.is_posted
        and _CONFIDENCE_RANK[incoming.source_confidence]
        < _CONFIDENCE_RANK[existing.source_confidence]
    ):
        merged.salary = incoming.salary

    if merged.employment_type is EmploymentType.UNSPECIFIED:
        merged.employment_type = incoming.employment_type

    # A source that positively identified the arrangement beats one that did not.
    if merged.location.remote_type is RemoteType.UNSPECIFIED and (
        incoming.location.remote_type is not RemoteType.UNSPECIFIED
    ):
        merged.location = merged.location.model_copy(
            update={"remote_type": incoming.location.remote_type}
        )

    # A posting seen again is open again, whatever a previous run concluded.
    merged.closed_at = None
    return merged


def _best_apply_url(posting: JobPosting) -> str:
    """The apply URL a human should be sent to."""
    candidates = [(apply_url_rank(s.url, s.source_tier), s.url) for s in posting.sightings]
    if not candidates:
        return posting.source_url
    return min(candidates, key=lambda pair: (pair[0], len(pair[1])))[1]


def _earliest(left: datetime | None, right: datetime | None) -> datetime | None:
    if left is None:
        return right
    if right is None:
        return left
    return min(left, right)


def is_repost(existing: JobPosting, incoming: JobPosting, *, gap_days: int) -> bool:
    """Whether a matching key represents a new requisition rather than the same one.

    A role that closed and was posted again weeks later is a new requisition
    with a new hiring cycle, and merging it into the closed row hides that the
    first application went nowhere. The gap is measured from the close, not from
    the last sighting, because a posting can go quiet for a week and come back.
    """
    if existing.closed_at is None:
        return False
    reference = incoming.posted_at or incoming.first_seen_at
    return (reference - existing.closed_at).days >= gap_days
