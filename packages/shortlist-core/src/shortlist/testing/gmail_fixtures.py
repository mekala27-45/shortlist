"""Alert email fixtures as GmailMessage objects.

Lets the parsers and the inbox adapter be exercised without a Gmail connection,
which is what the tests and the offline run both need.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

from shortlist.adapters.email.gmail_client import GmailMessage


@dataclass(frozen=True, slots=True)
class FixtureMessage:
    filename: str
    sender: str
    subject: str
    days_ago: float = 1.0


DEFAULT_MESSAGES: tuple[FixtureMessage, ...] = (
    FixtureMessage(
        "linkedin_alert.html",
        "LinkedIn Job Alerts <jobalerts-noreply@linkedin.com>",
        "3 new jobs for machine learning engineer",
        0.5,
    ),
    FixtureMessage(
        "indeed_alert.html",
        "Indeed <alert@match.indeed.com>",
        "New machine learning engineer jobs in New Jersey",
        0.8,
    ),
    FixtureMessage(
        "dice_alert.html",
        "Dice Job Alerts <jobalerts@mail.dice.com>",
        "Your Dice job alert: machine learning engineer",
        1.2,
    ),
    FixtureMessage(
        "builtin_alert.html",
        "Built In <noreply@email.builtin.com>",
        "New jobs matching ML Engineer in NYC",
        1.4,
    ),
    FixtureMessage(
        "wellfound_alert.html",
        "Wellfound <jobs@mail.wellfound.com>",
        "Startup jobs for you",
        1.6,
    ),
    FixtureMessage(
        "ziprecruiter_alert.html",
        "ZipRecruiter <jobs@email.ziprecruiter.com>",
        "Machine Learning Engineer jobs near Teaneck, NJ",
        1.8,
    ),
    FixtureMessage(
        "glassdoor_alert.html",
        "Glassdoor Jobs <noreply@mail.glassdoor.com>",
        "New jobs for Machine Learning Engineer",
        2.0,
    ),
    FixtureMessage(
        "unknown_sender.html",
        "Some Newsletter <hello@newsletter.example.com>",
        "This week in machine learning",
        2.2,
    ),
)


def load_messages(
    fixture_dir: Path,
    messages: tuple[FixtureMessage, ...] = DEFAULT_MESSAGES,
    *,
    now: datetime | None = None,
) -> list[GmailMessage]:
    moment = now or datetime.now(UTC)
    out: list[GmailMessage] = []
    for index, spec in enumerate(messages):
        path = fixture_dir / spec.filename
        if not path.exists():
            continue
        out.append(
            GmailMessage(
                message_id=f"fixture-{index:03d}-{path.stem}",
                thread_id=f"thread-{index:03d}",
                sender=spec.sender,
                subject=spec.subject,
                received_at=moment - timedelta(days=spec.days_ago),
                html_body=path.read_text(encoding="utf-8"),
                text_body="",
                label_ids=["Label_job_alerts"],
            )
        )
    return out
