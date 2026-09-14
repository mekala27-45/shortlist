"""One parser per alert sender, each with its own recorded fixture."""

from shortlist.adapters.email.parsers.base import (
    EmailParser,
    ParsedJob,
    canonical_listing_url,
    unwrap_tracking_url,
)
from shortlist.adapters.email.parsers.generic_list import (
    BuiltInAlertParser,
    DiceAlertParser,
    GlassdoorAlertParser,
    WellfoundAlertParser,
    ZipRecruiterAlertParser,
)
from shortlist.adapters.email.parsers.indeed import IndeedAlertParser
from shortlist.adapters.email.parsers.linkedin import LinkedInAlertParser


def default_parsers() -> list[EmailParser]:
    """Every parser, in the order senders are matched."""
    return [
        LinkedInAlertParser(),
        IndeedAlertParser(),
        WellfoundAlertParser(),
        DiceAlertParser(),
        BuiltInAlertParser(),
        ZipRecruiterAlertParser(),
        GlassdoorAlertParser(),
    ]


#: Every host these parsers emit links for. The enrichment step refuses to
#: fetch any of them, which is what keeps the no-scraping rule true in code
#: rather than only in the README.
LISTING_HOSTS: frozenset[str] = frozenset(
    host for parser in default_parsers() for host in parser.listing_hosts
)

__all__ = [
    "LISTING_HOSTS",
    "BuiltInAlertParser",
    "DiceAlertParser",
    "EmailParser",
    "GlassdoorAlertParser",
    "IndeedAlertParser",
    "LinkedInAlertParser",
    "ParsedJob",
    "WellfoundAlertParser",
    "ZipRecruiterAlertParser",
    "canonical_listing_url",
    "default_parsers",
    "unwrap_tracking_url",
]
