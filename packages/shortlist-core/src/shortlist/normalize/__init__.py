"""Normalization. One implementation per concern, applied once at ingest."""

from shortlist.normalize.company import (
    candidate_slugs,
    company_slug,
    normalize_company,
    normalize_domain,
)
from shortlist.normalize.location import parse_location
from shortlist.normalize.text import html_to_text, jaccard, to_plain_text, word_shingles
from shortlist.normalize.title import canonical_role, clean_title, extract_seniority, title_key
from shortlist.normalize.url import apply_url_rank, canonicalize_url, detect_ats, domain_of

__all__ = [
    "apply_url_rank",
    "candidate_slugs",
    "canonical_role",
    "canonicalize_url",
    "clean_title",
    "company_slug",
    "detect_ats",
    "domain_of",
    "extract_seniority",
    "html_to_text",
    "jaccard",
    "normalize_company",
    "normalize_domain",
    "parse_location",
    "title_key",
    "to_plain_text",
    "word_shingles",
]
