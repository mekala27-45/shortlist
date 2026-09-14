"""Test support that ships with the library.

The replay transport here is used by the adapter fixture tests and by the
offline pipeline run. It lives in the package rather than in the test tree
because an adapter is only as trustworthy as the recorded response it is
checked against, and that machinery is part of the contract each adapter has to
meet, not a detail of one test file.
"""

from shortlist.testing.gmail_fixtures import FixtureMessage, load_messages
from shortlist.testing.replay import ReplayTransport, RouteTable, load_routes

__all__ = [
    "FixtureMessage",
    "ReplayTransport",
    "RouteTable",
    "load_messages",
    "load_routes",
]
