"""Matching a reply to the application it is about.

Three signals, tried in order, each weaker than the one before:

**The sender's domain against the company's domain.** Nearly always right, and
it handles the common indirection: mail from an ATS carries the employer's
domain in the reply-to or in the body even when the envelope says
greenhouse.io, so both are checked.

**Role keywords in the subject.** "Your application for Machine Learning
Engineer" against a posting titled the same. Only used to choose between
applications at the same company, never on its own, because every company in
this search is hiring for a role with a similar name.

**Submission recency.** The tiebreak, and the weakest of the three: among
applications at the same company with no other distinguishing signal, the most
recently submitted is the likeliest subject of a reply.

A message that matches nothing goes to a review queue rather than being dropped.
An unmatched rejection is still the most useful mail in the inbox: it says a
company said no, and if the matcher could not work out which application it was
about, that is a fact about the matcher rather than about the mail.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, datetime

from rapidfuzz import fuzz

from shortlist.normalize.company import normalize_company, normalize_domain

# Domains that belong to an ATS rather than to an employer. Mail from these
# names the employer somewhere else, so the envelope domain proves nothing.
ATS_DOMAINS: frozenset[str] = frozenset(
    {
        "greenhouse.io",
        "us.greenhouse-mail.io",
        "hire.lever.co",
        "lever.co",
        "ashbyhq.com",
        "workable.com",
        "smartrecruiters.com",
        "myworkday.com",
        "myworkdayjobs.com",
        "icims.com",
        "taleo.net",
        "recruitee.com",
        "bamboohr.com",
        "jobvite.com",
        "successfactors.com",
    }
)

TITLE_FLOOR = 70.0
_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
_WORD = re.compile(r"[a-z0-9+#]+")
_STOPWORDS = frozenset(
    {
        "the",
        "a",
        "an",
        "of",
        "for",
        "and",
        "to",
        "at",
        "in",
        "your",
        "our",
        "we",
        "you",
        "application",
        "role",
        "position",
        "job",
        "opportunity",
        "re",
        "fwd",
        "update",
        "regarding",
    }
)


@dataclass(frozen=True, slots=True)
class Candidate:
    """One application a message could be about."""

    job_id: str
    company: str
    company_domain: str | None
    title: str
    submitted_at: datetime | None
    status: str


@dataclass(frozen=True, slots=True)
class MatchResult:
    candidate: Candidate | None
    score: float
    reason: str
    needs_review: bool = False

    @property
    def matched(self) -> bool:
        return self.candidate is not None


def _tokens(value: str) -> set[str]:
    return {
        t for t in _WORD.findall((value or "").casefold()) if t not in _STOPWORDS and len(t) > 2
    }


def _domain_of(address: str) -> str:
    return normalize_domain((address or "").rsplit("@", maxsplit=1)[-1]) or ""


def company_mentioned(text: str, company: str) -> bool:
    """Is this employer named anywhere in the message.

    Used when the envelope domain belongs to an ATS. Compared on the normalized
    company name so that "Weights & Biases" and "Weights and Biases" agree.
    """
    normalized = normalize_company(company)
    if not normalized or len(normalized) < 3:
        return False
    haystack = normalize_company(text)
    return normalized in haystack


def match_message(
    *,
    sender: str,
    subject: str,
    body: str,
    candidates: list[Candidate],
    received_at: datetime | None = None,  # noqa: ARG001 - see below
) -> MatchResult:
    """Which application this message is about.

    ``received_at`` is accepted and unused. It is here because the obvious next
    improvement is to prefer applications submitted before the message arrived,
    which needs the timestamp, and changing the signature later would touch
    every caller. Better to take it now than to pretend it will not be needed.
    """
    if not candidates:
        return MatchResult(
            None, 0.0, "no submitted applications to match against", needs_review=True
        )

    sender_domain = _domain_of(sender)
    from_ats = sender_domain in ATS_DOMAINS
    text = f"{subject}\n{body}"[:8000]

    by_domain = [
        c
        for c in candidates
        if c.company_domain
        and not from_ats
        and (sender_domain == c.company_domain or sender_domain.endswith(f".{c.company_domain}"))
    ]
    if by_domain:
        narrowed, how = _narrow(by_domain, subject, text)
        return MatchResult(
            narrowed,
            0.95 if len(by_domain) == 1 else 0.8,
            f"the sender domain {sender_domain} is the employer's{how}",
        )

    by_name = [c for c in candidates if company_mentioned(text, c.company)]
    if by_name:
        narrowed, how = _narrow(by_name, subject, text)
        source = (
            f"{sender_domain} is an applicant tracking system, and the message names "
            f"{narrowed.company}"
            if from_ats and narrowed
            else f"the message names {narrowed.company if narrowed else 'the company'}"
        )
        return MatchResult(narrowed, 0.7 if len(by_name) == 1 else 0.55, f"{source}{how}")

    titled = _by_title(candidates, subject)
    if titled is not None:
        return MatchResult(
            titled,
            0.45,
            f"nothing identified the company, but the subject matches the title "
            f"{titled.title!r}. Worth a glance.",
            needs_review=True,
        )

    return MatchResult(
        None,
        0.0,
        f"could not tell which application this is about. Sender was {sender_domain or sender!r}.",
        needs_review=True,
    )


def _narrow(candidates: list[Candidate], subject: str, text: str) -> tuple[Candidate | None, str]:
    """Choose between applications at the same company."""
    if len(candidates) == 1:
        return candidates[0], ""

    titled = _by_title(candidates, subject)
    if titled is not None:
        return titled, f", and the subject names {titled.title!r}"

    # The subject is often just "Your application to Acme" while the body says
    # which role. Checked second rather than merged, because a title in the
    # subject is deliberate and a title in the body can be boilerplate.
    in_body = _by_title(candidates, text)
    if in_body is not None:
        return in_body, f", and the message names {in_body.title!r}"

    dated = [c for c in candidates if c.submitted_at is not None]
    if dated:
        latest = max(dated, key=lambda c: c.submitted_at or _EPOCH)
        return latest, (
            f", and with {len(candidates)} applications there and nothing in the subject to "
            f"tell them apart, this is the most recent one"
        )
    return candidates[0], ", chosen arbitrarily from several with no distinguishing signal"


def _by_title(candidates: list[Candidate], subject: str) -> Candidate | None:
    subject_tokens = _tokens(subject)
    if not subject_tokens:
        return None
    best: Candidate | None = None
    best_score = 0.0
    for candidate in candidates:
        overlap = subject_tokens & _tokens(candidate.title)
        score = float(fuzz.token_set_ratio(subject.casefold(), candidate.title.casefold()))
        if overlap:
            score += 10.0 * len(overlap)
        if score > best_score:
            best, best_score = candidate, score
    return best if best_score >= TITLE_FLOOR else None
