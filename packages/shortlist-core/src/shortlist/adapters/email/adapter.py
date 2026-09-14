"""The inbox adapter.

This is how LinkedIn, Indeed, Wellfound, Dice, Built In, ZipRecruiter and
Glassdoor get covered without a single request to any of them. The user creates
a job alert on each site, sets it to daily email, and files them all under one
Gmail label. This adapter reads that label.

Every posting it produces is ``source_confidence: partial``, because an alert
email carries a title, a company, a location and at best two lines of snippet.
Partial postings are scored on title alone until something enriches them, and
the enrichment path is the ATS resolver or the JSON-LD adapter against the
company, never a fetch of the listing URL.

Setup is documented in docs/setting-up-alerts.md, with the exact search strings
for each site. That document is what makes this tier work.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col

from shortlist.adapters.base import Adapter
from shortlist.adapters.email.gmail_client import GmailClient, GmailMessage, GmailNotConfiguredError
from shortlist.adapters.email.parsers import EmailParser, ParsedJob, default_parsers
from shortlist.adapters.http import HttpClient
from shortlist.adapters.parsing import coerce_float
from shortlist.db.models import GmailMessageRow, utcnow
from shortlist.logging_setup import get_logger
from shortlist.schema.enums import SourceConfidence, SourceTier
from shortlist.schema.raw import RawPosting
from shortlist.settings import Settings

log = get_logger(__name__)

# Messages older than this are ignored even if they carry the label. An alert
# for a role posted five weeks ago is a role that is filled or stale.
LOOKBACK_SAFETY_DAYS = 14


class GmailAlertAdapter(Adapter):
    """Parses job alert emails out of one Gmail label."""

    name = "email_alerts"
    source_tier = SourceTier.EMAIL_ALERT
    # An alert email is an event, not a listing. A posting it mentioned once is
    # not closed because the next day's email did not mention it again.
    enumerates_full_listing = False

    def __init__(
        self,
        session: AsyncSession,
        *,
        settings: Settings | None = None,
        client: GmailClient | None = None,
        parsers: list[EmailParser] | None = None,
        messages: list[GmailMessage] | None = None,
    ) -> None:
        super().__init__(settings=settings)
        self.session = session
        self.gmail = client or GmailClient(self.settings)
        self.parsers = parsers or default_parsers()
        # Injected messages let the parsers be exercised against recorded
        # fixtures without a Gmail connection, which is how the tests run.
        self._injected = messages

    def disabled_reason(self) -> str | None:
        if self._injected is not None:
            return None
        if not self.gmail.configured:
            return (
                "Gmail is not configured. Set SHORTLIST_GMAIL_CLIENT_SECRET_FILE and "
                "SHORTLIST_GMAIL_TOKEN_FILE, then run 'shortlist gmail-auth'. "
                "See docs/setting-up-alerts.md."
            )
        return None

    async def collect(self, client: HttpClient) -> list[RawPosting]:
        del client  # Gmail goes through its own SDK, not the shared HTTP client.

        processed = await self._processed_ids()
        try:
            messages = (
                self._injected
                if self._injected is not None
                else list(
                    self.gmail.messages(
                        label=self.settings.gmail_alert_label,
                        days=min(self.settings.gmail_lookback_days, LOOKBACK_SAFETY_DAYS),
                        exclude_ids=processed,
                    )
                )
            )
        except GmailNotConfiguredError as exc:
            self.record_error("gmail_not_configured", str(exc))
            return []

        out: list[RawPosting] = []
        for message in messages:
            if message.message_id in processed:
                continue
            parser = self._parser_for(message)
            if parser is None:
                await self._record_message(message, None, 0, "no parser for this sender")
                self.record_error(
                    "unknown_sender",
                    f"no parser matches {message.sender_domain!r}. Add one in "
                    "shortlist/adapters/email/parsers, or remove the label from that sender.",
                    target=message.sender_domain,
                )
                continue

            try:
                jobs = parser.parse(message.html_body, message.text_body)
            except Exception as exc:  # noqa: BLE001
                await self._record_message(message, parser.name, 0, f"{type(exc).__name__}: {exc}")
                self.record_error(
                    "parser_failed",
                    f"{parser.name} raised {type(exc).__name__}: {exc}. The sender has most "
                    "likely changed its template; check tests/fixtures/gmail.",
                    target=parser.name,
                )
                continue

            if not jobs:
                # A zero job parse from a matched sender is the signal that a
                # template changed. It is recorded, not swallowed.
                self.record_error(
                    "parser_returned_nothing",
                    f"{parser.name} matched the sender but extracted no postings from "
                    f"message {message.message_id}",
                    target=parser.name,
                )

            for job in jobs:
                posting = self._to_posting(job, message, parser)
                if posting is not None:
                    out.append(posting)
            await self._record_message(message, parser.name, len(jobs), None)

        log.info("email_alerts.parsed", messages=len(messages), postings=len(out))
        return out

    def _parser_for(self, message: GmailMessage) -> EmailParser | None:
        domain = message.sender_domain
        for parser in self.parsers:
            if parser.handles(domain):
                return parser
        return None

    def _to_posting(
        self, job: ParsedJob, message: GmailMessage, parser: EmailParser
    ) -> RawPosting | None:
        if not job.company or not job.title or not job.url:
            return None
        salary_min, salary_max = _salary_bounds(job.salary_text)
        return self.safe_build(
            target=parser.name,
            external_id=f"{parser.name}:{job.extra.get('source_key') or job.url}",
            company=job.company,
            title=job.title,
            apply_url=job.url,
            listing_url=job.url,
            location_raw=job.location,
            description_raw=job.snippet,
            description_is_html=False,
            source_confidence=SourceConfidence.PARTIAL,
            salary_min=salary_min,
            salary_max=salary_max,
            salary_currency="USD" if salary_min else None,
            salary_period_raw="year" if salary_min and salary_min > 1000 else None,
            posted_at=message.received_at,
            extra={
                "alert_sender": parser.name,
                "gmail_message_id": message.message_id,
                "subject": message.subject,
                "salary_text": job.salary_text,
                **job.extra,
            },
        )

    async def _processed_ids(self) -> set[str]:
        rows = (await self.session.execute(select(col(GmailMessageRow.message_id)))).scalars().all()
        return set(rows)

    async def _record_message(
        self, message: GmailMessage, parser: str | None, extracted: int, error: str | None
    ) -> None:
        statement = pg_insert(GmailMessageRow).values(
            message_id=message.message_id,
            thread_id=message.thread_id,
            sender=message.sender[:320],
            subject=message.subject,
            parser=parser,
            postings_extracted=extracted,
            parse_error=error,
            received_at=message.received_at,
            processed_at=utcnow(),
        )
        await self.session.execute(
            statement.on_conflict_do_update(
                index_elements=["message_id"],
                set_={
                    "parser": statement.excluded.parser,
                    "postings_extracted": statement.excluded.postings_extracted,
                    "parse_error": statement.excluded.parse_error,
                    "processed_at": statement.excluded.processed_at,
                },
            )
        )


def _salary_bounds(text: str | None) -> tuple[float | None, float | None]:
    """Two numbers out of a "$150,000 - $190,000" string, or nothing.

    A "k" suffix is expanded. A single figure with no range yields no bounds at
    all, because an alert email that says "$95/hr" and one that says "$95,000"
    look similar enough that guessing is worse than declining.
    """
    if not text:
        return None, None
    cleaned = text.replace("\u2013", "-").replace(" to ", "-")
    parts = [p.strip() for p in cleaned.split("-") if p.strip()]
    if len(parts) != 2:
        return None, None
    low, high = (_money(parts[0]), _money(parts[1]))
    if low is None or high is None or low > high:
        return None, None
    return low, high


def _money(value: str) -> float | None:
    raw = value.strip()
    multiplier = 1000.0 if raw.lower().rstrip().endswith("k") else 1.0
    number: Any = coerce_float(raw.rstrip("kK").strip())
    if number is None:
        return None
    return float(number) * multiplier
