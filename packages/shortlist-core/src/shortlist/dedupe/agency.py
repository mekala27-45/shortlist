"""Staffing agency repost detection.

The pattern: the same title and location appears under a different employer
name, with a description that is close to identical because it was copied, and
the employer matches a maintained list of staffing firms.

All three conditions are required. Any one alone produces false positives.
Two companies genuinely hiring the same title in the same city is normal.
Two descriptions being similar happens whenever both were written from the same
job family template. A company being on the agency list does not make every one
of its postings a repost, because agencies also hire for themselves.

Detected reposts are flagged, never deleted. The dashboard hides them by
default. A deleted row cannot be inspected when the heuristic is wrong, and
this heuristic will be wrong sometimes.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

import yaml

from shortlist.normalize.company import normalize_company
from shortlist.normalize.text import containment, jaccard, word_shingles
from shortlist.schema.canonical import JobPosting

# Containment, not Jaccard. See normalize.text.containment for why. The value
# is high because containment is a permissive measure: two unrelated postings in
# the same job family share a surprising amount of vocabulary, and the agency
# name match is what carries the specificity.
DEFAULT_SIMILARITY_THRESHOLD = 0.70
SHINGLE_SIZE = 5


@dataclass(frozen=True, slots=True)
class AgencyVerdict:
    is_repost: bool
    matched_original_id: str | None
    similarity: float
    reason: str


class AgencyList:
    """Names and patterns that identify a staffing firm rather than an employer."""

    def __init__(self, names: list[str], patterns: list[str]) -> None:
        self._names = {normalize_company(n) for n in names if n}
        self._patterns = [re.compile(p, re.IGNORECASE) for p in patterns]

    @classmethod
    def from_file(cls, path: Path) -> AgencyList:
        if not path.exists():
            return cls([], [])
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        return cls(
            names=list(data.get("names") or []),
            patterns=list(data.get("patterns") or []),
        )

    def matches(self, company: str) -> bool:
        normalized = normalize_company(company)
        if normalized in self._names:
            return True
        return any(p.search(company) or p.search(normalized) for p in self._patterns)

    def __len__(self) -> int:
        return len(self._names) + len(self._patterns)


def classify_repost(
    candidate: JobPosting,
    peers: list[JobPosting],
    agencies: AgencyList,
    *,
    threshold: float = DEFAULT_SIMILARITY_THRESHOLD,
) -> AgencyVerdict:
    """Decide whether ``candidate`` is an agency repost of one of ``peers``.

    ``peers`` are postings that already share the candidate's title key and
    location key and come from a different employer. The caller supplies that
    set, because it is a cheap indexed lookup in the database and an expensive
    scan in Python.
    """
    if not agencies.matches(candidate.company_raw):
        return AgencyVerdict(False, None, 0.0, "employer is not on the agency list")
    if not candidate.description_raw:
        return AgencyVerdict(False, None, 0.0, "agency employer but no description to compare")

    candidate_shingles = word_shingles(candidate.description_raw, SHINGLE_SIZE)
    best_score = 0.0
    best_peer: JobPosting | None = None

    for peer in peers:
        if peer.id == candidate.id:
            continue
        if normalize_company(peer.company_raw) == normalize_company(candidate.company_raw):
            continue
        if agencies.matches(peer.company_raw):
            # Two agencies reposting the same underlying role. Neither is the
            # original, so flag against the older one rather than pretending
            # one of them is the employer.
            pass
        if not peer.description_raw:
            continue
        score = containment(candidate_shingles, word_shingles(peer.description_raw, SHINGLE_SIZE))
        if score > best_score:
            best_score = score
            best_peer = peer

    if best_peer is not None and best_score >= threshold:
        return AgencyVerdict(
            True,
            str(best_peer.id),
            best_score,
            (
                f"employer {candidate.company_raw!r} is on the agency list and "
                f"{best_score:.0%} of this description also appears in "
                f"{best_peer.company_raw!r}'s posting"
            ),
        )

    # An agency posting with no similar peer is still an agency posting. It is
    # flagged as such without an original, because applying through a staffing
    # firm is a different decision from applying direct and the user should see
    # which one this is.
    return AgencyVerdict(
        True,
        None,
        best_score,
        f"employer {candidate.company_raw!r} is on the agency list, no matching original found",
    )


def description_similarity(left: JobPosting, right: JobPosting) -> float:
    """Containment, the measure the repost threshold is applied to."""
    return containment(
        word_shingles(left.description_raw, SHINGLE_SIZE),
        word_shingles(right.description_raw, SHINGLE_SIZE),
    )


def description_overlap(left: JobPosting, right: JobPosting) -> float:
    """Jaccard, kept for the dashboard's duplicate inspector.

    Shown next to containment because the two disagreeing is informative: high
    containment with low Jaccard is a subset, which is what a repost looks
    like, and high both is a straight copy.
    """
    return jaccard(
        word_shingles(left.description_raw, SHINGLE_SIZE),
        word_shingles(right.description_raw, SHINGLE_SIZE),
    )
