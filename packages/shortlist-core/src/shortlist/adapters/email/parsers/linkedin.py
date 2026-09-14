"""LinkedIn job alert emails.

Structure: each job is an anchor whose href is a /comm/jobs/view/ link wrapped
in a tracking redirect, with the title as the anchor text and the company and
location in the following sibling rows of the same table cell.

LinkedIn itself is never fetched. The URL is stored so the user can open it by
hand, and enrichment for these postings goes through the ATS resolver against
the company name instead.
"""

from __future__ import annotations

import re

from bs4 import Tag

from shortlist.adapters.email.parsers.base import (
    EmailParser,
    ParsedJob,
    canonical_listing_url,
    find_salary_text,
    split_company_location,
)

_JOB_VIEW = re.compile(r"/(?:comm/)?jobs/view/(\d+)")


class LinkedInAlertParser(EmailParser):
    name = "linkedin"
    sender_domains = ("linkedin.com", "e.linkedin.com", "bounce.linkedin.com")
    listing_hosts = ("linkedin.com",)

    def parse(self, html: str, text: str) -> list[ParsedJob]:  # noqa: ARG002
        # The text/plain alternative from this sender carries no job links, so
        # only the HTML part is read. The parameter stays because other senders
        # do use it and the contract is shared.
        soup = self.soup(html or "")
        out: list[ParsedJob] = []
        seen: set[str] = set()

        for anchor in self.links(soup):
            href = str(anchor.get("href") or "")
            url = canonical_listing_url(href)
            match = _JOB_VIEW.search(url)
            if not match:
                continue
            job_id = match.group(1)
            if job_id in seen:
                continue

            title = self.clean(anchor.get_text(" "))
            if not title or len(title) > 200:
                continue
            # LinkedIn repeats the job link on a "view job" button with no text.
            if title.casefold() in {"view job", "see job", "apply", "view", "see more jobs"}:
                continue

            company, location = self._company_and_location(anchor)
            if not company:
                continue

            seen.add(job_id)
            block_text = self.clean(_block_text(anchor))
            out.append(
                ParsedJob(
                    company=company,
                    title=title,
                    url=url,
                    location=location,
                    snippet=block_text[:600],
                    salary_text=find_salary_text(block_text),
                    extra={"linkedin_job_id": job_id},
                )
            )
        return out

    def _company_and_location(self, anchor: Tag) -> tuple[str, str | None]:
        """Walk up to the containing cell and read the lines under the title.

        LinkedIn nests the title anchor several tables deep and puts company and
        location in sibling rows. Walking up to the nearest table cell and
        reading its text lines is stable across their template revisions in a
        way that a fixed selector path is not.
        """
        container: Tag | None = anchor
        for _ in range(6):
            if container is None:
                break
            parent = container.parent
            if not isinstance(parent, Tag):
                break
            container = parent
            if parent.name in {"td", "table"}:
                lines = [
                    self.clean(line)
                    for line in parent.get_text("\n").split("\n")
                    if self.clean(line)
                ]
                title_text = self.clean(anchor.get_text(" "))
                if title_text in lines:
                    index = lines.index(title_text)
                    remainder = lines[index + 1 : index + 4]
                    if remainder:
                        company, location = split_company_location(remainder[0])
                        if location is None and len(remainder) > 1:
                            location = remainder[1] if len(remainder[1]) <= 60 else None
                        if company:
                            return company, location
        return "", None


def _block_text(anchor: Tag) -> str:
    node: Tag | None = anchor
    for _ in range(5):
        if node is None or node.parent is None or not isinstance(node.parent, Tag):
            break
        node = node.parent
        if node.name == "td":
            return node.get_text(" ")
    return anchor.get_text(" ")
