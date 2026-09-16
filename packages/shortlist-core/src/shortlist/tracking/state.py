"""The application state machine, and the two rules that run on a clock.

The transition table is explicit rather than implied by whoever writes the next
transition, because the interesting question the analytics page asks is "what
fraction of submitted applications reached a screen", and that number is only
meaningful if a state can be reached exactly one way.

Two rules run on time rather than on an event.

**Ghosting.** Twenty one days after submitting, with no classified inbound mail,
the application is ghosted. Not rejected: nobody said no. Ghosted is its own
terminal state because the difference matters when you are looking at a response
rate by company size, and because it is the honest description.

**The follow up.** At day ten, the system drafts a follow up and puts it on the
dashboard. It does not send it, and it cannot: the Gmail scope is read only and
permanently so. The draft is text with a copy button, which is a smaller feature
than an automatic nudge and the one that cannot go wrong while the user is
asleep.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime

from shortlist.schema.enums import TERMINAL_STATUSES, ApplicationStatus

GHOST_AFTER_DAYS = 21
FOLLOW_UP_AFTER_DAYS = 10
STALE_IN_SUBMITTED_DAYS = 14

Status = ApplicationStatus

# Which states each state may move to. Backwards moves are absent on purpose:
# an application that reached an onsite and then got a rejection goes to
# rejected, not back to screen, and a table that allowed the reverse would let a
# late acknowledgement email undo real progress.
TRANSITIONS: dict[Status, frozenset[Status]] = {
    Status.DISCOVERED: frozenset({Status.SCORED, Status.CLOSED, Status.WITHDRAWN}),
    # Scored to submitted is allowed, and it is not an oversight. A person can
    # apply to something from the Today list without this system preparing
    # anything, and refusing to record that would leave the funnel describing
    # the tool's activity rather than his.
    Status.SCORED: frozenset(
        {Status.QUEUED, Status.PREPARED, Status.SUBMITTED, Status.CLOSED, Status.WITHDRAWN}
    ),
    Status.QUEUED: frozenset({Status.PREPARED, Status.CLOSED, Status.WITHDRAWN}),
    Status.PREPARED: frozenset({Status.SUBMITTED, Status.CLOSED, Status.WITHDRAWN}),
    Status.SUBMITTED: frozenset(
        {
            Status.ACKNOWLEDGED,
            Status.ASSESSMENT,
            Status.SCREEN,
            Status.INTERVIEWING,
            Status.OFFER,
            Status.REJECTED,
            Status.GHOSTED,
            Status.WITHDRAWN,
            Status.CLOSED,
        }
    ),
    Status.ACKNOWLEDGED: frozenset(
        {
            Status.ASSESSMENT,
            Status.SCREEN,
            Status.INTERVIEWING,
            Status.OFFER,
            Status.REJECTED,
            Status.GHOSTED,
            Status.WITHDRAWN,
        }
    ),
    Status.ASSESSMENT: frozenset(
        {
            Status.SCREEN,
            Status.INTERVIEWING,
            Status.OFFER,
            Status.REJECTED,
            Status.GHOSTED,
            Status.WITHDRAWN,
        }
    ),
    Status.SCREEN: frozenset(
        {
            Status.INTERVIEWING,
            Status.ONSITE,
            Status.OFFER,
            Status.REJECTED,
            Status.GHOSTED,
            Status.WITHDRAWN,
        }
    ),
    Status.INTERVIEWING: frozenset(
        {Status.ONSITE, Status.OFFER, Status.REJECTED, Status.GHOSTED, Status.WITHDRAWN}
    ),
    Status.ONSITE: frozenset({Status.OFFER, Status.REJECTED, Status.GHOSTED, Status.WITHDRAWN}),
    Status.OFFER: frozenset({Status.REJECTED, Status.WITHDRAWN, Status.CLOSED}),
    Status.REJECTED: frozenset(),
    Status.WITHDRAWN: frozenset(),
    Status.GHOSTED: frozenset({Status.REJECTED, Status.SCREEN, Status.INTERVIEWING, Status.OFFER}),
    Status.CLOSED: frozenset(),
}

# How far along each state is, for the funnel. Terminal states share the rank of
# the state they were reached from, which is why they are not in this ordering.
FUNNEL_ORDER: tuple[Status, ...] = (
    Status.DISCOVERED,
    Status.SCORED,
    Status.PREPARED,
    Status.SUBMITTED,
    Status.ACKNOWLEDGED,
    Status.ASSESSMENT,
    Status.SCREEN,
    Status.INTERVIEWING,
    Status.ONSITE,
    Status.OFFER,
)


def _reachable(start: Status, *, blocked: frozenset[Status] = frozenset()) -> frozenset[Status]:
    """Every status you can walk to from ``start``, never entering ``blocked``."""
    seen: set[Status] = set()
    stack = [start]
    while stack:
        node = stack.pop()
        if node in seen or node in blocked:
            continue
        seen.add(node)
        stack.extend(TRANSITIONS.get(node, frozenset()))
    return frozenset(seen)


# Statuses you cannot be in unless an application actually went out.
#
# Computed from TRANSITIONS rather than typed out, because a hand written list
# in one place and a state machine in another drift apart, and the direction
# they drift is always "the UI says you have not applied to something you
# applied to".
#
# Reachability from SUBMITTED alone is not the answer: WITHDRAWN and CLOSED are
# also reachable straight from DISCOVERED, so a posting that closed before he
# ever applied would count as applied. Subtracting the states reachable without
# passing through SUBMITTED removes exactly those.
REQUIRES_SUBMISSION: frozenset[Status] = _reachable(Status.SUBMITTED) - _reachable(
    Status.DISCOVERED, blocked=frozenset({Status.SUBMITTED})
)


def has_been_submitted(status: Status) -> bool:
    """Whether this application has gone to the employer.

    What the dashboard shows instead of an unpressed button. Rejected and
    ghosted count: both mean it was sent.
    """
    return status in REQUIRES_SUBMISSION


# Postings a preparation run has no business touching: he already sent it, he
# already said no to it, or it is gone. The union of the two sets rather than a
# third list, so adding a state to the transition table classifies it here too.
FINISHED_STATUSES: frozenset[Status] = REQUIRES_SUBMISSION | TERMINAL_STATUSES


def is_finished(status: Status) -> bool:
    """Whether the user is done with this posting.

    ``prepare --force`` rebuilt documents for anything tier A or B, which meant
    rebuilding them for applications he had already sent and skips he had
    already made, and each one took a slot out of the daily cap. The day's batch
    is for work that is still ahead of him.
    """
    return status in FINISHED_STATUSES


class InvalidTransitionError(ValueError):
    """A move the table does not allow.

    Raised rather than logged. A transition nobody declared is either a bug or a
    state nobody thought about, and both should stop rather than quietly write a
    row that makes the funnel wrong.
    """


@dataclass(frozen=True, slots=True)
class Transition:
    from_status: Status
    to_status: Status
    reason: str
    occurred_at: datetime


def can_move(current: Status, target: Status) -> bool:
    if current == target:
        return True
    return target in TRANSITIONS.get(current, frozenset())


def move(
    current: Status, target: Status, *, reason: str, when: datetime | None = None
) -> Transition:
    if not can_move(current, target):
        allowed = sorted(s.value for s in TRANSITIONS.get(current, frozenset()))
        msg = (
            f"{current.value} cannot become {target.value}. From {current.value} the only moves "
            f"are {allowed}. If this one is legitimate, add it to TRANSITIONS and say why."
        )
        raise InvalidTransitionError(msg)
    return Transition(current, target, reason, when or datetime.now(UTC))


def machine_status(current: Status, target: Status) -> Status:
    """The status an automated run is allowed to write, which is never backwards.

    An ingestion run re-sees a posting it found last week, re-scores it, and
    would write ``scored`` over whatever the posting has become since. For a
    posting the user submitted, skipped or had prepared, that is the one
    direction TRANSITIONS refuses, and refusing it here is what stops a re-run
    from rewinding his work back into the day's batch.

    The score itself still updates. Only the status is held, because the score
    is a fact about the posting and the status is a record of what he did.

    Returning ``current`` rather than raising is deliberate: an ingestion run
    re-seeing its own output is normal, not an error, and a run that stopped on
    the first already-handled posting would stop on every run after the first.
    """
    return target if can_move(current, target) else current


def is_terminal(status: Status) -> bool:
    return status in TERMINAL_STATUSES


def funnel_rank(status: Status) -> int:
    try:
        return FUNNEL_ORDER.index(status)
    except ValueError:
        return -1


def days_since(moment: datetime | None, now: datetime | None = None) -> int | None:
    if moment is None:
        return None
    reference = now or datetime.now(UTC)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    return max(0, (reference - moment).days)


def should_ghost(
    status: Status,
    submitted_at: datetime | None,
    last_inbound_at: datetime | None,
    *,
    now: datetime | None = None,
    after_days: int = GHOST_AFTER_DAYS,
) -> bool:
    """Silence for three weeks, and nobody ever replied.

    Any classified inbound mail resets this, including an acknowledgement:
    a company that sent an automated receipt and then went quiet has not ghosted
    the application from this system's point of view, it has stalled, and those
    look different in the response rate by company size.
    """
    if status is not Status.SUBMITTED:
        return False
    if last_inbound_at is not None:
        return False
    elapsed = days_since(submitted_at, now)
    return elapsed is not None and elapsed >= after_days


def should_draft_follow_up(
    status: Status,
    submitted_at: datetime | None,
    last_inbound_at: datetime | None,
    *,
    already_drafted: bool = False,
    now: datetime | None = None,
    after_days: int = FOLLOW_UP_AFTER_DAYS,
) -> bool:
    if already_drafted or status is not Status.SUBMITTED or last_inbound_at is not None:
        return False
    elapsed = days_since(submitted_at, now)
    return elapsed is not None and after_days <= elapsed < GHOST_AFTER_DAYS


def is_stale(status: Status, entered_at: datetime | None, *, now: datetime | None = None) -> bool:
    """Sitting in submitted long enough that the dashboard should say so."""
    if status is not Status.SUBMITTED:
        return False
    elapsed = days_since(entered_at, now)
    return elapsed is not None and elapsed >= STALE_IN_SUBMITTED_DAYS
