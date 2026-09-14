"""Indeed job alert emails.

Indeed routes every link through cts.indeed.com with the destination in a
parameter, and puts the title, company and location in three stacked lines
inside one table cell. Salary, when present, sits on its own line with a
currency symbol.
"""

from __future__ import annotations

import re

from bs4 import Tag

from shortlist.adapters.email.parsers.base import (
    EmailParser,
    ParsedJob,
    canonical_listing_url,
    find_salary_text,
)

_JOB_LINK = re.compile(r"(?:/rc/clk|/pagead/clk|/viewjob|/job/)", re.IGNORECASE)
_JOB_KEY = re.compile(r"[?&]jk=([a-f0-9]+)", re.IGNORECASE)
_SKIP_TEXT = {
    "view job",
    "apply now",
    "see all jobs",
    "unsubscribe",
    "view all",
    "manage alerts",
    "indeed",
    "apply",
    "save",
}


class IndeedAlertParser(EmailParser):
    name = "indeed"
    sender_domains = ("indeed.com", "match.indeed.com", "alert.indeed.com", "indeedemail.com")
    listing_hosts = ("indeed.com",)

    def parse(self, html: str, text: str) -> list[ParsedJob]:  # noqa: ARG002
        # The text/plain alternative from this sender carries no job links, so
        # only the HTML part is read. The parameter stays because other senders
        # do use it and the contract is shared.
        soup = self.soup(html or "")
        out: list[ParsedJob] = []
        seen: set[str] = set()

        for anchor in self.links(soup):
            url = canonical_listing_url(str(anchor.get("href") or ""))
            if not _JOB_LINK.search(url):
                continue
            title = self.clean(anchor.get_text(" "))
            if not title or title.casefold() in _SKIP_TEXT or len(title) > 200:
                continue

            key_match = _JOB_KEY.search(url)
            key = key_match.group(1) if key_match else url
            if key in seen:
                continue

            cell = _nearest_cell(anchor)
            lines = [
                self.clean(line)
                for line in (cell.get_text("\n") if cell else anchor.get_text("\n")).split("\n")
                if self.clean(line)
            ]
            company, location, snippet = _read_lines(lines, title)
            if not company:
                continue

            seen.add(key)
            out.append(
                ParsedJob(
                    company=company,
                    title=title,
                    url=url,
                    location=location,
                    snippet=snippet[:600],
                    salary_text=find_salary_text(" ".join(lines)),
                    extra={"indeed_jk": key_match.group(1)} if key_match else {},
                )
            )
        return out


def _nearest_cell(anchor: Tag) -> Tag | None:
    node: Tag | None = anchor
    for _ in range(6):
        if node is None or not isinstance(node.parent, Tag):
            return None
        node = node.parent
        if node.name == "td":
            return node
    return None


def _read_lines(lines: list[str], title: str) -> tuple[str, str | None, str]:
    """Company, location and snippet from the lines following the title."""
    if title not in lines:
        return "", None, " ".join(lines)
    index = lines.index(title)
    tail = lines[index + 1 :]
    company = tail[0] if tail else ""
    location = None
    for candidate in tail[1:3]:
        if len(candidate) <= 60 and not candidate.startswith("$"):
            location = candidate
            break
    snippet = " ".join(tail[1:6])
    return company, location, snippet
