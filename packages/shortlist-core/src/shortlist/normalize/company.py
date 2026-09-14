"""Company name normalization.

The same employer is "Stripe", "Stripe, Inc.", "STRIPE INC" and "Stripe Inc."
across four sources in one afternoon. Normalization has to collapse those
without collapsing "Scale AI" into "Scale" or "Meta" into "Meta Platforms" in a
way that loses the distinction between genuinely different employers.

The rule applied here: strip legal form suffixes, strip a leading article,
casefold, and collapse punctuation to single spaces. Nothing else. Fuzzy
matching between company names happens in the alias layer with a domain as
corroboration, never here, because a silent fuzzy merge of two employers is
unrecoverable once the rows are gone.
"""

from __future__ import annotations

import re
import unicodedata

# Ordered longest first so "private limited" is consumed before "limited".
_LEGAL_SUFFIXES: tuple[str, ...] = (
    "private limited",
    "pty limited",
    "public limited company",
    "incorporated",
    "corporation",
    "company",
    "limited",
    "holdings",
    "llc",
    "l l c",
    "inc",
    "corp",
    "ltd",
    "plc",
    "llp",
    "lp",
    "gmbh",
    "ag",
    "sarl",
    "sas",
    "sa",
    "bv",
    "nv",
    "oy",
    "ab",
    "as",
    "aps",
    "srl",
    "spa",
    "pty",
    "pte",
    "pvt",
    "kk",
    "co",
)

_PUNCT = re.compile(r"[^\w\s&+]+", flags=re.UNICODE)
_WS = re.compile(r"\s+")
_SLUG_STRIP = re.compile(r"[^a-z0-9]+")

# Domains that never identify an employer, so a posting carrying one of these
# must not be keyed on it.
_GENERIC_DOMAINS: frozenset[str] = frozenset(
    {
        "gmail.com",
        "googlemail.com",
        "yahoo.com",
        "hotmail.com",
        "outlook.com",
        "icloud.com",
        "greenhouse.io",
        "lever.co",
        "ashbyhq.com",
        "workable.com",
        "smartrecruiters.com",
        "recruitee.com",
        "myworkdayjobs.com",
        "icims.com",
        "taleo.net",
        "bamboohr.com",
        "linkedin.com",
        "indeed.com",
        "glassdoor.com",
        "ziprecruiter.com",
        "wellfound.com",
        "angel.co",
        "dice.com",
        "builtin.com",
        "remoteok.com",
        "remotive.com",
        "adzuna.com",
        "himalayas.app",
        "arbeitnow.com",
    }
)


def strip_accents(value: str) -> str:
    decomposed = unicodedata.normalize("NFKD", value)
    return "".join(c for c in decomposed if not unicodedata.combining(c))


def normalize_company(raw: str) -> str:
    """Return the comparison form of a company name.

    Empty input returns an empty string rather than raising, because a source
    occasionally sends a posting with no employer and that posting should be
    dropped by validation, not by an exception three frames down.
    """
    if not raw:
        return ""
    value = strip_accents(raw).casefold()
    value = value.replace("&", " and ")
    value = _PUNCT.sub(" ", value)
    value = _WS.sub(" ", value).strip()

    if value.startswith("the "):
        value = value[4:]

    # Repeat so "Foo Holdings Inc" loses both.
    changed = True
    while changed and value:
        changed = False
        for suffix in _LEGAL_SUFFIXES:
            if value.endswith(" " + suffix):
                candidate = value[: -(len(suffix) + 1)].strip()
                # Never strip a suffix down to nothing. "Co" on its own is a
                # company name, not a legal form.
                if candidate:
                    value = candidate
                    changed = True
                    break
    return _WS.sub(" ", value).strip()


def company_slug(raw: str) -> str:
    """Lowercase alphanumeric slug, the first guess an ATS resolver tries."""
    return _SLUG_STRIP.sub("", strip_accents(raw).casefold())


def company_slug_hyphenated(raw: str) -> str:
    """Hyphen separated slug, the second guess. Lever and Ashby both use these."""
    slug = _SLUG_STRIP.sub("-", strip_accents(raw).casefold())
    return slug.strip("-")


def candidate_slugs(raw: str) -> list[str]:
    """Every slug worth trying against an ATS, most likely first, deduplicated."""
    normalized = normalize_company(raw)
    seen: set[str] = set()
    out: list[str] = []
    for candidate in (
        company_slug(normalized),
        company_slug_hyphenated(normalized),
        company_slug(raw),
        company_slug_hyphenated(raw),
        company_slug(normalized.replace(" ai", "")) if normalized.endswith(" ai") else "",
    ):
        if candidate and candidate not in seen:
            seen.add(candidate)
            out.append(candidate)
    return out


def normalize_domain(value: str | None) -> str | None:
    """Bare registrable-ish domain, or None when the value identifies nobody.

    An ATS domain or a webmail domain is not an employer identity, and keying a
    posting on one would merge every company on that ATS into a single row.
    """
    if not value:
        return None
    cleaned = value.strip().casefold()
    for prefix in ("https://", "http://"):
        cleaned = cleaned.removeprefix(prefix)
    cleaned = cleaned.split("/")[0].split("?")[0].split("#")[0]
    cleaned = cleaned.split("@")[-1]
    cleaned = cleaned.removeprefix("www.").strip(".")
    if not cleaned or "." not in cleaned:
        return None
    for generic in _GENERIC_DOMAINS:
        if cleaned == generic or cleaned.endswith("." + generic):
            return None
    return cleaned


def is_generic_domain(value: str) -> bool:
    cleaned = value.strip().casefold().removeprefix("www.")
    return any(cleaned == g or cleaned.endswith("." + g) for g in _GENERIC_DOMAINS)
