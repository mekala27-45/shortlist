# Build status

All three phases are complete as of 15 September 2026. Every build order step 1
through 31 is implemented, tested and running.

## What runs

    uv sync --extra browser
    docker compose up -d --wait db   # --wait matters: plain up -d returns before Postgres accepts connections
    uv run alembic upgrade head
    uv run shortlist seed
    uv run shortlist resolve-ats
    uv run shortlist ingest
    uv run shortlist check-profile    # what is missing from the master resume and profile
    uv run shortlist prepare          # resume, answer sheet and letter per posting
    uv run shortlist fill             # open each one and fill it. Never submits.
    uv run shortlist track            # read replies, move applications along
    uv run shortlist digest           # what is new and what has a deadline
    uv run shortlist serve            # http://127.0.0.1:8000/docs
    cd web && SHORTLIST_API_URL=http://127.0.0.1:8000 npm run dev

Add `--replay tests/fixtures` to `resolve-ats` and `ingest` to run entirely
offline against recorded-shape fixtures.

Quality gate, all green:

    uv run ruff check packages tests scripts
    uv run mypy packages/shortlist-core/src tests scripts   # strict, 148 files
    uv run pytest -q                                        # 450 tests, 81.7% coverage
    cd web && npx tsc --noEmit && npm run build

## Phase 1, step by step

| Step | State |
|---|---|
| 1 uv workspace, tooling, settings class, Apache licence | done |
| 2 canonical schema, Alembic migrations, database module | done |
| 3 adapter interface plus greenhouse, lever, ashby with fixture tests | done |
| 4 ATS resolver and the company_ats cache | done |
| 5 remaining Tier 1 adapters plus the aggregator adapters | done |
| 6 YC company list resolved through the ATS resolver | done |
| 7 JSON-LD adapter with robots.txt handling and rate limiting | done |
| 8 Gmail auth, inbox adapter, one parser per alert sender | done |
| 9 normalization, dedupe key, agency repost detection | done |
| 10 requirement extraction with caching | done |
| 11 hard filters and the weighted scorer with the explanation builder | done |
| 12 FastAPI read routes | done, not yet deployed to Fly |
| 13 GitHub Actions ingestion cron | done, not yet enabled on a repo |
| 14 dashboard: Today, Pipeline board, Job detail | done, not yet deployed to Vercel |

## Phase 2, step by step

| Step | State |
|---|---|
| 15 master_resume.yaml from the real resume, 30 bullets | done |
| 16 bullet scoring and selection, summary variant, skills reordering | done |
| 17 DOCX template and renderer | done |
| 18 PDF conversion and the pdfplumber validation step | done |
| 19 test_tailoring_never_invents_content across the corpus | done |
| 20 profile.yaml and the answer sheet builder | done |
| 21 cover letters and the approved answer library | done |
| 22 dashboard: resume preview, answer sheet view, tailoring diff | done |

## Phase 3, step by step

| Step | State |
|---|---|
| 23 Playwright persistent context and the ATS detector | done |
| 24 field maps for greenhouse, lever, ashby, workable, smartrecruiters | done, plus recruitee and workday |
| 25 the fill loop, the needs_attention flow, screenshotting | done |
| 26 Workday, with explicit partial completion handling | done |
| 27 Gmail classifier and the application matcher | done |
| 28 state machine, ghosting detection, follow-up drafting | done |
| 29 analytics page, every chart | done |
| 30 alerting: a daily digest and assessment deadlines | done, as an artifact rather than mail |
| 31 README, docs, limitations, backup and export | done |

Built beyond the build order because the spec needed them:

- one click guard every click in the browser package passes through, with no
  parameter, environment variable or setting that turns it off, and six tests
  that check the ways a driver submits without calling click
- detection-only maps for bamboohr, icims and taleo, so those flag the whole
  application rather than half filling it from guessed selectors
- an endpoint and a dashboard button for recording that you submitted something
  yourself, which is the only way an application ever reaches submitted and is
  what anchors every number on the analytics page
- a sample floor on every analytics breakdown, so a rate from five applications
  renders as a count rather than as a percentage

Built beyond the build order because the spec needed them:

- the measured fit loop: render, count the real pages, trim or add back, repeat.
  A line estimate cannot know where a page break lands
- `shortlist check-profile`, which loads both config files with the pipeline's
  own validation and lists every field still missing
- years of experience derived from the role dates in the master resume rather
  than typed, with several roles giving the calendar span rather than the sum
- two import-level guards in CI: nothing in `shortlist/tailor` or
  `shortlist/answers` may import a model client, and no function in either may
  be named for writing text
- a repository-wide sweep for em dashes and en dashes, with no exemption list:
  the few places that legitimately mention one write it as an escape

Built beyond the build order because the spec needed them:

- partial posting enrichment, with a guard that raises if any code path tries to
  fetch LinkedIn, Indeed, Wellfound, Dice, Built In, ZipRecruiter or Glassdoor
- closed detection that separates "the source did not return it" from "the source
  failed" from "the source answered 304" from "the source has nothing to say
  about closure at all"
- the golden set: 30 hand-labeled postings, 80 percent band agreement floor, plus
  an assertion that nothing labeled skip reaches the prepared batch
- `test_no_submit.py`: 23 grep-level assertions that no code path submits a form,
  sends mail, spoofs a browser, rotates a proxy, solves a CAPTCHA, answers a
  demographic question or raises the daily cap

## Not done

Deployment, which is infrastructure rather than code:

1. Deploy the API to Fly with Neon attached, and set the ingest workflow secrets.
2. Deploy the dashboard to Vercel with `SHORTLIST_API_URL` pointing at it.

Two dashboard pages the spec lists are still unbuilt: `/companies` and
`/settings`. The API routes for `/companies` exist and are tested; `/settings`
would write back to the YAML files, which is the one feature here that can
corrupt a config file, so it is worth doing carefully rather than quickly.

Three fields in `config/profile.yaml` are deliberately unset and only Ajay can
set them: his street address and postal code, whether he will need sponsorship
in the future, and his acceptable compensation range. Until they are filled in,
every prepared application lists them under "needs you" and a form that makes
any of them mandatory will stop there. `uv run shortlist check-profile` prints
the list.

`config/approved_answers.yaml` ships with seven questions and no answers, also
deliberately. Nothing in this system writes a paragraph about why he wants a
job.

Nothing in the build order remains.

## Two things to know

**The fixtures were synthesized, not recorded.** The environment this was built
in denies outbound access to every job API host, so no live response could be
captured. `tests/fixtures/README.md` states this and `shortlist record-fixtures`
replaces them for real. Until then the adapter tests prove each adapter parses
its documented contract, not that the contract still matches reality.

**Requirement extraction is what limits tailoring quality right now.** The
vocabulary extractor names domain tags conservatively, so a pricing role can
come back tagged `mlops` and get the platform summary rather than the pricing
one. The selection logic is not the weak link; the tags it is selecting against
are. With `SHORTLIST_ANTHROPIC_API_KEY` set, the model extractor produces richer
domain tags and the variant choice gets sharper without a line of tailoring code
changing.

**Extraction and embeddings are running their fallback paths.** No
`ANTHROPIC_API_KEY` and no reachable HuggingFace, so requirements come from the
vocabulary extractor and embeddings from the hashed lexical encoder. Both are
real implementations, both stamp every row with which produced it, and both
primary paths take over on one environment variable each.

One consequence worth knowing: the vocabulary extractor can only name skills that
are already in `config/skills.yaml`, and the candidate profile covers most of
that file, so `missing_skills` reads empty and the skill gap analytics has
nothing to report. The unknown-term miner fills part of that hole by surfacing
technology-shaped words the vocabulary does not know yet. With the model
extractor running, real gaps appear.
