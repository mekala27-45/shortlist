# Fixtures

## Provenance, stated plainly

These payloads were **synthesized to each API's published schema**, not captured
from a live call. The environment this repository was first built in denies
outbound access to every job API host at the egress proxy, so recording real
responses was not possible there.

What they prove:

- each adapter parses its documented contract into the canonical shape
- each adapter survives the absent, malformed and partial cases
- the dedupe, filter and scoring layers behave on realistic volume and overlap

What they do not prove:

- that a vendor's live response still matches its own documentation

Re-record them for real the first time this runs with network access:

    shortlist record-fixtures --adapter greenhouse --target anthropic

That writes the live body to the same path. Once every fixture has been
re-recorded, the tests become a genuine shape check and a vendor changing its
response breaks exactly one test.

## Regenerating the synthesized set

    uv run python scripts/build_fixtures.py

## What the content deliberately exercises

| Case | Where |
|---|---|
| One requisition on three sources | Anthropic ML Platform Engineer: greenhouse, remotive, linkedin alert |
| Staffing agency repost of another employer's description | `remoteok/index.json` "Get It Recruit" against `lever/scale.json` |
| A company renamed between sources | Weights & Biases in remotive against the seed list |
| Posting past the age cutoff | `lever/scale.json` search relevance role, 62 days old |
| Security clearance and citizenship | `smartrecruiters/verizon_detail_2.json` |
| Principal seniority | `greenhouse/anthropic.json` |
| Internship | `greenhouse/anthropic.json` |
| Onsite outside the commute set | `gmail/indeed_alert.html` Chewy, Plantation FL |
| Sales role that shares ML vocabulary | `greenhouse/databricks.json` |
| ATS board that 404s | the catch-all routes in `routes.yaml` |
| 200 response carrying an HTML sign-in page | the `signin-wall` Lever route |
| robots.txt disallowing the path | `careers.blocked-example.com` |
| Malformed JSON-LD block beside good ones | `jsonld/hioscar_careers.html` |
| Posting with no apply URL | `greenhouse/anthropic.json` |
| Hourly rate reported as an annual salary | `remoteok/index.json` Arcturus Labs |
| Unlisted ATS draft | `ashby/ramp.json` |
| Alert email from a sender with no parser | `gmail/unknown_sender.html` |
