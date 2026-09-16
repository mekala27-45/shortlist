"""Tracking what happened after an application went out.

Classify the reply, match it to the application, move the state, and surface the
two things that are easy to lose: an assessment deadline, and an application
that has gone quiet.

Nothing in this package sends mail. The Gmail scope is read only and permanently
so, which is why the follow up feature is a draft on a dashboard rather than a
nudge at 3am.
"""

from shortlist.tracking.classify import Classification, MessageClass, classify
from shortlist.tracking.followup import FollowUpDraft, draft
from shortlist.tracking.match import Candidate, MatchResult, match_message
from shortlist.tracking.state import (
    FUNNEL_ORDER,
    TRANSITIONS,
    InvalidTransitionError,
    Status,
    Transition,
    can_move,
    funnel_rank,
    has_been_submitted,
    is_stale,
    is_terminal,
    machine_status,
    move,
    should_draft_follow_up,
    should_ghost,
)
from shortlist.tracking.watcher import GmailWatcher, WatchReport

__all__ = [
    "FUNNEL_ORDER",
    "TRANSITIONS",
    "Candidate",
    "Classification",
    "FollowUpDraft",
    "GmailWatcher",
    "InvalidTransitionError",
    "MatchResult",
    "MessageClass",
    "Status",
    "Transition",
    "WatchReport",
    "can_move",
    "classify",
    "draft",
    "funnel_rank",
    "has_been_submitted",
    "is_stale",
    "is_terminal",
    "machine_status",
    "match_message",
    "move",
    "should_draft_follow_up",
    "should_ghost",
]
