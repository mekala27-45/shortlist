"""robots.txt fetching, caching and enforcement.

Checked before every request the generic career page adapter makes. Three rules
that are not negotiable in this system:

1. A host that disallows the path is not fetched. The refusal is recorded on the
   run so it is visible rather than silent.
2. A declared Crawl-delay is honoured, and it raises the interval; it never
   lowers the floor of one request per domain per two seconds.
3. A robots.txt that cannot be fetched is treated as permissive for 2xx-absent
   cases (404 means no restrictions) and as restrictive when the server errors,
   because a 503 on robots.txt from a struggling server is the moment to back
   off rather than to start crawling it.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from urllib.parse import urlparse
from urllib.robotparser import RobotFileParser

from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from shortlist.adapters.http import HttpClient, HttpError
from shortlist.db.models import RobotsCacheRow, utcnow
from shortlist.logging_setup import get_logger

log = get_logger(__name__)

ROBOTS_TTL = timedelta(hours=24)
# The user agent token robots rules are matched against. The full header also
# carries a version and a contact address; the token is what a site operator
# writes in a rule.
UA_TOKEN = "shortlist"  # noqa: S105 - a robots.txt agent token, not a secret


@dataclass(frozen=True, slots=True)
class RobotsDecision:
    """Whether a URL may be fetched, and why not when it may not.

    ``kind`` separates two things that both mean "do not fetch" and mean very
    different things afterwards. A host that disallows the path has made a
    decision. A host whose robots.txt could not be fetched has told us nothing,
    and neither case is evidence that the postings on that page are gone.
    """

    allowed: bool
    crawl_delay: float | None
    reason: str
    kind: str = "allowed"  # allowed | disallowed | unreachable


class RobotsGate:
    """Per host robots.txt state, cached in the database across runs."""

    def __init__(self, session: AsyncSession, client: HttpClient) -> None:
        self.session = session
        self.client = client
        self._parsers: dict[str, RobotFileParser] = {}
        self._delays: dict[str, float | None] = {}
        self._unreachable: dict[str, str] = {}

    async def allows(self, url: str) -> RobotsDecision:
        """Whether this URL may be fetched, and how long to wait between requests."""
        host = urlparse(url).netloc.lower()
        if not host:
            return RobotsDecision(False, None, "no host in the URL", "unreachable")

        if host in self._unreachable:
            return RobotsDecision(False, None, self._unreachable[host], "unreachable")

        parser = self._parsers.get(host)
        if parser is None:
            parser = await self._load(host)
            if parser is None:
                return RobotsDecision(
                    False,
                    None,
                    self._unreachable.get(host, "robots.txt unavailable"),
                    "unreachable",
                )

        allowed = parser.can_fetch(UA_TOKEN, url)
        delay = self._delays.get(host)
        return RobotsDecision(
            allowed,
            delay,
            "allowed by robots.txt" if allowed else f"robots.txt on {host} disallows this path",
            "allowed" if allowed else "disallowed",
        )

    async def _load(self, host: str) -> RobotFileParser | None:
        row = await self.session.get(RobotsCacheRow, host)
        fresh = (
            row is not None
            and (row.fetched_at if row.fetched_at.tzinfo else row.fetched_at.replace(tzinfo=UTC))
            > datetime.now(UTC) - ROBOTS_TTL
        )
        if row is not None and fresh:
            if not row.reachable:
                self._unreachable[host] = (
                    f"robots.txt on {host} could not be fetched (status {row.status_code}); "
                    "treating the host as closed until it recovers"
                )
                return None
            return self._install(host, row.body, row.crawl_delay_seconds)

        body = ""
        status: int | None = None
        reachable = True
        try:
            response = await self.client.get_text(f"https://{host}/robots.txt")
            status = response.status_code
            body = response.text[:200_000]
        except HttpError as exc:
            status = exc.status_code
            if exc.kind == "absent" and exc.status_code in {401, 403}:
                # The host has explicitly refused. Not a missing file.
                reachable = False
            elif exc.kind == "absent":
                # 404 or 410: no robots.txt means no restrictions.
                body = ""
            else:
                reachable = False
        except Exception as exc:  # noqa: BLE001
            status = None
            reachable = False
            log.warning("robots.fetch_failed", host=host, error=str(exc))

        parser = self._install(host, body, None) if reachable else None
        delay = self._delays.get(host)

        statement = pg_insert(RobotsCacheRow).values(
            host=host,
            body=body,
            fetched_at=utcnow(),
            status_code=status,
            crawl_delay_seconds=delay,
            reachable=reachable,
        )
        await self.session.execute(
            statement.on_conflict_do_update(
                index_elements=["host"],
                set_={
                    "body": statement.excluded.body,
                    "fetched_at": statement.excluded.fetched_at,
                    "status_code": statement.excluded.status_code,
                    "crawl_delay_seconds": statement.excluded.crawl_delay_seconds,
                    "reachable": statement.excluded.reachable,
                },
            )
        )

        if not reachable:
            self._unreachable[host] = (
                f"robots.txt on {host} could not be fetched (status {status}); "
                "treating the host as closed"
            )
            return None
        return parser

    def _install(self, host: str, body: str, delay: float | None) -> RobotFileParser:
        parser = RobotFileParser()
        parser.set_url(f"https://{host}/robots.txt")
        parser.parse(body.splitlines())
        self._parsers[host] = parser

        resolved = delay
        if resolved is None:
            try:
                raw = parser.crawl_delay(UA_TOKEN)
                resolved = float(raw) if raw is not None else None
            except (TypeError, ValueError):
                resolved = None
        self._delays[host] = resolved
        return parser
