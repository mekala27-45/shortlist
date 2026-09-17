# shortlist

A personal job pipeline. It watches every meaningful source of AI and ML
engineering jobs, scores each posting against a structured model of one person's
experience, prepares the ones worth applying to, and tracks what happens next.

**It never submits an application.** The browser driver fills the form, takes a
screenshot, and stops. Submission is a human click, every time. There is no
configuration flag that changes this, no endpoint that does it, and a test in CI
that greps the whole repository to keep it that way.

---

## Limitations, up front

These are not caveats to discover in month three. Read them before you decide
whether to run this.

**Alert email parsers break when senders change their templates.** LinkedIn,
Indeed, Dice and the rest rebuild their marketing emails without notice. When one
does, its parser stops finding jobs. The system records that as
`parser_returned_nothing` rather than swallowing it, because a silent zero looks
exactly like a quiet day, but you still have to go and fix the parser. Budget for
one of the seven breaking every couple of months.

**Workday needs manual completion often.** It requires an account per employer
tenant, uses a multi-step wizard, and its resume parser overwrites fields you
already typed. Expect to finish roughly a third of Workday applications by hand.
See [docs/ats-notes.md](docs/ats-notes.md) and
[docs/fill-driver.md](docs/fill-driver.md).

**Four ATS vendors are detected and not filled.** BambooHR, iCIMS, Taleo, and
anything else. The driver opens the tab, says which vendor it is, and flags the
whole application rather than half filling it from guessed selectors. iCIMS
renders inside a per-tenant iframe and Taleo generates element ids that change
between sessions, so a stable field map for either is not achievable from
selectors alone.

**The reply classifier is a rule set and it will be wrong sometimes.** It reads
the thirty or so sentences that rejections, invitations and assessment requests
are actually written with. Every classification records the phrase that produced
it, and anything it cannot place goes to a review queue rather than being
dropped, but a reply written unusually will land in the wrong column and you
will have to move it.

**The analytics page needs dozens of applications before it means anything.**
Every breakdown on it carries its count, and anything under eight applications
renders as a count rather than a percentage, on purpose. It is built and waiting
rather than useful on day one.

**Requirement extraction is a language model and gets it wrong sometimes.** A
posting will occasionally come back with a required skill it never asked for, or
a seniority it never stated. The extraction is cached per description, so a wrong
answer stays wrong until you clear the cache row. Every posting records which
extractor produced its requirements so you can tell model output from the
fallback.

**The fit score is a heuristic and needs retuning as the search progresses.**
Nothing in `config/scoring.yaml` was fitted against a benchmark, because there is
no benchmark for one person's job search. The golden set of thirty hand-labeled
postings is the only real check, and it goes stale in about six weeks. Rebuild it
monthly. See [docs/scoring.md](docs/scoring.md).

**The tailoring engine cannot make a claim you have not written.** It selects,
orders and formats sentences from `config/master_resume.yaml` and writes none of
its own, which is enforced by four separate checks and is the point rather than
a limitation. The consequence worth knowing: if a posting asks for something you
have never done, the resume will not mention it, and the dashboard will list it
under "asked for and not on the resume". That list is the useful output. See
[docs/tailoring.md](docs/tailoring.md).

**Whole-document keyword coverage barely moves, and that is honest.** The skills
section lists everything you have and is always rendered in full, so an ATS
keyword filter sees close to complete coverage whether tailoring ran or not.
The number that moves is coverage inside the summary and the selected bullets,
which is what a human reads. Both are stored and the analytics page puts them
against reply rate rather than assuming.

**No amount of automation fixes a resume that is not competitive for the role.**
This system finds postings faster and applies to them more consistently. It does
not make you a stronger candidate. If the response rate stays near zero across
fifty well-matched applications, the problem is upstream of anything here, and
the skill gap analytics is the part of the dashboard that will tell you where.

**The checked-in fixtures were synthesized, not recorded.** The environment this
was first built in denied outbound access to every job API, so each fixture was
written to the vendor's published schema rather than captured from a live call.
They prove the adapters parse their documented contracts. They do not prove the
contracts still match reality. Run `shortlist record-fixtures` once you have
network access; see `tests/fixtures/README.md`.

---

## What it does

```
INGEST      16 adapters: six direct ATS APIs, eight aggregator APIs, the Y
            Combinator company list resolved to ATS boards, schema.org career
            pages, and your own job alert emails through the Gmail API

NORMALIZE   one canonical schema, one requisition per row however many sources
            saw it, staffing agency reposts flagged, closed postings detected

EXTRACT     structured requirements through a language model with a Pydantic
            response model, cached by content hash so each posting is parsed once

SCORE       configurable hard filters, then a six component weighted score with
            every component stored and a human readable explanation

PREPARE     a resume tailored to the posting from bullets you wrote, an answer
            sheet for the form, and a cover letter assembled from your own
            material, validated and rendered to DOCX and PDF

FILL        Playwright against your own Chrome profile: detect the ATS, fill
            every field it is sure of, outline the ones it is not, screenshot,
            and stop at submit

TRACK       reads replies on a read-only Gmail scope, classifies them, moves
            the application, and tells you what has a deadline on it

MEASURE     the funnel, reply rate by source and band and posting age, time to
            reply, keyword coverage against reply rate, and which ATS the fill
            driver is actually worth using on
```

All three phases are complete: everything above, plus the API and the Today,
Pipeline, Job detail, Inbox and Analytics pages.

---

## What it will not do

- **No auto-submit.** Not behind a flag, not in a config file, not for trusted
  companies.
- **No scraping LinkedIn, Indeed, Wellfound or Glassdoor.** Those are covered
  through your own alert emails. `guard_url` raises if any code path tries to
  fetch one, and a test asserts it for every host the parsers know.
- **No CAPTCHA solving, no proxy rotation, no user agent spoofing.** If a site
  does not want automated access, the answer is the email adapter or a manual
  application.
- **No auto-answering EEO questions.** Every demographic question defaults to "I
  do not wish to answer" and only an explicit per-field override in a gitignored
  file changes that.
- **No mass-apply mode.** No "apply to everything above 50" button. The daily
  prepared batch is capped at 25, configurable down and not up.
- **No sending email.** The Gmail scope is read-only, permanently. The follow-up
  feature is a draft on a dashboard with a copy button, and the daily digest is
  a file, because neither can be anything else.
- **No clicking submit.** Every click in the browser package goes through one
  function that refuses a submit control by type, by role, by label, by
  identifier and by visible text, and that function has no parameter to turn it
  off. Pressing Enter in a form, calling `form.submit()` from script, and
  launching the browser headless are each separately forbidden by a test.
- **No ticking a consent or attestation checkbox.** "I certify that the
  information provided is true and complete" is a statement you make personally.
- **No storing your passwords.** The browser profile holds your sessions; the
  system never sees a credential.
- **No fabricated resume content.** The tailoring engine selects and orders
  bullets you wrote. It does not generate new claims, metrics or job titles.
  Four checks enforce it: the renderer records the provenance of every line, the
  finished PDF is diffed against that record, the finished PDF is independently
  checked against the master file, and CI walks the imports of the tailoring
  package to prove it cannot reach a language model at all.
- **No generated cover letter prose.** A letter is assembled from blocks you
  wrote plus facts quoted out of the posting. The letters are plain as a result.
- **No guessed form answers.** A field with no defensible answer is reported
  rather than filled, including every years-of-experience question about a skill
  with no role behind it.

---

## Setup

Needs Python 3.12, `uv`, Node 20 or later, a Postgres 16, LibreOffice for the
DOCX to PDF step, and a Chrome you can point at a second profile.

```bash
git clone <this repo> && cd shortlist
uv sync --extra browser       # the browser is an extra: the cron does not need one
cp .env.example .env          # then fill it in

docker compose up -d --wait db   # or just 'shortlist up', which does all of this
uv run alembic upgrade head

uv run shortlist seed         # config/companies.yaml into the watchlist
uv run shortlist resolve-ats  # find each company's ATS board, cache the answer
uv run shortlist ingest       # one run

uv run shortlist check-profile  # what is still missing from your master resume and profile
uv run shortlist prepare        # tailor the batch: resume, answer sheet, letter
uv run shortlist fill           # open each one and fill it. Never submits.
uv run shortlist track          # read replies, move applications along
uv run shortlist digest         # what is new and what has a deadline

uv run shortlist serve        # the API on :8000

cd web && npm install
SHORTLIST_API_URL=http://127.0.0.1:8000 npm run dev
```

### The four files that are about you

Four config files hold a person rather than a system: a home address, a phone
number, an email, a salary range and a whole resume. They are gitignored, and
each ships as an example. Copy them before the first run:

```bash
cp config/candidate.example.yaml       config/candidate.yaml
cp config/profile.example.yaml         config/profile.yaml
cp config/master_resume.example.yaml   config/master_resume.yaml
cp config/approved_answers.example.yaml config/approved_answers.yaml
```

Then edit those four. What you write stays on your machine and cannot reach a
commit. They are ignored rather than committed with placeholders because a
placeholder someone fills in is a tracked file, and the next commit publishes it.

`uv run shortlist check-profile` lists what is still missing.

Two setup jobs are worth doing properly before the first real batch.

[docs/setting-up-alerts.md](docs/setting-up-alerts.md) is the half hour that
turns on coverage for the sites this system does not fetch.

`config/profile.yaml` and `config/approved_answers.yaml` are the hour that makes
reviewing a prepared application take ten seconds instead of five minutes. See
[docs/answer-sheet.md](docs/answer-sheet.md).

### Configuration

Nothing secret lives in the repository. Every credential comes from the
environment and is validated by a Pydantic settings class at startup, so a
missing value surfaces as a named startup error rather than an AttributeError
four layers into an adapter on a 3am cron run.

| File | What it holds |
|---|---|
| `.env` | secrets and connection strings, gitignored |
| `config/candidate.yaml` | the model of your experience the score compares against. Gitignored; copy `candidate.example.yaml` |
| `config/skills.yaml` | the controlled skill vocabulary |
| `config/filters.yaml` | the hard filters |
| `config/scoring.yaml` | weights, bands, the role taxonomy scores |
| `config/companies.yaml` | seed companies for the watchlist |
| `config/agencies.yaml` | staffing firms, for repost detection |
| `config/master_resume.yaml` | every sentence a generated resume may contain. Gitignored; copy `master_resume.example.yaml` |
| `config/profile.yaml` | every answer a form keeps asking for. Gitignored; copy `profile.example.yaml` |
| `config/approved_answers.yaml` | your text for the open questions, reused verbatim. Gitignored; copy `approved_answers.example.yaml` |
| `config/eeo_override.yaml` | gitignored, absent by default, and the only way a demographic question gets answered |
| `config/ats_maps/*.yaml` | selectors per ATS vendor, edited when a vendor ships a redesign |

Every adapter that needs a credential disables itself with a message naming the
variable when it is missing, and the run report shows it as `disabled` rather
than as zero postings. Those are different facts and the dashboard shows them
differently.

---

## Running it on a schedule

`.github/workflows/ingest.yml` runs every four hours. Four hours rather than
daily because the advantage this has over refreshing a job board by hand is that
a direct ATS API returns a posting the same hour it goes live, and a daily run
throws that away.

The workflow fails loudly only when *every* adapter failed. A partial run is
normal: sources go down, and a run where eleven of sixteen worked is a run that
did its job.

---

## Layout

```
packages/shortlist-core/src/shortlist/
  adapters/       one module per source, each with its own fixture test
    ats/          greenhouse lever ashby workable smartrecruiters recruitee
    aggregators/  adzuna jsearch remotive remoteok arbeitnow himalayas usajobs hn_hiring
    startup/      the Y Combinator company list, resolved through the ATS resolver
    email/        Gmail, read-only, and one parser per alert sender
    jsonld/       generic career pages, robots.txt respected
  normalize/      company, title, location, url, text: one implementation each
  dedupe/         the key, the merge policy, agency repost detection
  extract/        requirement extraction and the skill vocabulary
  score/          hard filters, the weighted scorer, the explanation builder
  pipeline/       the ingestion run, enrichment, preparing a batch, filling, the digest
  tailor/         the master resume, bullet selection, DOCX and PDF, the no-invention guard
  answers/        the profile, the answer sheet matcher, cover letters, the answer library
  browser/        the fill driver: ATS detection, field maps, the click guard, Workday
  tracking/       reply classification, application matching, the state machine, follow ups
  api/            FastAPI read routes
  testing/        the replay transport the fixture tests and the offline run use
web/              Next.js dashboard
config/ats_maps/  one file of selectors per ATS vendor
docs/             setting up alerts, adding a source, ATS quirks, scoring,
                  tailoring, the answer sheet, the fill driver, tracking
```

---

## Development

```bash
uv run ruff check packages tests scripts
uv run mypy packages/shortlist-core/src tests scripts
uv run pytest -q                        # needs a Postgres; see tests/conftest.py
uv run pytest tests/test_no_submit.py   # the rules that do not bend
uv run pytest tests/test_tailoring.py   # including the no-invention boundary
uv run pytest tests/test_browser.py     # the driver, against saved forms
```

CI runs the no-submit check first and on its own, so it fails in twenty seconds
rather than after the full suite. It covers both hard rules: no code path that
submits, and no code path in the tailoring packages that can reach a language
model.

The tailoring tests need LibreOffice on PATH and the driver tests need Chromium,
and both skip without them. Do not let either stay skipped:
`test_tailoring_never_invents_content` is what keeps the resume honest, and the
Workday test is what proves the driver stops at a button that changes its own
label. CI installs both and then asserts that neither test reported as skipped,
because a green build that proved nothing is worse than a red one.

### Testing notes

Database tests run against a real Postgres, never SQLite. The schema uses JSONB,
Postgres-specific upserts and named constraints, and a suite that passed on
SQLite would be testing a different system than the one that ships. Set
`SHORTLIST_TEST_DATABASE_URL`, or start Docker and let testcontainers do it.

Each test gets its own Postgres schema rather than a shared one with a truncate,
so a test that leaves a row behind cannot change another test's counts.

---

## Backup and export

The database is the system. Everything else is reproducible from the config.

```bash
pg_dump "$SHORTLIST_DATABASE_URL" --no-owner --format=custom > shortlist-$(date +%F).dump
pg_restore --dbname "$SHORTLIST_DATABASE_URL" --clean --no-owner shortlist-2026-09-14.dump
```

On Neon, take a branch before any migration: it is instant and it is a real
restore point.

Two tables are worth keeping even if you drop everything else.
`requirement_cache` and `embedding_cache` are keyed by content hash, so restoring
them means a rebuild from scratch costs no extraction and no encoding.

Two more are worth keeping because they cannot be rebuilt at all.
`application_event` is append only and is the source of every number on the
analytics page, and `inbound_message` is the record of what companies actually
said. A posting can be re-ingested; a reply from March cannot.

The generated resumes and screenshots under `var/artifacts` are reproducible
from the master resume and the posting, so they are not in the dump. If you want
the exact PDF an employer received, keep the file rather than expecting a
rebuild to match it byte for byte.

Everything the dashboard shows is also available as JSON from the API, so a
`curl` against `/jobs?limit=200&include_filtered=true&include_closed=true` is a
complete export of the postings, and `/analytics` is a complete export of what
happened to the applications.

---

## Licence

Apache 2.0. See [LICENSE](LICENSE).
