"""Gmail API access, read-only, permanently.

The scope constant below is the only scope this system ever requests. There is
no send scope and no compose scope, which means the follow-up drafting in
Phase 3 physically cannot mail anything: it can only put text on a dashboard for
a human to send. That is a design decision enforced by the OAuth grant rather
than by a flag someone can flip.

Credentials come from the environment. The client secret file and the token file
are both paths supplied by settings, both gitignored, and neither is read unless
Gmail is configured.
"""

from __future__ import annotations

import base64
import binascii
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from shortlist.logging_setup import get_logger
from shortlist.settings import Settings, get_settings

log = get_logger(__name__)

# The one scope. Read-only. Do not add to this list.
GMAIL_SCOPES: tuple[str, ...] = ("https://www.googleapis.com/auth/gmail.readonly",)

MAX_MESSAGES_PER_RUN = 200


class GmailNotConfiguredError(RuntimeError):
    """Raised when Gmail credentials are absent. Callers disable the adapter."""


@dataclass(slots=True)
class GmailMessage:
    """One alert email, decoded."""

    message_id: str
    thread_id: str | None
    sender: str
    subject: str
    received_at: datetime | None
    html_body: str = ""
    text_body: str = ""
    label_ids: list[str] = field(default_factory=list)

    @property
    def sender_domain(self) -> str:
        address = self.sender
        if "<" in address and ">" in address:
            address = address.split("<", 1)[1].split(">", 1)[0]
        return address.split("@")[-1].strip().strip(">").casefold()

    @property
    def body(self) -> str:
        return self.html_body or self.text_body


class GmailClient:
    """A thin wrapper over the Gmail API surface this system uses."""

    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()
        self._service: Any = None

    @property
    def configured(self) -> bool:
        return bool(self.settings.gmail_client_secret_file and self.settings.gmail_token_file)

    def _build_service(self) -> Any:
        if self._service is not None:
            return self._service
        if not self.configured:
            msg = (
                "Gmail is not configured. Set SHORTLIST_GMAIL_CLIENT_SECRET_FILE and "
                "SHORTLIST_GMAIL_TOKEN_FILE, then run 'shortlist gmail-auth' once."
            )
            raise GmailNotConfiguredError(msg)

        # Deferred: the Google client libraries are slow to import and are only
        # needed when Gmail is actually configured.
        from google.auth.transport.requests import Request  # noqa: PLC0415
        from google.oauth2.credentials import Credentials  # noqa: PLC0415
        from googleapiclient.discovery import build  # noqa: PLC0415

        token_path = Path(self.settings.gmail_token_file or "")
        if not token_path.exists():
            msg = (
                f"Gmail token file {token_path} does not exist. Run 'shortlist gmail-auth' "
                "once to complete the consent flow."
            )
            raise GmailNotConfiguredError(msg)

        # google-auth ships no annotations for this constructor.
        credentials = Credentials.from_authorized_user_file(  # type: ignore[no-untyped-call]
            str(token_path), list(GMAIL_SCOPES)
        )
        if not credentials.valid:
            if credentials.expired and credentials.refresh_token:
                credentials.refresh(Request())
                token_path.write_text(credentials.to_json(), encoding="utf-8")
            else:
                msg = (
                    "The Gmail token is invalid and cannot be refreshed. Run "
                    "'shortlist gmail-auth' again."
                )
                raise GmailNotConfiguredError(msg)

        granted = set(getattr(credentials, "scopes", None) or [])
        if granted and not granted.issubset(set(GMAIL_SCOPES)):
            msg = (
                f"The stored Gmail token carries scopes beyond read-only: {sorted(granted)}. "
                "This system must never hold a send scope. Delete the token file and "
                "re-run 'shortlist gmail-auth'."
            )
            raise GmailNotConfiguredError(msg)

        self._service = build("gmail", "v1", credentials=credentials, cache_discovery=False)
        return self._service

    def authorize_interactive(self) -> Path:
        """Run the one time consent flow and write the token file."""
        from google_auth_oauthlib.flow import InstalledAppFlow  # noqa: PLC0415

        if not self.settings.gmail_client_secret_file:
            msg = "SHORTLIST_GMAIL_CLIENT_SECRET_FILE is not set"
            raise GmailNotConfiguredError(msg)
        token_path = Path(self.settings.gmail_token_file or "gmail_token.json")
        flow = InstalledAppFlow.from_client_secrets_file(
            str(self.settings.gmail_client_secret_file), list(GMAIL_SCOPES)
        )
        credentials = flow.run_local_server(port=0)
        token_path.parent.mkdir(parents=True, exist_ok=True)
        token_path.write_text(credentials.to_json(), encoding="utf-8")
        return token_path

    def query(self, *, label: str | None = None, days: int = 3) -> str:
        """The Gmail search string for alert emails."""
        after = (datetime.now(UTC) - timedelta(days=days)).strftime("%Y/%m/%d")
        parts = [f"after:{after}"]
        if label:
            parts.append(f'label:"{label}"')
        return " ".join(parts)

    def messages(
        self, *, label: str | None = None, days: int = 3, exclude_ids: set[str] | None = None
    ) -> Iterator[GmailMessage]:
        """Every alert message in the window, decoded, newest first.

        Already processed ids are skipped before the per-message fetch, because
        the list call is one request and each fetch is another.
        """
        service = self._build_service()
        seen = exclude_ids or set()
        query = self.query(label=label, days=days)
        fetched = 0
        page_token: str | None = None

        while fetched < MAX_MESSAGES_PER_RUN:
            response = (
                service.users()
                .messages()
                .list(userId="me", q=query, maxResults=100, pageToken=page_token)
                .execute()
            )
            ids = [m["id"] for m in response.get("messages", []) if "id" in m]
            for message_id in ids:
                if message_id in seen:
                    continue
                if fetched >= MAX_MESSAGES_PER_RUN:
                    break
                payload = (
                    service.users()
                    .messages()
                    .get(userId="me", id=message_id, format="full")
                    .execute()
                )
                fetched += 1
                yield decode_message(payload)
            page_token = response.get("nextPageToken")
            if not page_token or not ids:
                break


def decode_message(payload: dict[str, Any]) -> GmailMessage:
    """Turn the Gmail API payload into the flat shape parsers want."""
    headers = {
        str(h.get("name", "")).casefold(): str(h.get("value", ""))
        for h in payload.get("payload", {}).get("headers", [])
    }
    received: datetime | None = None
    internal = payload.get("internalDate")
    if internal:
        try:
            received = datetime.fromtimestamp(int(internal) / 1000, tz=UTC)
        except (TypeError, ValueError, OverflowError, OSError):
            received = None

    html_body, text_body = _walk_parts(payload.get("payload", {}))
    return GmailMessage(
        message_id=str(payload.get("id", "")),
        thread_id=payload.get("threadId"),
        sender=headers.get("from", ""),
        subject=headers.get("subject", ""),
        received_at=received,
        html_body=html_body,
        text_body=text_body,
        label_ids=list(payload.get("labelIds", []) or []),
    )


def _walk_parts(part: dict[str, Any], depth: int = 0) -> tuple[str, str]:
    """Collect the HTML and plain text bodies out of a MIME tree."""
    if depth > 10:
        return "", ""
    mime = str(part.get("mimeType", "")).casefold()
    data = part.get("body", {}).get("data")
    html_out, text_out = "", ""

    if data:
        decoded = _b64url(data)
        if mime == "text/html":
            html_out = decoded
        elif mime == "text/plain":
            text_out = decoded

    for child in part.get("parts", []) or []:
        child_html, child_text = _walk_parts(child, depth + 1)
        html_out = html_out or child_html
        text_out = text_out or child_text
    return html_out, text_out


def _b64url(data: str) -> str:
    try:
        return base64.urlsafe_b64decode(data.encode("ascii")).decode("utf-8", "replace")
    except (binascii.Error, UnicodeDecodeError, ValueError) as exc:
        log.warning("gmail.decode_failed", error=str(exc))
        return ""
