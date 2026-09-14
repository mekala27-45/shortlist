# ATS notes

Per-vendor quirks, in the order they will cost you time.

---

## Workday

Budget for Workday to need manual completion perhaps a third of the time, and
treat that as a known limitation rather than a bug to fix.

Three things make it the highest failure rate target by a wide margin:

**It needs an account per employer tenant.** Not one Workday account: one per
company. `myworkdayjobs.com/company-a` and `myworkdayjobs.com/company-b` are
separate tenants with separate credentials, and the first application to any
employer is always a signup. Phase 3 stores which tenants have accounts so the
driver knows which applications it can even attempt.

**It is a multi-step wizard.** Contact information, then work experience, then
education, then voluntary disclosures, then review. Each step is a separate page
with its own validation, and a field that fails validation on step two surfaces
as a silent no-op on step three.

**Its resume parser overwrites what you typed.** Upload the resume first, let the
parse finish, then correct the fields. The other order loses your edits.

The Phase 3 rule for Workday: handle the wizard step by step with explicit waits,
and when anything is ambiguous, stop early and flag rather than pushing through.
A half-filled application you finish by hand is fine. A confidently wrong one you
do not notice is not.

Workday has no public read API, so it appears in this system only through the
JSON-LD adapter when an employer's careers page carries the markup, or through an
alert email.

---

## Greenhouse

The easiest of the six.

```
GET https://boards-api.greenhouse.io/v1/boards/{token}/jobs?content=true
```

Public, unauthenticated, one request per board, and `content=true` returns the
full description.

Two things to know:

- The description arrives **HTML-escaped inside a JSON string**. Everything goes
  through `to_plain_text`, which unescapes first and checks whether tags
  appeared.
- Employment type, remote status and pay range live in a free-form `metadata`
  array whose keys **the employer chooses**. The adapter checks several spellings
  and falls back to reading the location string. Do not rely on a fixed key.

The board token is usually the company name lowercased with punctuation removed.
The resolver finds it on the first slug most of the time.

---

## Lever

```
GET https://api.lever.co/v0/postings/{company}?mode=json
```

Returns a **bare list**, not an object.

The description is split across three fields and all three have to be joined:
`descriptionBody`, then the `lists` array of named sections rendered as HTML,
then `additional`. The requirements almost always live in `lists`, so an adapter
that reads only `description` produces postings with no requirements and a skill
coverage score built on nothing.

`workplaceType` is the reliable remote signal. `categories.location` is a display
string and often says "Remote - US" for a hybrid role.

---

## Ashby

```
GET https://api.ashbyhq.com/posting-api/job-board/{company}?includeCompensation=true
```

Pass the compensation flag. Ashby boards post salary more often than most, and
response rate by whether salary was posted is one of the things this system
exists to measure.

Two traps:

- **Unlisted drafts are in the payload.** `isListed: false` means the posting is
  not applyable. Including them inflates every count.
- **Compensation nests tiers, each with components.** A component may be salary,
  equity or bonus. Read only the one whose `compensationType` is `Salary`.
  Treating an equity range as pay puts numbers on the dashboard that mean
  nothing.

---

## Workable

```
GET https://apply.workable.com/api/v1/widget/accounts/{subdomain}?details=true
```

`details=true` splits the posting into `description`, `requirements` and
`benefits`. Join all three. The requirements block is where every required skill
lives.

The account name in the payload is more reliable than the subdomain for the
employer's display name.

---

## SmartRecruiters

```
GET https://api.smartrecruiters.com/v1/companies/{company}/postings
GET https://api.smartrecruiters.com/v1/companies/{company}/postings/{id}
```

The only one of the six that needs **two requests per posting**: the list
endpoint carries no description, the detail endpoint does.

That makes it the most expensive adapter here, which is why it has the most
conservative rate limit and a hard cap of 120 detail fetches per board per run. A
company with eight hundred open roles would otherwise consume the entire run.
When the cap is hit the adapter records it and keeps the remaining postings with
title only.

The description arrives in four named sections under `jobAd.sections`: company
description, job description, qualifications, additional information.

Company identifiers are case sensitive in a way the slug guesser does not always
get right.

---

## Recruitee

```
GET https://{company}.recruitee.com/api/offers/
```

Per company subdomain rather than a shared host, so pacing is per host and
concurrency is low. Recruitee boards belong to smaller companies and hammering
one is both rude and pointless.

`description` and `requirements` are separate fields. Join them.

---

## iCIMS and Taleo

Both are detected by the fill driver and neither has a usable public read API.
They reach this system through the JSON-LD adapter or an alert email.

Taleo in particular tends to sit behind a session that expires while you are
filling the form. Phase 3's rule of screenshotting and stopping matters more here
than anywhere except Workday.

---

## The resolver

Given a company name, it slugifies it several ways and probes each ATS endpoint
in turn, caching the answer in `company_ats`.

Three outcomes, and keeping them distinct is the whole design:

| Outcome | Cached | Why |
|---|---|---|
| resolved | 180 days | boards do not move often |
| miss | 30 days | a company can adopt an ATS next month |
| inconclusive | **never** | a timeout is not a fact about anybody |

The third one is the one that matters. Caching a network blip as "this company
has no ATS" drops a target company for thirty days and produces no error to
notice. `Resolution.cacheable` is false for an inconclusive probe and a test
asserts nothing is written.

An empty board still counts as resolved. A company with no open roles today has
an ATS, and recording which one is the resolver's job.
