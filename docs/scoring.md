# Scoring

Two stages. Hard filters first, because they are cheap and they remove most of
the volume. Then a weighted score, 0 to 100, with every component stored so the
dashboard can explain it.

Everything in this document is configuration. `config/filters.yaml` holds the
filters, `config/scoring.yaml` holds the weights and bands, `config/candidate.yaml`
holds the model of your experience that the score compares against.

---

## Hard filters

Every rule logs its verdict with a reason, and the verdict is stored on the
posting row. Nothing disappears silently: "why did this never reach me" is one
query, and the job detail page shows the rule and the reason.

| Rule | Action | Fires when |
|---|---|---|
| `requires_clearance` | reject | the description states a security clearance requirement |
| `requires_citizenship` | reject | US citizenship or permanent residency is required |
| `seniority_out_of_band` | reject | seniority reads as principal, director, manager or VP |
| `experience_ceiling` | reject | it asks for more than 8 years |
| `onsite_outside_commute` | reject | non-remote and outside the NYC metro commute set |
| `posting_too_old` | reject | posted more than 45 days ago |
| `disqualifying_red_flag` | reject | unpaid, commission only, pay to apply |
| `employment_type_intern` | reject | internship |
| `non_target_role` | reject | the role head is not an engineering title |
| `will_not_sponsor` | **flag** | the posting states it will not sponsor |
| `agency_repost` | **flag** | a staffing firm posted someone else's requisition |

Set `enabled: false` on a rule to turn it off without deleting it, so the record
of what you tried stays readable.

### Three rules that need their reasoning stated

**`onsite_outside_commute` never rejects on an unparsed location.** If the
location string did not parse into a city, a state or a country, the rule does
not fire. An unparsed location is a gap in the parser, and losing a good role to
a parser gap is the expensive mistake here. The one exception is a posting with a
non-US country and no remote arrangement: the country alone settles it.

**`will_not_sponsor` flags rather than rejects, deliberately.** This is the rule
to tune once you have decided how you want to handle the future sponsorship
question. The dashboard shows the count of flagged roles so the cost of the
setting stays visible rather than becoming invisible attrition. To make it a
rejection, change `action: flag` to `action: reject`.

**`non_target_role` matches the role head, not the whole title.** "Enterprise
Account Executive, AI Platform" is a sales job and its head says so. "Machine
Learning Engineer, Marketing Science" is an engineering job whose domain happens
to be marketing. Matching the whole title would throw the second one away.

---

## The weighted score

| Weight | Component | What it measures |
|---|---|---|
| 25 | `title_match` | the canonical role, from the taxonomy in `normalize/title.py` |
| 30 | `skill_coverage` | matched required skills over total required skills |
| 20 | `semantic_fit` | resume similarity, rescaled against the observed distribution |
| 10 | `seniority_fit` | required years against yours, as a curve |
| 10 | `domain_bonus` | pricing, forecasting, recsys, platform, MLOps, LLM evaluation |
| 5 | `company_signal` | salary posted, description written by an engineer, on the watchlist |

The weights must sum to 100. The loader refuses to start otherwise, because the
band thresholds are expressed on a 0 to 100 scale and would quietly stop meaning
what they say.

### title_match

Full marks for ML Engineer, MLOps Engineer, ML Platform Engineer and Applied ML
Engineer. Partial for Applied Scientist and production-leaning Data Scientist.
Research Scientist roles gated on a doctorate take a penalty, and so do pure
Data Analyst titles. Add a role by adding a pattern to `_ROLE_PATTERNS` and a
score to `title_scores`.

Ordering matters in that pattern list: the first match wins, so the specific
patterns come before the general ones. Applied Scientist sits before Applied ML
Engineer for exactly this reason.

### skill_coverage

The most actionable number in the system, which is why the unmatched list is
stored rather than only the ratio. A posting scoring 62 because it wants Ray and
Kubeflow tells you something that a 62 on its own does not.

Preferred skills count at 0.35 of a required one. Coverage is computed over the
first 15 required skills by order of appearance, because a posting listing thirty
required skills is not asking for thirty, it is publishing a wish list.

Below three extracted required skills the component falls back to a neutral 0.55
rather than reporting 0 or 100 from a sample of two.

**One trap worth knowing about.** The scorer compares canonical skill ids; an
extractor emits whatever the description called the skill. `normalize_requirements`
sits between them. If that step is ever skipped, coverage reads zero on every
posting, thirty points of a hundred go missing, and nothing errors. There is a
test named for this.

### semantic_fit

Cosine similarity between the posting's embedding and the embedding of
`semantic_profile` in `config/candidate.yaml`.

The raw number is not used. Cosine against a single resume sits in a narrow band
whose position depends entirely on which encoder produced it, so a raw value
would make this component nearly constant and would need retuning every time the
encoder changed. What is scored is the **percentile within the observed
distribution**: where this posting sits against everything the system has seen.

On a cold start there is no stored distribution, so the run's own postings become
the distribution. Ranking a posting against the other postings in the same run is
weaker than ranking it against everything ever seen, and far better than an
absolute constant.

Keep `semantic_profile` short. An embedding of a full two page resume is
dominated by boilerplate and stops discriminating between postings.

### seniority_fit

A curve, not a cliff. Six years against four is a penalty worth 0.18 per year
over; a posting asking for six is still worth seeing. Asking for fewer years than
you have costs less, 0.10 per year under. When no years are stated, the seniority
word in the title is scored directly.

### domain_bonus

The best domain carries the component, and a second relevant domain adds a third
of its value. They are not summed: a posting tagged with six weak domains would
otherwise beat one squarely in the target area.

### company_signal

Five points, split across salary being posted, the description reading as though
an engineer wrote it (counted by how many of a list of signals appear: "our
stack", "postmortem", "p99", "model registry", and so on), the company being on
your watchlist, and the description being substantial.

---

## Bands

| Band | Score | What it triggers |
|---|---|---|
| Tier A | 80 to 100 | full tailoring, custom cover letter, company research note, careful review |
| Tier B | 65 to 79 | standard tailoring, template letter, batch review |
| Tier C | 50 to 64 | watchlist only, nothing prepared |
| Archive | below 50 | stored, not surfaced |

Two things override the band:

**A posting that is still a snippet after enrichment is capped at tier C**,
whatever it scored. Preparing an application from a two line summary produces a
worse application than not preparing one, and the band reason says so on the
card.

**An agency repost never reaches the prepared batch**, because the query that
builds the batch excludes it. The flag is what does that work, which is why it is
a flag rather than a rejection: the posting is still stored, still scored, and
still visible when you ask for it.

---

## Tuning it

The weights are a starting position, not a result. Nothing here was fitted
against a benchmark, because there is no benchmark for one person's job search.

The golden set in `tests/golden/scorer_golden_set.yaml` is the only real check.
Thirty postings, each labeled `apply`, `maybe` or `skip` by hand, with the test
asserting that the bands agree at least 80 percent of the time and that nothing
labeled `skip` reaches the prepared batch.

**Rebuild it monthly.** Label from the postings the system actually surfaced that
month, not from memory. A golden set that stops being rebuilt stops meaning
anything within about six weeks, because what you are willing to apply to in
month three is not what you were willing to apply to in month one.

After any weight change:

```bash
uv run pytest tests/test_scoring.py -q
```

Two assertions matter more than the agreement percentage:

- **no `skip` reaches the prepared batch.** A false positive costs an
  application, which is the expensive direction.
- **every `apply` outscores every `skip`.** Rank order matters more than the
  absolute numbers. Bands can be retuned in an afternoon; an ordering that puts
  a sales role above a pricing role means a component is measuring the wrong
  thing.

---

## Reading a score on the dashboard

The job detail page renders each component as a horizontal bar with its points
against its weight, and hovering gives the detail line the scorer stored. Those
detail lines are the part worth reading. "12 of 12 required skills matched",
"asks for 6 years against 4", "resume similarity 0.24, 88% of 33 postings in
this run" tell you what to do about a number; the number alone does not.
