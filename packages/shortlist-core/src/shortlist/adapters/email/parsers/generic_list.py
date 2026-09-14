"""Parsers for senders that use the same stacked layout.

Wellfound, Dice, Built In, ZipRecruiter and Glassdoor all build their alert
emails the same way: one anchor per job carrying the title, with the company and
location on the lines beneath it inside the same cell. The differences are the
sender domain, the URL shape and a handful of button labels to ignore.

One implementation, five configurations, five fixtures. When one of them changes
its template, its own fixture test fails and names it.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from bs4 import Tag

from shortlist.adapters.email.parsers.base import (
    EmailParser,
    ParsedJob,
    canonical_listing_url,
    find_salary_text,
    split_company_location,
)

_COMMON_SKIP = {
    "view job",
    "view jobs",
    "apply",
    "apply now",
    "see more",
    "see all",
    "unsubscribe",
    "manage alerts",
    "update preferences",
    "view all jobs",
    "learn more",
    "save job",
    "privacy policy",
    "terms",
    "help",
    "browse jobs",
}


@dataclass(frozen=True, slots=True)
class ListParserConfig:
    name: str
    sender_domains: tuple[str, ...]
    listing_hosts: tuple[str, ...]
    job_path: re.Pattern[str]
    id_param: re.Pattern[str] | None = None
    extra_skip: frozenset[str] = frozenset()


class StackedListParser(EmailParser):
    """Shared implementation. Subclasses supply a config."""

    config: ListParserConfig

    def __init__(self) -> None:
        self.name = self.config.name
        self.sender_domains = self.config.sender_domains
        self.listing_hosts = self.config.listing_hosts

    def parse(self, html: str, text: str) -> list[ParsedJob]:  # noqa: ARG002
        # The text/plain alternative from this sender carries no job links, so
        # only the HTML part is read. The parameter stays because other senders
        # do use it and the contract is shared.
        soup = self.soup(html or "")
        skip = _COMMON_SKIP | set(self.config.extra_skip)
        out: list[ParsedJob] = []
        seen: set[str] = set()

        for anchor in self.links(soup):
            url = canonical_listing_url(str(anchor.get("href") or ""))
            if not self.config.job_path.search(url):
                continue
            title = self.clean(anchor.get_text(" "))
            if not title or title.casefold() in skip or len(title) > 200:
                continue

            key = url
            if self.config.id_param and (match := self.config.id_param.search(url)):
                key = match.group(1)
            if key in seen:
                continue

            cell = _nearest_cell(anchor)
            lines = [
                self.clean(line)
                for line in (cell.get_text("\n") if cell else "").split("\n")
                if self.clean(line)
            ]
            company, location = _company_location(lines, title)
            if not company:
                continue

            seen.add(key)
            joined = " ".join(lines)
            out.append(
                ParsedJob(
                    company=company,
                    title=title,
                    url=url,
                    location=location,
                    snippet=joined[:600],
                    salary_text=find_salary_text(joined),
                    extra={"source_key": key},
                )
            )
        return out


def _nearest_cell(anchor: Tag) -> Tag | None:
    node: Tag | None = anchor
    for _ in range(6):
        if node is None or not isinstance(node.parent, Tag):
            return None
        node = node.parent
        if node.name in {"td", "li", "article"}:
            return node
    return None


def _company_location(lines: list[str], title: str) -> tuple[str, str | None]:
    if title not in lines:
        return "", None
    tail = lines[lines.index(title) + 1 :]
    if not tail:
        return "", None
    company, location = split_company_location(tail[0])
    if location is None:
        for candidate in tail[1:3]:
            if 0 < len(candidate) <= 60 and not candidate.startswith("$"):
                location = candidate
                break
    return company, location


class WellfoundAlertParser(StackedListParser):
    config = ListParserConfig(
        name="wellfound",
        sender_domains=("wellfound.com", "angel.co", "mail.wellfound.com"),
        listing_hosts=("wellfound.com", "angel.co"),
        job_path=re.compile(r"/(?:jobs|company/[^/]+/jobs)/(\d+)", re.IGNORECASE),
        id_param=re.compile(r"/jobs/(\d+)", re.IGNORECASE),
        extra_skip=frozenset({"view startup", "see startup"}),
    )


class DiceAlertParser(StackedListParser):
    config = ListParserConfig(
        name="dice",
        sender_domains=("dice.com", "mail.dice.com", "email.dice.com"),
        listing_hosts=("dice.com",),
        job_path=re.compile(r"/job-detail/|/jobs/detail/", re.IGNORECASE),
        id_param=re.compile(r"/job-detail/([a-z0-9\-]+)", re.IGNORECASE),
        extra_skip=frozenset({"easy apply"}),
    )


class BuiltInAlertParser(StackedListParser):
    config = ListParserConfig(
        name="builtin",
        sender_domains=("builtin.com", "email.builtin.com"),
        listing_hosts=("builtin.com",),
        job_path=re.compile(r"/job/", re.IGNORECASE),
        id_param=re.compile(r"/job/.*?(\d{5,})", re.IGNORECASE),
    )


class ZipRecruiterAlertParser(StackedListParser):
    config = ListParserConfig(
        name="ziprecruiter",
        sender_domains=("ziprecruiter.com", "jobs.ziprecruiter.com", "email.ziprecruiter.com"),
        listing_hosts=("ziprecruiter.com",),
        job_path=re.compile(r"/(?:c|jobs|job)/", re.IGNORECASE),
        id_param=re.compile(r"lvk=([A-Za-z0-9_\-]+)", re.IGNORECASE),
        extra_skip=frozenset({"1-click apply", "one click apply"}),
    )


class GlassdoorAlertParser(StackedListParser):
    config = ListParserConfig(
        name="glassdoor",
        sender_domains=("glassdoor.com", "mail.glassdoor.com", "e.glassdoor.com"),
        listing_hosts=("glassdoor.com",),
        job_path=re.compile(r"/(?:job-listing|partner/jobListing|Job/)", re.IGNORECASE),
        id_param=re.compile(r"jobListingId=(\d+)", re.IGNORECASE),
        extra_skip=frozenset({"see salary", "company reviews"}),
    )
