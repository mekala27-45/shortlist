# Build status

Stopped mid Phase 1 on 14 September 2026. Everything below is current as of that
stop. Nothing here is a stub: every module listed as done is implemented, runs,
and has tests.

## What runs today

    uv sync
    uv run alembic upgrade head
    uv run shortlist seed
    uv run shortlist resolve-ats --replay tests/fixtures
    uv run shortlist ingest --replay tests/fixtures --json-report var/runs/run.json
    uv run shortlist serve                      # then http://127.0.0.1:8000/docs
    uv run pytest -q                            # 124 passing
    uv run ruff check packages scripts          # clean

Drop `--replay tests/fixtures` once the host has outbound access to the job APIs
and the same commands hit the real endpoints.

## Done

| Build order step | State |
|---|---|
| 1 uv workspace, tooling, settings class, Apache licence | done |
| 2 canonical schema, Alembic migration, database module | done |
| 3 adapter interface, greenhouse, lever, ashby with fixture tests | done |
| 4 ATS resolver and the company_ats cache | done |
| 5 remaining Tier 1 adapters plus the aggregator adapters | done |
| 6 YC company list resolved through the ATS resolver | done |
| 7 JSON-LD adapter with robots.txt handling and rate limiting | done |
| 8 Gmail auth, inbox adapter, one parser per alert sender | done |
| 9 normalization, dedupe key, agency repost detection | done |
| 10 requirement extraction with caching | done |
| 11 hard filters and the weighted scorer with the explanation builder | done |
| 12 FastAPI read routes | done, not yet deployed |
| 13 GitHub Actions ingestion cron | NOT STARTED |
| 14 dashboard: Today, Pipeline board, Job detail | NOT STARTED |

Beyond the build order, also done because the spec needed them:

- partial posting enrichment (`pipeline/enrich.py`), with a guard that raises if
  anything ever tries to fetch LinkedIn, Indeed, Wellfound, Dice, Built In,
  ZipRecruiter or Glassdoor
- closed detection that distinguishes "the source did not return it" from "the
  source failed" from "the source answered 304"
- the golden set (`tests/golden/scorer_golden_set.yaml`), 30 hand labeled
  postings, asserted at an 80 percent band agreement floor

## Next, in order

1. `.github/workflows/ingest.yml`, cron every four hours, plus a CI workflow
   running ruff, mypy and pytest with the coverage floor.
2. The `test_no_submit.py` grep level test. Not yet written. It belongs in CI
   before any Phase 3 code exists, not after.
3. `tests/test_pipeline.py`, the end to end run against a live Postgres.
4. `tests/test_api.py` against the FastAPI app.
5. mypy strict over the package. Not yet run; expect work.
6. Next.js dashboard: Today, Pipeline board, Job detail. Deployed to Vercel.
7. Docs: README with the limitations section high up,
   `docs/setting-up-alerts.md` with the exact alert configuration per site,
   `docs/adding-a-source.md`, `docs/ats-notes.md`, `docs/scoring.md`.
8. Deployment: Fly for the API, Neon attached.

## Two things to know before picking this up

**The fixtures are synthesized, not recorded.** The environment this was built
in denies outbound access to every job API host at the egress proxy, so no live
response could be captured. `tests/fixtures/README.md` states this and
`shortlist record-fixtures` re-records them for real. Until that is run, the
adapter tests prove the adapters parse the documented contract, not that the
contract still matches reality.

**Extraction and embeddings are running their fallback paths.** No
`ANTHROPIC_API_KEY` and no reachable HuggingFace, so requirement extraction uses
the vocabulary extractor and embeddings use the hashed lexical encoder. Both are
real implementations and both stamp every row with which produced it. Set
`SHORTLIST_ANTHROPIC_API_KEY` and install the `embeddings` extra and the primary
paths take over with no other change.
