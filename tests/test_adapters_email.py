"""One fixture test per alert sender.

These are the parsers most likely to break, because the senders change their
templates without notice. Each has its own fixture so a break names the sender.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from shortlist.adapters.email.parsers import (
    BuiltInAlertParser,
    DiceAlertParser,
    EmailParser,
    GlassdoorAlertParser,
    IndeedAlertParser,
    LinkedInAlertParser,
    WellfoundAlertParser,
    ZipRecruiterAlertParser,
    default_parsers,
    unwrap_tracking_url,
)

CASES: list[tuple[type[EmailParser], str, int, str, str]] = [
    (LinkedInAlertParser, "linkedin_alert.html", 3, "Anthropic", "linkedin.com"),
    (IndeedAlertParser, "indeed_alert.html", 2, "Chewy", "indeed.com"),
    (DiceAlertParser, "dice_alert.html", 2, "TEKsystems", "dice.com"),
    (BuiltInAlertParser, "builtin_alert.html", 1, "Instacart", "builtin.com"),
    (WellfoundAlertParser, "wellfound_alert.html", 1, "Harbor Analytics", "wellfound.com"),
    (ZipRecruiterAlertParser, "ziprecruiter_alert.html", 1, "Diverse Lynx", "ziprecruiter.com"),
    (GlassdoorAlertParser, "glassdoor_alert.html", 1, "American Express", "glassdoor.com"),
]


@pytest.mark.parametrize(("parser_class", "filename", "expected", "company", "host"), CASES)
def test_parser_extracts_every_job_in_its_fixture(
    parser_class: type[EmailParser],
    filename: str,
    expected: int,
    company: str,
    host: str,
    fixture_dir: Path,
) -> None:
    html = (fixture_dir / "gmail" / filename).read_text(encoding="utf-8")
    jobs = parser_class().parse(html, "")

    assert len(jobs) == expected
    assert company in {j.company for j in jobs}
    for job in jobs:
        assert job.title
        assert job.url.startswith("https://")
        assert host in job.url, "the stored URL must be the listing, not the click tracker"
        assert "utm_" not in job.url and "trackingId" not in job.url


def test_unwrap_handles_a_destination_in_a_query_parameter() -> None:
    wrapped = (
        "https://www.linkedin.com/comm/l/?url=https%3A%2F%2Fwww.linkedin.com"
        "%2Fcomm%2Fjobs%2Fview%2F4123456789%2F&trackingId=abc"
    )
    assert unwrap_tracking_url(wrapped).startswith("https://www.linkedin.com/comm/jobs/view/")


def test_unwrap_handles_a_destination_embedded_in_the_path() -> None:
    """Several bulk mail providers put the destination in the path, not a parameter."""
    wrapped = "https://email.builtin.com/c/https%3A%2F%2Fbuiltin.com%2Fjob%2Fml-engineer%2F2991144"
    assert unwrap_tracking_url(wrapped) == "https://builtin.com/job/ml-engineer/2991144"


def test_a_sender_with_no_parser_is_not_silently_dropped(fixture_dir: Path) -> None:
    html = (fixture_dir / "gmail" / "unknown_sender.html").read_text(encoding="utf-8")
    assert not any(p.handles("newsletter.example.com") for p in default_parsers())
    assert all(p.parse(html, "") == [] for p in default_parsers())


def test_every_parser_declares_the_hosts_it_emits() -> None:
    """The enrichment guard is built from these, so an empty list is a hole in it."""
    for parser in default_parsers():
        assert parser.listing_hosts, f"{parser.name} declares no listing hosts"
        assert parser.sender_domains, f"{parser.name} claims no sender domains"
