"""Drafting a follow up, which is the whole feature.

The Gmail scope is read only and permanently so, which means this module cannot
send anything and neither can anything downstream of it. What it produces is
text on a dashboard with a copy button.

That is a smaller feature than an automatic nudge, and it is the right one.
A follow up is a short note from a person who wants a job, and the value of it
is entirely in a human having decided to send it. An automated one sent at 3am
on day ten to everyone who has not replied is a different artifact wearing the
same words.

The draft is assembled the same way a cover letter is: from a template the user
can edit, with the company and role substituted, and nothing generated.
"""

from __future__ import annotations

from dataclasses import dataclass

SUBJECT_TEMPLATE = "Following up: {title}"

BODY_TEMPLATE = """Hello,

I applied for the {title} role at {company} on {submitted_date} and wanted to
follow up briefly.

I am still very interested, and happy to share anything that would help, whether
that is more detail on my work or availability for a conversation.

Thank you for your time.

{signature}
"""


@dataclass(frozen=True, slots=True)
class FollowUpDraft:
    subject: str
    body: str
    days_since_submitted: int

    @property
    def text(self) -> str:
        return f"Subject: {self.subject}\n\n{self.body}"


def draft(
    *,
    company: str,
    title: str,
    submitted_date: str,
    days_since_submitted: int,
    signature: str,
) -> FollowUpDraft:
    return FollowUpDraft(
        subject=SUBJECT_TEMPLATE.format(title=title),
        body=BODY_TEMPLATE.format(
            company=company,
            title=title,
            submitted_date=submitted_date,
            signature=signature,
        ).strip()
        + "\n",
        days_since_submitted=days_since_submitted,
    )
