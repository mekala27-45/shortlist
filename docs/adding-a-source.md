# Adding a source

Every adapter implements the same interface: `fetch() -> AdapterResult`, with its
own rate limit, its own retry policy, and its own test against a recorded
fixture. When a source changes its shape, exactly one adapter breaks and the test
tells you which.

That is the whole design goal. Keep it.

---

## Which kind of source is it

| Kind | Base class | Example |
|---|---|---|
| One endpoint, one request | `Adapter` | RemoteOK, Arbeitnow |
| Many boards or queries under one source | `MultiTargetAdapter` | every ATS, Adzuna |
| A direct ATS with a board token per employer | `AtsAdapter` | Greenhouse, Lever |
| An alert email sender | `EmailParser` | LinkedIn, Dice |

If the source is a job board you would otherwise scrape, stop. Check whether it
sends alert emails: that is a parser, not an adapter, and it is a tenth of the
work and none of the risk.

---

## A new API adapter

```python
class ExampleAdapter(MultiTargetAdapter):
    name = "example"
    source_tier = SourceTier.AGGREGATOR
    rate_limit = RateLimitPolicy(min_interval_seconds=1.5, max_concurrency=1)

    def targets(self) -> Sequence[str]:
        return ("machine learning engineer", "mlops engineer")

    def disabled_reason(self) -> str | None:
        if not self.settings.example_api_key:
            return "SHORTLIST_EXAMPLE_API_KEY is not set"
        return None

    async def collect_target(self, client: HttpClient, target: str) -> list[RawPosting]:
        payload = await client.get_json(BASE_URL, params={"q": target})
        ...
        return [self.safe_build(target=target, company=..., title=..., apply_url=...)]
```

Five things the framework gives you, and one it expects back.

**`self.safe_build`** constructs a `RawPosting` with this adapter's provenance
filled in, and records and skips one that fails validation. A single malformed
record in a payload of four hundred should cost that record, not the other three
hundred and ninety nine.

**`self.record_error`** puts a failure on the result instead of raising. Forty
sources means forty chances to take down a cron job.

**`disabled_reason`** is how a source with no credentials reports itself. Return
a string naming the environment variable. Do not return zero postings: zero
postings and "no API key" look identical on a dashboard and mean completely
different things.

**Rate limiting and retries** come from the class attributes. Pick the interval
from what the source actually allows, not from what you can get away with.

**The one thing the framework expects back** is honesty about what you saw. If a
target could not be fetched for a transport reason, `MultiTargetAdapter` already
calls `mark_partial_enumeration` for you. If you override `collect` yourself, you
have to do it: a run that learned nothing must not be allowed to close a
requisition. See the next section.

### Whether your source can close a posting

Two class attributes decide this, and getting them wrong is the most expensive
mistake available here.

```python
enumerates_full_listing = True   # default
```

True for an ATS board or an aggregator feed: what it does not return this run is
gone, and that is evidence a posting closed.

False for an event stream. Parsed alert emails and a monthly forum thread are
observed once and never mentioned again; treating their silence as a closure
would close every posting they ever produced, two runs after they produced it.
`email_alerts` and `hn_hiring` both set it false.

Separately, `AdapterResult.enumerated_fully` goes false for a single run when a
target could not be observed: a 304 with no body, a timeout, a robots refusal.
The closer takes the intersection: succeeded, enumerates a listing, and actually
enumerated it this run.

The distinction that matters: **a 404 is information** (the board was taken down,
its postings with it) and **a timeout is not** (nothing was learned).

---

## The fixture

One per adapter, in `tests/fixtures/<adapter>/`, routed in
`tests/fixtures/routes.yaml` at the real URL the adapter requests:

```yaml
  - pattern: "^https://api\\.example\\.com/jobs(\\?|$)"
    file: example/search.json
  - pattern: "^https://api\\.example\\.com/"
    status: 404
```

First match wins, so the specific route comes before the catch-all that answers
404. That ordering is what lets a fixture exercise the path an adapter takes when
a target does not exist.

Anchor the specific pattern with `(\?|$)`. Without it, a route for
`/postings/scale` also matches `/postings/scaleai`, and you will spend an
afternoon wondering why the resolver picked the wrong slug.

Record the fixture for real the first time you have network access:

```bash
uv run shortlist record-fixtures --adapter example --target "machine learning engineer"
```

Until you do, read `tests/fixtures/README.md`: the checked-in set was synthesized
to each API's published schema, not captured from a live call, and it proves the
adapter parses its contract rather than that the contract still matches reality.

---

## The test

```python
async def test_example_parses_its_payload(settings, transport) -> None:
    result = await ExampleAdapter(settings=settings, transport=transport).fetch()
    assert len(result.postings) == 3
    posting = result.postings[0]
    assert posting.company == "Example"
    assert posting.posted_at is not None
    assert "Python" in posting.description_raw


async def test_example_disables_itself_without_credentials(settings) -> None:
    result = await ExampleAdapter(settings=settings).fetch()
    assert "SHORTLIST_EXAMPLE_API_KEY" in (result.disabled_reason or "")
```

Assert the things that break quietly: that a date parsed, that the description
includes the section where requirements live, that an absent target is an absence
and not a failure. Asserting the count alone passes on a payload whose every
field became `None`.

---

## Wiring it in

1. Export it from `shortlist/adapters/aggregators/__init__.py`.
2. Add it to `AGGREGATOR_ADAPTERS`.
3. Add it to `IngestionPipeline.build_adapters`.
4. If it needs a credential, add the field to `Settings` and the variable to
   `.env.example`. If it needs two, add a `model_validator` that rejects one
   without the other: a half-configured credential fails at request time on every
   run forever.

---

## A new alert email parser

Five of the seven existing parsers share `StackedListParser` and differ only by a
config block. Try that first:

```python
class ExampleAlertParser(StackedListParser):
    config = ListParserConfig(
        name="example",
        sender_domains=("example.com", "mail.example.com"),
        listing_hosts=("example.com",),
        job_path=re.compile(r"/jobs/(\d+)", re.IGNORECASE),
        id_param=re.compile(r"/jobs/(\d+)", re.IGNORECASE),
        extra_skip=frozenset({"quick apply"}),
    )
```

`listing_hosts` is not decoration. `LISTING_HOSTS` is built from every parser's
declaration, and the enrichment guard refuses to fetch any host in it. Declaring
a host here is what makes the no-scraping rule true in code for that site, and a
test asserts the guard covers every host every parser emits.

Then register it in `default_parsers()`, save a real message as
`tests/fixtures/gmail/example_alert.html`, add a row to the `CASES` table in
`tests/test_adapters_email.py`, and add the sender to the Gmail filter in
[setting-up-alerts.md](setting-up-alerts.md).

If the layout is not the stacked one, write a parser against `EmailParser`
directly. Look at `linkedin.py` first: it walks up to the containing table cell
and reads the lines under the title rather than following a fixed selector path,
which survives template revisions that a selector does not.

---

## A source that is a company list rather than a posting list

Y Combinator is the worked example. It returns no postings at all: it produces
target companies, which the ATS resolver turns into board tokens, which Tier 1
then pulls.

That is better data than scraping the list site would give, because the roles
come back through the employer's own ATS with the full description attached.

`YCombinatorCompanyAdapter` is deliberately **not** an `Adapter`. It contributes
nothing to the posting count and everything to the target list, and giving it the
same interface would make every count in the run report wrong. Copy that shape
for any other startup ecosystem: a company list, resolved to ATS boards.

---

## Before you open the pull request

```bash
uv run ruff check packages tests
uv run mypy packages/shortlist-core/src tests
uv run pytest -q
```

And read the run report from a real run. An adapter that returns zero postings
without an error is the failure mode to look for, and the report is where it
shows up.
