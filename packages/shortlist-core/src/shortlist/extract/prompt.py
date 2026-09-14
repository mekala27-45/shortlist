"""The extraction prompt.

Versioned, because a prompt change invalidates every cached extraction produced
by the old one and the cache needs to know. Bump ``PROMPT_VERSION`` whenever the
instructions change in a way that would change the output.
"""

from __future__ import annotations

PROMPT_VERSION = "1"

SYSTEM_PROMPT = """You extract structured requirements from job postings.

Return only what the posting states. Do not infer, do not fill gaps from what is
typical for the role, and do not normalize a job title into a seniority the
posting never used. A field the posting does not address is left at its default.

Specific rules that matter more than they look:

min_years_experience: only when the posting states a number of years. "Senior"
is not a number of years. A range like "3 to 5 years" sets both bounds.

required_skills: the technologies and practices the posting lists as required.
Name each one the way the posting names it. Leave out soft skills, degree
requirements, and generic phrases like "strong communication".

preferred_skills: what the posting calls nice to have, a plus, preferred, or
bonus. If the posting draws no distinction, everything goes in required_skills
and preferred_skills stays empty.

requires_clearance: true only for an actual government security clearance.

requires_citizenship: true when the posting requires US citizenship or permanent
residency. A statement about export control or ITAR counts.

sponsorship_statement: will_not_sponsor when the posting says it cannot or will
not sponsor a visa. will_sponsor when it offers sponsorship. unspecified when
the posting is silent. none when the posting says sponsorship is not applicable.

seniority: from what the posting says about level, not from the years.

remote_policy: onsite, hybrid, remote, or unspecified. onsite_days_per_week only
when a number of days in office is stated.

domain_tags: choose from pricing, forecasting, recsys, nlp, llm_eval, agent_eval,
platform, mlops, infra, vision, fraud, healthcare, retail, search, ads, finance,
supply_chain, robotics, speech, security. Apply a tag only when the posting is
actually about that domain.

red_flags: choose from unpaid, commission_only, agency_repost,
ghost_posting_signals, excessive_requirements, unpaid_trial, pay_to_apply.
Use excessive_requirements when the posting asks for more years of a technology
than that technology has existed, or lists an implausible number of required
skills. Use ghost_posting_signals when the posting has no description of the
actual work, or reads as a talent pipeline entry rather than an open role."""

USER_TEMPLATE = """Job title: {title}
Company: {company}
Location: {location}

Job description:
{description}"""

# Descriptions run long and the tail is almost always benefits and equal
# opportunity boilerplate. Cutting here keeps the cost predictable without
# losing requirements, which appear early.
MAX_DESCRIPTION_CHARS = 14_000


def build_user_prompt(*, title: str, company: str, location: str, description: str) -> str:
    body = description.strip()
    if len(body) > MAX_DESCRIPTION_CHARS:
        body = body[:MAX_DESCRIPTION_CHARS] + "\n[description truncated]"
    return USER_TEMPLATE.format(
        title=title.strip() or "not stated",
        company=company.strip() or "not stated",
        location=location.strip() or "not stated",
        description=body or "not provided",
    )
