"""Classifying a reply to an application.

Rejection language is formulaic, which is the whole reason this works without a
model. "We have decided to move forward with other candidates" is not a sentence
anyone writes by accident, and there are perhaps thirty of them in circulation.
The same is true of the other classes: an interview invitation asks about
availability, an assessment names a platform and a deadline, an acknowledgement
thanks you for applying and says nothing else.

The design is a scored rule set rather than a single regex, for one reason: the
same email often carries two signals, and which one wins matters. "Thank you for
applying. Unfortunately we will not be moving forward" is a rejection, not an
acknowledgement, and a first-match-wins regex chain gets that backwards
depending on the order somebody wrote the patterns in.

Every classification carries the phrase that produced it. When this is wrong,
and it will be, the phrase is what tells you which rule to fix.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum

from shortlist.normalize.text import html_to_text


class MessageClass(StrEnum):
    APPLICATION_RECEIVED = "application_received"
    REJECTION = "rejection"
    INTERVIEW_INVITE = "interview_invite"
    ASSESSMENT_REQUEST = "assessment_request"
    RECRUITER_OUTREACH = "recruiter_outreach"
    OFFER = "offer"
    OTHER = "other"


@dataclass(frozen=True, slots=True)
class Rule:
    """One phrase, what it means, and how much it is worth.

    Weights are on a scale where 3 is decisive on its own, 2 is strong, and 1
    contributes. An offer phrase is decisive because nobody writes "we are
    pleased to extend an offer" in an email that is not one.
    """

    pattern: re.Pattern[str]
    label: MessageClass
    weight: float
    description: str


def _rule(phrase: str, label: MessageClass, weight: float, description: str = "") -> Rule:
    return Rule(
        re.compile(phrase, re.IGNORECASE), label, weight, description or phrase.replace(r"\s*", " ")
    )


REJECTION_RULES: tuple[Rule, ...] = (
    _rule(r"move\s*forward\s*with\s*other\s*(candidates|applicants)", MessageClass.REJECTION, 3),
    _rule(
        r"not\s*(be\s*)?(moving|move)\s*forward\s*with\s*your\s*application",
        MessageClass.REJECTION,
        3,
    ),
    _rule(r"decided\s*(not\s*to\s*proceed|to\s*proceed\s*with\s*other)", MessageClass.REJECTION, 3),
    _rule(
        r"we\s*(have\s*)?(will\s*not|won'?t)\s*be\s*(proceeding|continuing)",
        MessageClass.REJECTION,
        3,
    ),
    _rule(r"pursue\s*other\s*candidates", MessageClass.REJECTION, 3),
    _rule(r"your\s*application\s*(was\s*)?(un)?successful", MessageClass.REJECTION, 2),
    _rule(
        r"not\s*(a\s*)?(the\s*)?(right|best)\s*(fit|match)\s*(for|at)", MessageClass.REJECTION, 2
    ),
    _rule(r"we\s*(are\s*)?unable\s*to\s*(offer|progress|move)", MessageClass.REJECTION, 2),
    _rule(r"position\s*has\s*been\s*filled", MessageClass.REJECTION, 3),
    _rule(r"\bunfortunately\b", MessageClass.REJECTION, 1),
    _rule(r"we\s*wish\s*you\s*(the\s*best|well|luck)", MessageClass.REJECTION, 1),
    _rule(r"keep\s*your\s*(resume|details|profile)\s*on\s*file", MessageClass.REJECTION, 1),
    _rule(r"after\s*careful\s*(consideration|review)", MessageClass.REJECTION, 1),
)

INVITE_RULES: tuple[Rule, ...] = (
    _rule(
        r"(schedule|set\s*up|book)\s*(a\s*)?(call|chat|interview|conversation|time)",
        MessageClass.INTERVIEW_INVITE,
        3,
    ),
    _rule(r"(would|are)\s*you\s*(be\s*)?(available|free)\b", MessageClass.INTERVIEW_INVITE, 2),
    _rule(
        r"invite\s*you\s*to\s*(an?\s*)?(interview|next\s*round|conversation)",
        MessageClass.INTERVIEW_INVITE,
        3,
    ),
    _rule(
        r"(calendly|savvycal|goodtime|greenhouse\.io/scheduling|cal\.com)",
        MessageClass.INTERVIEW_INVITE,
        3,
    ),
    _rule(r"next\s*step[s]?\s*(is|are|would\s*be)", MessageClass.INTERVIEW_INVITE, 2),
    _rule(
        r"(phone|recruiter|hiring\s*manager|technical)\s*screen\b", MessageClass.INTERVIEW_INVITE, 2
    ),
    _rule(r"share\s*(a\s*few|some)\s*times", MessageClass.INTERVIEW_INVITE, 2),
    _rule(r"\bon-?site\b|\bvirtual\s*on-?site\b", MessageClass.INTERVIEW_INVITE, 1),
)

ASSESSMENT_RULES: tuple[Rule, ...] = (
    _rule(
        r"(hackerrank|codesignal|codility|coderpad|karat|woven|triplebyte|dayforce\s*assessment)",
        MessageClass.ASSESSMENT_REQUEST,
        3,
    ),
    _rule(
        r"(take[- ]home|coding|technical|online)\s*(assessment|challenge|exercise|test)",
        MessageClass.ASSESSMENT_REQUEST,
        3,
    ),
    _rule(
        r"complete\s*(the\s*)?(assessment|challenge|exercise)", MessageClass.ASSESSMENT_REQUEST, 3
    ),
    _rule(r"(within|by)\s*\d+\s*(hours|days|business\s*days)", MessageClass.ASSESSMENT_REQUEST, 1),
    _rule(r"your\s*(assessment|challenge)\s*link", MessageClass.ASSESSMENT_REQUEST, 3),
)

RECEIVED_RULES: tuple[Rule, ...] = (
    _rule(
        r"(thank\s*you|thanks)\s*for\s*(applying|your\s*(application|interest))",
        MessageClass.APPLICATION_RECEIVED,
        3,
    ),
    _rule(r"we\s*(have\s*)?received\s*your\s*application", MessageClass.APPLICATION_RECEIVED, 3),
    _rule(
        r"your\s*application\s*(has\s*been\s*)?(received|submitted)",
        MessageClass.APPLICATION_RECEIVED,
        3,
    ),
    _rule(r"application\s*confirmation", MessageClass.APPLICATION_RECEIVED, 2),
    _rule(
        r"we\s*(are|will\s*be)\s*reviewing\s*(your\s*)?application",
        MessageClass.APPLICATION_RECEIVED,
        2,
    ),
)

OFFER_RULES: tuple[Rule, ...] = (
    _rule(r"(pleased|delighted|excited)\s*to\s*(extend|offer|make\s*you)", MessageClass.OFFER, 3),
    _rule(r"offer\s*(of\s*employment|letter)", MessageClass.OFFER, 3),
    _rule(r"we'?d?\s*(would\s*)?like\s*to\s*offer\s*you", MessageClass.OFFER, 3),
    _rule(r"your\s*(compensation|offer)\s*package", MessageClass.OFFER, 2),
)

OUTREACH_RULES: tuple[Rule, ...] = (
    _rule(
        r"came\s*across\s*your\s*(profile|resume|linkedin|background)",
        MessageClass.RECRUITER_OUTREACH,
        3,
    ),
    _rule(
        r"i'?m\s*(a\s*)?(technical\s*)?recruiter\s*(at|with|for)",
        MessageClass.RECRUITER_OUTREACH,
        2,
    ),
    _rule(
        r"(reaching\s*out|wanted\s*to\s*reach\s*out)\s*(about|regarding)\s*(an?\s*)?(role|opportunity|position)",
        MessageClass.RECRUITER_OUTREACH,
        2,
    ),
    _rule(
        r"(would|might)\s*you\s*be\s*(open|interested)\s*(to|in)",
        MessageClass.RECRUITER_OUTREACH,
        2,
    ),
    _rule(r"i\s*have\s*an?\s*(exciting\s*)?(role|opportunity)", MessageClass.RECRUITER_OUTREACH, 2),
)

ALL_RULES: tuple[Rule, ...] = (
    *REJECTION_RULES,
    *INVITE_RULES,
    *ASSESSMENT_RULES,
    *RECEIVED_RULES,
    *OFFER_RULES,
    *OUTREACH_RULES,
)

# Semantic ordering, not a confidence ordering, and it is what decides between
# two classes that both matched a decisive phrase. A rejection outranks an
# acknowledgement because a letter containing both is a rejection wrapped in
# politeness: nearly every rejection opens by thanking you for applying, often
# in the subject line, and reading that as an acknowledgement leaves the
# application sitting in the pipeline for three more weeks until the ghosting
# rule picks it up.
PRECEDENCE: tuple[MessageClass, ...] = (
    MessageClass.OFFER,
    MessageClass.REJECTION,
    MessageClass.ASSESSMENT_REQUEST,
    MessageClass.INTERVIEW_INVITE,
    MessageClass.RECRUITER_OUTREACH,
    MessageClass.APPLICATION_RECEIVED,
    MessageClass.OTHER,
)

DECISIVE = 3.0
MIN_SCORE = 2.0

# Senders whose mail is never about one of the user's applications.
NOISE_DOMAINS: frozenset[str] = frozenset(
    {
        "linkedin.com",
        "indeed.com",
        "glassdoor.com",
        "ziprecruiter.com",
        "dice.com",
        "builtin.com",
        "wellfound.com",
        "angel.co",
        "jobalerts-noreply.linkedin.com",
    }
)

_ASSESSMENT_PLATFORMS = (
    ("hackerrank", "HackerRank"),
    ("codesignal", "CodeSignal"),
    ("codility", "Codility"),
    ("coderpad", "CoderPad"),
    ("karat", "Karat"),
    ("woven", "Woven"),
)

_DEADLINE = re.compile(
    r"(?:within|in)\s*(?P<count>\d+)\s*(?P<unit>hours?|days?|business\s*days?)"
    r"|(?:by|before|due\s*(?:by|on))\s*(?P<date>[A-Z][a-z]+\s+\d{1,2}(?:,\s*\d{4})?)",
    re.IGNORECASE,
)


@dataclass(frozen=True, slots=True)
class Classification:
    label: MessageClass
    score: float
    confidence: float
    reason: str
    matched: tuple[str, ...] = ()
    assessment_platform: str | None = None
    assessment_deadline: datetime | None = None

    @property
    def is_terminal(self) -> bool:
        return self.label is MessageClass.REJECTION

    @property
    def advances(self) -> bool:
        return self.label in {
            MessageClass.INTERVIEW_INVITE,
            MessageClass.ASSESSMENT_REQUEST,
            MessageClass.OFFER,
        }


def classify(
    subject: str,
    body: str,
    *,
    sender_domain: str = "",
    received_at: datetime | None = None,
) -> Classification:
    """Which of the seven this message is, and why.

    The subject counts double. "Your application to Acme" and "Update on your
    application" carry the same body boilerplate and different intent, and the
    subject is where a sender says which one it is.
    """
    text = f"{subject}\n{html_to_text(body or '')}"[:12000]
    subject_text = subject or ""

    scores: dict[MessageClass, float] = {}
    hits: dict[MessageClass, list[str]] = {}
    decisive: set[MessageClass] = set()
    for rule in ALL_RULES:
        found = rule.pattern.search(text)
        if found is None:
            continue
        weight = rule.weight
        if rule.pattern.search(subject_text):
            weight *= 2
        if rule.weight >= DECISIVE:
            decisive.add(rule.label)
        scores[rule.label] = scores.get(rule.label, 0.0) + weight
        hits.setdefault(rule.label, []).append(found.group(0).strip()[:60])

    if sender_domain.casefold() in NOISE_DOMAINS:
        # A job board's own mail is an alert or a nudge, never a reply from an
        # employer, and letting it score keeps the review queue full of noise.
        return Classification(
            MessageClass.OTHER,
            0.0,
            1.0,
            f"{sender_domain} is a job board rather than an employer, so this is not a reply "
            f"to an application",
        )

    if not scores:
        return Classification(
            MessageClass.OTHER, 0.0, 0.0, "no phrase in it matched any of the known shapes"
        )

    # A decisive phrase is one nobody writes by accident. When two classes both
    # have one, the winner is the more consequential of the two rather than the
    # higher scoring, because score measures how many phrases matched and a
    # polite rejection matches more acknowledgement phrases than rejection ones.
    if decisive:
        best = min(decisive, key=PRECEDENCE.index)
    else:
        best = max(scores, key=lambda label: (scores[label], -PRECEDENCE.index(label)))
    top = scores[best]
    if top < MIN_SCORE:
        return Classification(
            MessageClass.OTHER,
            top,
            0.3,
            f"the strongest signal was {best.value} at {top:.1f}, below the floor of "
            f"{MIN_SCORE}. Queued for you to look at.",
            tuple(hits.get(best, ())),
        )

    runner_up = max((s for label, s in scores.items() if label is not best), default=0.0)
    confidence = min(1.0, top / (top + runner_up)) if top + runner_up else 1.0

    platform, deadline = (
        _assessment_details(text, received_at)
        if best is MessageClass.ASSESSMENT_REQUEST
        else (None, None)
    )

    return Classification(
        label=best,
        score=top,
        confidence=confidence,
        reason=f"matched {', '.join(hits.get(best, ()))[:160]}",
        matched=tuple(hits.get(best, ())),
        assessment_platform=platform,
        assessment_deadline=deadline,
    )


def _assessment_details(
    text: str, received_at: datetime | None
) -> tuple[str | None, datetime | None]:
    """Which platform, and by when.

    A missed assessment deadline is the most avoidable loss in a job search, so
    the deadline is extracted rather than left in the body for the user to find,
    and it goes to the top of the dashboard.
    """
    lowered = text.casefold()
    platform = next((name for token, name in _ASSESSMENT_PLATFORMS if token in lowered), None)

    base = received_at or datetime.now(UTC)
    match = _DEADLINE.search(text)
    if match is None:
        return platform, None

    if match.group("count"):
        count = int(match.group("count"))
        unit = (match.group("unit") or "").casefold()
        if unit.startswith("hour"):
            return platform, base + timedelta(hours=count)
        # Business days are counted as calendar days plus the weekend they are
        # most likely to cross. Being early is free; being a day late is not.
        days = count + 2 if "business" in unit else count
        return platform, base + timedelta(days=days)

    raw = match.group("date")
    if raw:
        for fmt in ("%B %d, %Y", "%B %d"):
            try:
                parsed = datetime.strptime(raw.strip(), fmt).replace(tzinfo=UTC)
            except ValueError:
                continue
            if parsed.year == 1900:
                parsed = parsed.replace(year=base.year)
                if parsed < base:
                    parsed = parsed.replace(year=base.year + 1)
            return platform, parsed
    return platform, None
