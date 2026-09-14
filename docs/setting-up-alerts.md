# Setting up the job alerts

This is the document that makes Tier 4 work.

LinkedIn, Indeed, Wellfound, Dice, Built In, ZipRecruiter and Glassdoor are
never fetched by this system. Not by an adapter, not by the enricher, not by
anything: `shortlist.pipeline.enrich.guard_url` raises if a code path ever tries,
and a test asserts it for every host the parsers know about.

Coverage for those sites comes from **your own job alert emails**. You set the
alert up once on each site, it lands in a Gmail label, and the inbox adapter
parses it. That is the whole mechanism, and it is the only reason those sites
appear in this system at all.

Budget about thirty minutes for the whole setup. You do it once.

---

## 1. Make the Gmail label first

In Gmail, create a label called **`job-alerts`**. Everything below routes into it.

Then create a filter so alerts skip the inbox and land in the label directly:

1. Gmail search box, click the filter icon.
2. In **Has the words**, paste:

   ```
   from:(jobalerts-noreply@linkedin.com OR alert@match.indeed.com OR invitetoapply@indeed.com OR jobs@mail.wellfound.com OR jobalerts@mail.dice.com OR noreply@email.builtin.com OR jobs@email.ziprecruiter.com OR noreply@mail.glassdoor.com)
   ```

3. **Create filter** -> tick **Skip the Inbox**, **Apply the label: job-alerts**,
   and **Also apply filter to matching conversations**.

The exact sending addresses drift. If a sender stops matching, the run report
says so: the adapter records an `unknown_sender` refusal naming the domain it
could not place, and it appears under WHAT SOURCES REFUSED. Add that domain to
the filter, and if it is a site with no parser yet, see
[adding-a-source.md](adding-a-source.md).

Set `SHORTLIST_GMAIL_ALERT_LABEL=job-alerts` if you named it something else.

---

## 2. Authorize Gmail, read only

The system requests exactly one scope, `gmail.readonly`, and a test asserts that
list has one element and contains no send or compose scope. It cannot send mail
even if a future bug tries to: the follow-up drafting in Phase 3 puts text on the
dashboard for you to send, because the OAuth grant leaves it no other option.

1. In Google Cloud Console, create a project and enable the **Gmail API**.
2. **Credentials** -> **Create credentials** -> **OAuth client ID** ->
   **Desktop app**. Download the JSON.
3. Put it somewhere outside the repository and point at it:

   ```bash
   export SHORTLIST_GMAIL_CLIENT_SECRET_FILE=~/.config/shortlist/gmail_client.json
   export SHORTLIST_GMAIL_TOKEN_FILE=~/.config/shortlist/gmail_token.json
   ```

4. Run the consent flow once:

   ```bash
   uv run shortlist gmail-auth
   ```

Both paths are gitignored, and the settings class refuses to start with one set
and not the other.

---

## 3. The alerts, site by site

Create each of these. The search strings are what you type into the site's own
search box before saving the alert, and they are tuned for ML engineering roles
in the New York metro plus US remote.

Set every alert to **daily**, never weekly. A weekly digest arrives after the
posting has been open five days, which is most of the window where applying
early still matters.

### LinkedIn

Search, then **Set alert** on the results page. Create these four separately;
LinkedIn ranks a narrow alert far better than a broad one.

| Keywords | Location | Filters |
|---|---|---|
| `"Machine Learning Engineer"` | New York, United States | Date posted: past 24 hours. Experience: Mid-Senior. On-site/Remote: Hybrid + On-site |
| `"Machine Learning Engineer"` | United States | Remote only. Date posted: past 24 hours |
| `"MLOps Engineer" OR "ML Platform Engineer"` | United States | Remote + Hybrid |
| `"Applied Machine Learning" OR "AI Engineer"` | New York, United States | Mid-Senior |

On each alert: **Alert frequency: Daily**, **Email: On**.

LinkedIn caps you at fifteen saved alerts. Four is plenty and keeps each one
specific enough that the emails stay short.

### Indeed

Search, then **Activate** the alert link under the results.

| What | Where | Options |
|---|---|---|
| `"machine learning engineer"` | Teaneck, NJ | Within 35 miles |
| `"machine learning engineer"` | Remote | |
| `"mlops" OR "ml platform"` | United States | |
| `title:("machine learning engineer")` | New York, NY | Within 25 miles, Last 24 hours |

The `title:` prefix is worth using on at least one: Indeed matches the whole
description by default and returns a lot of postings that merely mention machine
learning somewhere in a paragraph about the company.

### Wellfound

Profile -> **Job preferences**, then save the search.

- Roles: `Machine Learning Engineer`, `Data Engineer`, `Backend Engineer`
- Locations: `New York City`, `Remote (US)`
- Company size: 11 to 200, 201 to 500
- Notification frequency: **Daily**

Wellfound is startup-heavy, which means the YC path in Tier 3 already covers
some of it through the ATS resolver. Keep the alert anyway: it catches companies
whose board the resolver could not find.

### Dice

Search, then **Create job alert**.

- Keywords: `machine learning engineer NOT contract`
- Location: `Jersey City, NJ`, radius 30 miles
- Also create one with location `Remote`
- Employment type: Full-time
- Frequency: **Daily**

Dice is dense with staffing firms. That is fine: the agency detector flags them
and the dashboard hides them by default. Do not filter them out at the source,
because seeing how many of them there are is itself informative about a market.

### Built In NYC

Built In runs regional sites. Use the NYC one.

- <https://www.builtinnyc.com>, create an account
- Job alert keywords: `Machine Learning`, `MLOps`, `Data Platform`
- Experience: Mid level, Senior
- Frequency: **Daily**

Also worth adding **Built In** national with Remote selected.

### ZipRecruiter

- Keywords: `machine learning engineer`
- Location: `Teaneck, NJ`, 25 miles, and a second alert with `Remote`
- Frequency: **Daily**

ZipRecruiter syndicates heavily, so most of what it sends will already have
arrived from somewhere else. Dedupe collapses it. That is the system working,
not a wasted alert.

### Glassdoor

- Keywords: `machine learning engineer`
- Location: `New York, NY`
- Frequency: **Daily**

Glassdoor's alert email is the thinnest of the set: title, company, location and
little else. Everything from it arrives marked `partial` and is held at tier C
until something enriches it.

---

## 4. Check it worked

Wait for the first batch of emails, then:

```bash
uv run shortlist ingest --trigger alerts-check
```

Look at the run report for the `email_alerts` line. You want a postings count
above zero and an error count of zero.

Two failures look similar and mean different things:

| What you see | What it means | What to do |
|---|---|---|
| `unknown_sender` | A sender in the label has no parser | Add one, or remove that sender from the filter |
| `parser_returned_nothing` | A parser matched the sender and found no jobs in the message | That site changed its template. See below |

The second one is the one to watch. It is recorded rather than swallowed
precisely because a silent zero looks identical to a quiet day.

---

## 5. When a sender changes its template

It will happen. These are marketing emails and nobody tells you when they are
rebuilt.

1. Find the message in Gmail, **Show original**, save the HTML.
2. Drop it into `tests/fixtures/gmail/<sender>_alert.html`, replacing the old one.
3. Run `uv run pytest tests/test_adapters_email.py -k <sender>` and watch it fail.
4. Fix the parser in `packages/shortlist-core/src/shortlist/adapters/email/parsers/`.

One parser per sender, one fixture per parser, so a break names the site. Five of
the seven share `StackedListParser` and differ only by a config block; changing
one of those is usually a regex, not a rewrite.

---

## What this tier cannot do

Alert emails carry a title, a company, a location and at best two lines of
snippet. That is not a job description, and the system does not pretend it is:

- Every posting from this tier is stored as `source_confidence: partial`.
- Requirement extraction is skipped, because extracting from two lines produces
  confident nonsense.
- The enricher tries to find the employer's real board and copy the full
  description across. When it cannot, the posting's band is capped at tier C,
  whatever it scored, and the reason says so on the card.

So a role that only an alert email ever saw will sit on the dashboard as a
pointer for you to open by hand. That is the honest outcome, and it is still far
better than not knowing the role exists.
