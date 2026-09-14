"""Deduplication: one requisition, one row, however many sources saw it."""

from shortlist.dedupe.agency import (
    AgencyList,
    AgencyVerdict,
    classify_repost,
    description_overlap,
    description_similarity,
)
from shortlist.dedupe.key import PostingIdentity, build_identity, identity_for_domain
from shortlist.dedupe.merge import is_repost, merge_postings, merge_sightings

__all__ = [
    "AgencyList",
    "AgencyVerdict",
    "PostingIdentity",
    "build_identity",
    "classify_repost",
    "description_overlap",
    "description_similarity",
    "identity_for_domain",
    "is_repost",
    "merge_postings",
    "merge_sightings",
]
