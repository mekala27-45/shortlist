"""The dedupe key and the posting identity derived from it.

The same requisition shows up on Greenhouse, Adzuna, JSearch and a LinkedIn
alert email within an hour of going live. It has to collapse to one row.

The key is ``sha256(company_component | title_key | location_key)``.

``company_component`` prefers the resolved domain, because a domain is the
strongest identity signal available. It falls back to the normalized name. That
fallback creates one real problem: a posting seen with a domain and the same
posting seen without one produce different keys. That is handled in the alias
layer, which rewrites a name-keyed cluster onto a domain-keyed one once the
domain is known, rather than by dropping the domain from the key and accepting
worse merging for every posting that has one.
"""

from __future__ import annotations

import hashlib
import uuid
from dataclasses import dataclass

from shortlist.normalize.company import normalize_company, normalize_domain
from shortlist.normalize.title import title_key as build_title_key
from shortlist.schema.canonical import SHORTLIST_UUID_NAMESPACE, Location


@dataclass(frozen=True, slots=True)
class PostingIdentity:
    """Everything the dedupe key is built from, kept so it can be re-derived."""

    dedupe_key: str
    posting_id: uuid.UUID
    company_component: str
    company_normalized: str
    title_key: str
    location_key: str
    keyed_on_domain: bool


def company_component(company: str, domain: str | None) -> tuple[str, bool]:
    """The identity half of the key. Returns the component and whether it is a domain."""
    clean_domain = normalize_domain(domain)
    if clean_domain:
        return f"d:{clean_domain}", True
    return f"n:{normalize_company(company)}", False


def compute_dedupe_key(company_part: str, title_part: str, location_part: str) -> str:
    raw = f"{company_part}|{title_part}|{location_part}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def build_identity(
    *,
    company: str,
    company_domain: str | None,
    title: str,
    location: Location,
) -> PostingIdentity:
    """Derive the key and the uuid5 that must always accompany it."""
    part, on_domain = company_component(company, company_domain)
    t_key = build_title_key(title)
    loc_key = location.key
    key = compute_dedupe_key(part, t_key, loc_key)
    return PostingIdentity(
        dedupe_key=key,
        posting_id=uuid.uuid5(SHORTLIST_UUID_NAMESPACE, key),
        company_component=part,
        company_normalized=normalize_company(company),
        title_key=t_key,
        location_key=loc_key,
        keyed_on_domain=on_domain,
    )


def identity_for_domain(identity: PostingIdentity, domain: str) -> PostingIdentity:
    """Re-key an identity onto a domain it did not originally carry.

    Called when the ATS resolver or a later sighting resolves the employer's
    domain, so a name-keyed cluster can be merged into the domain-keyed one.
    """
    clean = normalize_domain(domain)
    if not clean:
        return identity
    part = f"d:{clean}"
    key = compute_dedupe_key(part, identity.title_key, identity.location_key)
    return PostingIdentity(
        dedupe_key=key,
        posting_id=uuid.uuid5(SHORTLIST_UUID_NAMESPACE, key),
        company_component=part,
        company_normalized=identity.company_normalized,
        title_key=identity.title_key,
        location_key=identity.location_key,
        keyed_on_domain=True,
    )
