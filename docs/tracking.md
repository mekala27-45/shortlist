# Tracking

What happens after an application goes out: reading the replies, moving the
application along, and surfacing the two things that are easy to lose.

## Nothing here sends mail

The Gmail scope is `gmail.readonly` and permanently so. That is not a default,
it is the whole shape of this half of the system:

- the watcher reads. It cannot mark a message read, cannot archive, cannot reply
- the follow up feature is a **draft on a dashboard with a copy button**, not a
  nudge at 3am
- the daily digest is an artifact written to disk and uploaded by the workflow,
  not a notification

A test asserts the scope, and another asserts that no module in the tracking
path imports anything that can send.

## Classifying a reply

Rejection language is formulaic, which is why this works without a model. There
are perhaps thirty sentences in circulation, and "we have decided to move
forward with other candidates" is not one anyone writes by accident.

Seven classes: `application_received`, `rejection`, `interview_invite`,
`assessment_request`, `recruiter_outreach`, `offer`, `other`.

A scored rule set rather than a regex chain, because the same email often
carries two signals and which one wins matters. Nearly every rejection opens by
thanking you for applying, often in the subject line, and a first-match-wins
chain reads that as an acknowledgement depending on the order somebody wrote the
patterns in. Reading a rejection as an acknowledgement leaves the application
sitting in the pipeline for three more weeks.

So: phrases carry weights, a phrase in the subject counts double, and a phrase
weighted 3 is **decisive**. When two classes both matched a decisive phrase, the
winner is the more consequential of the two by a fixed precedence, not the
higher scoring one. Offer, then rejection, then assessment, then invite, then
outreach, then acknowledgement.

Every classification carries the phrase that produced it. When this is wrong,
and it will be, that phrase tells you which rule to fix.

Mail from a job board's own domain is never a reply to an application, whatever
it says. Those get `other` without scoring.

## Matching a reply to an application

Three signals, tried in order, each weaker than the one before:

1. **Sender domain against the company domain.** Nearly always right.
2. **The company named in the message.** Used when the envelope belongs to an
   ATS, which it often does: Greenhouse sends from its own domain, so the
   envelope proves nothing about the employer.
3. **The role in the subject, then in the body, then submission recency.** Used
   only to choose between several applications at the same company.

A message that matches nothing goes to a review queue rather than being dropped.
An unmatched rejection is still the most useful mail in the inbox, and if the
matcher could not place it, that is a fact about the matcher.

Terminal applications stay matchable. Mail keeps arriving after a rejection, and
it belongs on that application's timeline rather than in the review queue; the
state machine refuses the backward move on its own.

The whole watcher is keyed on Gmail message ids, so a re-run over the same week
of mail writes nothing new. It runs every four hours over a seven day window, so
almost every message is seen many times.

## The state machine

```
discovered -> scored -> queued -> prepared -> submitted -> acknowledged
   -> assessment -> screen -> interviewing -> onsite -> offer
   -> rejected | withdrawn | ghosted | closed
```

Declared as an explicit table with no backward edges. An application that
reached an onsite and then got a rejection goes to rejected, not back to screen,
and a table that allowed the reverse would let a late acknowledgement email undo
real progress.

A transition the table does not allow **raises**. It is either a bug or a state
nobody thought about, and both should stop rather than quietly write a row that
makes every conversion rate on the analytics page wrong in a way nobody can
notice.

One edge looks like an oversight and is not: `scored -> submitted`. You can
apply to something from the Today list without this system preparing anything,
and refusing to record that would leave the funnel describing the tool's
activity rather than your job search.

## The two rules that run on a clock

**Ghosting, at 21 days.** Submitted, no classified inbound mail, three weeks
gone. Not rejected: nobody said no. Ghosted is its own terminal state because
the difference matters when you are reading a response rate, and because it is
the honest description.

Any classified reply resets it, including an automated acknowledgement. A
company that sent a receipt and then went quiet has stalled rather than ghosted,
and those look different in the data.

**The follow up draft, at 10 days.** Drafted once, put on the dashboard, never
sent. Assembled from a template with the company, role and date substituted, the
same way a cover letter is.

## What the digest carries

Two things earn a place, and nothing else does:

- **A new tier A posting.** The advantage this system has over refreshing a job
  board is that a direct ATS API returns a posting the same hour it goes live,
  and that is worth nothing if you find out on Thursday.
- **An assessment deadline.** A missed assessment deadline is the most avoidable
  loss in a job search: the company said yes, and then a date passed.

Plus two quieter lines: applications gone quiet for fourteen days, and follow up
drafts waiting.

Deadlines lead the markdown, because they are the only part that stops being
actionable if it is read a day late. Agency reposts never appear: a staffing
firm's copy scores like the real thing because it is the same description, and
putting one at the top of a daily digest is how it gets applied to.

```bash
uv run shortlist track --days 7      # read replies, move applications
uv run shortlist digest              # what is new, what is due
```

Both run in the ingestion workflow every four hours. The digest is uploaded as a
run artifact and printed into the job summary, which is how it reaches you in a
system with no way to send anything.

## Reading the analytics

Three rules run through every number on that page.

**A rate with a tiny denominator is not a rate.** Every breakdown carries its
count, and anything under eight applications renders as "1/5" rather than as a
confident 20 percent.

**A response is a human being replying.** An automated acknowledgement is not
one. Every ATS sends one, and counting them would put the response rate near 90
percent and make the page useless.

**Time to response is measured from submission**, not from discovery. A posting
that sat in the pipeline for a week before you applied did not take a week
longer to hear back.

Company size is not broken out, because nothing in this system knows it. That is
stated on the page rather than quietly omitted.

The number worth watching first is reply rate by how old the posting was when
you applied. It is the one lever in a job search that costs nothing.
