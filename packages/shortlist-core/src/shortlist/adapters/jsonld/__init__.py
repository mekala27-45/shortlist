"""Generic career page adapter and its robots.txt gate."""

from shortlist.adapters.jsonld.adapter import (
    CareersTarget,
    JsonLdCareersAdapter,
    extract_jsonld_blocks,
)
from shortlist.adapters.jsonld.robots import RobotsDecision, RobotsGate

__all__ = [
    "CareersTarget",
    "JsonLdCareersAdapter",
    "RobotsDecision",
    "RobotsGate",
    "extract_jsonld_blocks",
]
