"""Tier 4: coverage for the sites this system never touches directly."""

from shortlist.adapters.email.adapter import GmailAlertAdapter
from shortlist.adapters.email.gmail_client import (
    GMAIL_SCOPES,
    GmailClient,
    GmailMessage,
    GmailNotConfiguredError,
)
from shortlist.adapters.email.parsers import LISTING_HOSTS, default_parsers

__all__ = [
    "GMAIL_SCOPES",
    "LISTING_HOSTS",
    "GmailAlertAdapter",
    "GmailClient",
    "GmailMessage",
    "GmailNotConfiguredError",
    "default_parsers",
]
