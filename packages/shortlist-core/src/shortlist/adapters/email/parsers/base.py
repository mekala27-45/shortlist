"""Per sender alert email parsing.

One parser per sender, each with a recorded fixture. When LinkedIn changes its
template, exactly one parser breaks and one test names it, which is the same
property the source adapters have and for the same reason.

Everything these parsers produce is marked partial confidence. An alert email
carries a truncated description at best and a job title at worst. The scorer
handles partial postings by scoring on title and enriching later from a full
source, never by treating a two line snippet as a job description.
"""

from __future__ import annotations

import abc
import re
from dataclasses import dataclass, field
from urllib.parse import parse_qs, unquote, urlparse

from bs4 import BeautifulSoup, Tag

from shortlist.normalize.url import canonicalize_url


@dataclass(slots=True)
class ParsedJob:
    """One posting as an alert email described it."""

    company: str
    title: str
    url: str
    location: str | None = None
    snippet: str = ""
    salary_text: str | None = None
    extra: dict[str, str] = field(default_factory=dict)


class EmailParser(abc.ABC):
    """Base for the per sender parsers."""

    #: Stable name, recorded on the message row so a broken parser is findable.
    name: str = ""

    #: Sender domains this parser claims. Matched as a suffix on the From
    #: address domain, so linkedin.com matches jobalerts-noreply.linkedin.com.
    sender_domains: tuple[str, ...] = ()

    #: Hosts whose links this parser emits. Recorded so the enrichment step
    #: knows these URLs must never be fetched.
    listing_hosts: tuple[str, ...] = ()

    def handles(self, sender_domain: str) -> bool:
        domain = sender_domain.casefold()
        return any(domain == d or domain.endswith("." + d) for d in self.sender_domains)

    @abc.abstractmethod
    def parse(self, html: str, text: str) -> list[ParsedJob]:
        """Extract postings from one message."""

    # --- Shared helpers ---------------------------------------------------

    @staticmethod
    def soup(html: str) -> BeautifulSoup:
        return BeautifulSoup(html, "lxml")

    @staticmethod
    def clean(value: str | None) -> str:
        if not value:
            return ""
        return " ".join(value.replace("‌", " ").replace(" ", " ").split())

    @staticmethod
    def links(soup: BeautifulSoup) -> list[Tag]:
        return [a for a in soup.find_all("a") if isinstance(a, Tag) and a.get("href")]


# Query parameters that carry the real destination inside a click tracker.
_REDIRECT_PARAMS = ("url", "u", "r", "target", "redirect", "dest", "destination", "jobUrl")


# A destination embedded in the path rather than a query parameter. Built In,
# Wellfound and ZipRecruiter all do this, and several bulk mail providers do it
# by default, so it is not an edge case.
_EMBEDDED_URL = re.compile(r"(?<=.)(https?(?:%3A%2F%2F|%3a%2f%2f|://))", re.IGNORECASE)


def unwrap_tracking_url(url: str, depth: int = 0) -> str:
    """Recover the destination from a click tracking redirect.

    Alert emails route every link through a tracker. The destination sits either
    in a query parameter or inside the path, percent encoded, sometimes twice.
    Both forms are unwrapped here without making a request, because following
    the redirect would be a fetch against a site this system does not fetch.
    """
    if depth > 3 or not url:
        return url

    parsed = urlparse(url)
    params = parse_qs(parsed.query)
    for key in _REDIRECT_PARAMS:
        for candidate in params.get(key, []):
            decoded = unquote(candidate)
            if decoded.lower().startswith(("http://", "https://")):
                return unwrap_tracking_url(decoded, depth + 1)

    match = _EMBEDDED_URL.search(url)
    if match:
        tail = unquote(url[match.start() :])
        if tail.lower().startswith(("http://", "https://")) and tail != url:
            return unwrap_tracking_url(tail, depth + 1)
    return url


def canonical_listing_url(url: str) -> str:
    """Unwrap the tracker, then strip the tracking parameters that remain."""
    return canonicalize_url(unwrap_tracking_url(url))


_SALARY = re.compile(
    r"\$\s?\d{2,3}(?:,\d{3})?(?:\s?[kK])?\s*(?:-|to|\u2013)\s*\$?\s?\d{2,3}(?:,\d{3})?(?:\s?[kK])?"
)


def find_salary_text(text: str) -> str | None:
    match = _SALARY.search(text or "")
    return match.group(0).strip() if match else None


def split_company_location(value: str) -> tuple[str, str | None]:
    """Split the "Company - City, ST" line these emails use.

    The separator varies and company names contain hyphens, so the split is on
    the last separator and only when the tail looks like a place.
    """
    cleaned = EmailParser.clean(value)
    if not cleaned:
        return "", None
    # The dash separators are written as escapes rather than as the characters
    # themselves: the repository rule is that neither appears in a source file,
    # and a sweep with an exemption list stops being a rule.
    for separator in (" \u00b7 ", " \u2013 ", " - ", " | ", ", "):
        if separator in cleaned:
            head, _, tail = cleaned.rpartition(separator)
            tail = tail.strip()
            if head and _looks_like_location(tail):
                return head.strip(), tail
    return cleaned, None


_LOCATION_HINT = re.compile(
    r"(remote|hybrid|on-?site|united states|,\s*[A-Z]{2}\b|\b[A-Z]{2}\b$|metropolitan|area)",
    re.IGNORECASE,
)


def _looks_like_location(value: str) -> bool:
    if not value or len(value) > 60:
        return False
    return bool(_LOCATION_HINT.search(value))
