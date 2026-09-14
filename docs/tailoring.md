# Tailoring

How a posting becomes a resume, what the engine is and is not allowed to do,
and how to tune it.

## The one rule

The tailoring engine selects, orders and formats sentences that already exist in
`config/master_resume.yaml`. It does not write any. Not a rephrasing, not a
"stronger" version of a bullet, not a summary blended from two variants. If a
claim is not in that file, it cannot appear on a resume this system produces.

This is enforced four ways, deliberately overlapping:

1. **The renderer records what it writes.** Every paragraph it emits goes into a
   `RenderManifest` with the master field it came from. Four section headings
   are the only strings it may write that came from nowhere else, and they are a
   frozen constant.
2. **The finished PDF is compared to that manifest, character for character.**
   `stream_mismatch` reads the text back out of the generated PDF, reflows it
   into one continuous string, and diffs it against what the renderer said it
   wrote. Identical streams mean nothing was invented, nothing was dropped, and
   nothing moved.
3. **The finished PDF is compared to the master file, independently.**
   `invented_sentences` ignores the manifest entirely and checks every sentence
   in the document against the sentence set built from the YAML. A renderer that
   composed a sentence and then recorded it in its own manifest passes check 2
   and fails this one.
4. **Nothing in the tailoring path can call a model.** `test_no_submit.py`
   walks the imports of `shortlist/tailor` and `shortlist/answers` and fails if
   any of them reach an LLM client. Requirement extraction uses a model, and
   that is fine: it reads someone else's text. Tailoring produces text that goes
   out under your name on a document carrying a personal attestation.

`test_tailoring_never_invents_content` runs checks 2 and 3 across every posting
in the test corpus, which is the thirty hand labeled golden postings plus every
posting the recorded fixtures carry. A companion test mutates a bullet the way a
"rephrase for the job" feature would and asserts the guard fires.

If you ever want that feature, the honest way to get it is to write the new
bullet into `master_resume.yaml` yourself. That is not a workaround, it is the
design: the file is where your claims live, and a claim you have not read is a
claim you cannot defend in an interview.

## The master file

`config/master_resume.yaml` holds more than fits on two pages, on purpose. Right
now it holds 30 bullets and the per-role caps allow 23, so 7 are in reserve for
a posting that asks for them.

```yaml
experience:
  - id: walmart
    company: Walmart
    role: AI/ML Engineer
    start: 2024-11
    end: null              # null means still there
    min_bullets: 4         # never trimmed below this, whatever the page budget
    max_bullets: 7         # never more than this, whatever the posting says
    locked_bullets: [wmt-platform]
    bullets:
      - id: wmt-platform   # permanent. Provenance and the diff key on it.
        priority: 1        # 1 always, 2 usually, 3 reserve
        tags: [mlops, platform, databricks, delta_lake, mlflow, terraform]
        text: >-
          Built and operate the ML platform ...
```

Four rules the loader enforces rather than trusts:

- **Tags must exist.** Every tag has to be a canonical skill id from
  `config/skills.yaml`, a domain tag from the `domain_bonus` block of
  `config/scoring.yaml`, or one of the structural tags in `tailor/master.py`.
  A typo'd tag does not raise at match time, it silently never matches, and a
  bullet that never matches has quietly left your resume.
- **Bullet ids are unique across the whole file.** The tailoring diff, the
  provenance record and the stored selection all key on them.
- **A locked bullet must exist in the role that locks it**, and a role cannot
  lock more bullets than its cap allows, because a lock the cap cannot honour
  would drop something without saying so.
- **No em dashes, en dashes or typographic quotes.** The rendered PDF, the text
  extracted back out of it and this file all have to agree character for
  character, and a smart quote breaks that for a reason nobody will find
  quickly.

Exactly one summary variant is marked `default: true`. It is what a posting with
no matching tags falls back to, and there is always such a posting.

## Selection, step by step

1. **Build the signal.** The posting's normalized `required_skills`,
   `preferred_skills`, `domain_tags` and `tech_stack`. These are canonical skill
   ids by this point, not the spellings the description used.
2. **Score every bullet.** Weighted tag overlap, then a priority adjustment:

   ```
   score = match * PRIORITY_WEIGHT[priority] + PRIORITY_FLOOR[priority]

   required skill match   1.0     priority 1   weight 1.00   floor 1.2
   domain tag match       0.8     priority 2   weight 0.85   floor 0.6
   preferred skill match  0.6     priority 3   weight 0.70   floor 0.0
   tech stack match       0.4
   ```

   The floor is why a posting whose extraction came back thin still produces a
   sensible resume: with no matches at all, the ordering falls back to the
   priority you assigned, which is the resume you would have written by hand.
3. **Pick one summary variant.** Highest tag overlap, never a blend, because a
   blend is new prose.
4. **Fill each role.** Locked bullets first, then by score, up to the role's
   cap. Then restore file order among the survivors: ranking decides membership,
   the file decides sequence. A resume ordered by match score reads like a
   machine wrote it, because the best bullet for a keyword is rarely the one a
   person would open with.
5. **Reorder skills.** Groups by total match, items within a group by match.
   Nothing added, nothing removed.
6. **Fit to the page.** Covered below.

## The page budget

The line estimate in `select.py` is a heuristic and it is occasionally wrong,
because a character count cannot know where a page break will land. So it is
only the starting point:

```
render  ->  convert  ->  count the real pages  ->  adjust  ->  render again
```

The first render starts from everything the per-role caps allow, which for this
master file already fits two pages, so the common case is one render and one
LibreOffice call. If the finished PDF runs long, the weakest unlocked bullet
comes off and it renders again. If it came in with a third of a page empty and
there is something to add back, the budget rises and it renders again. The loop
is bounded at five attempts and every attempt is recorded in the tailoring diff.

Two things it will not do. It will not trim a role below its `min_bullets`, so a
posting that matches nothing in a role cannot empty it out. And it will not
quietly settle for three pages when you asked for two: if it cannot reach the
budget it raises, and the message names the file and the field to change.

Page two is meant to have room on it. Roughly a third of it is open by design,
which is an editorial decision expressed through the per-role caps rather than
something the fit loop chases.

## Validation

Every generated PDF is read back before it is treated as an artifact:

- **Selectable text.** A PDF with no text layer is invisible to every ATS. The
  check is blunt: extracted characters greater than zero.
- **Every selected bullet present, in order.** Walked forwards through the
  document once, with a cursor, so two bullets that share an opening sentence
  cannot both resolve to the same position.
- **Every figure intact.** `$5.5M`, `4.6%`, `200,000`, `50TB+`. Compared with
  separators removed, because a converter is entitled to render a thin space
  inside a thousands group.
- **Page count within budget.**
- **Nothing invented**, both ways described at the top of this file.

A resume that fails any of these is not written as a finished artifact. The
posting is skipped, the reason is recorded in the batch report, and the rest of
the batch continues.

## ATS-safe rendering

The template is single column with no tables holding layout, no text boxes, no
images, no content in headers or footers, real bullet characters, plain bold
section headings, and dates spelled out as "November 2024 to Present" rather
than as a numeric format that needs a locale to read.

Two details that look cosmetic and are not:

- **Hyphenation is off.** A word broken across a line comes back out of the PDF
  with a hyphen in it and stops matching the master file, which would fail the
  no-invention check for a typesetting reason.
- **Nothing is justified.** Justification stretches the inter-word spaces and a
  text extractor reports those stretched gaps as multiple spaces.

The font is Calibri, which Word has natively and LibreOffice substitutes with
the metric-compatible Carlito, so the page count is the same whether the PDF is
produced on your machine or in CI.

## Keyword coverage

Two numbers, and the second is the one worth watching.

**Document coverage** is the share of the posting's named skills that appear
anywhere in the resume. It sits near 1.0 on almost every posting whether
tailoring happened or not, because the skills section lists everything you have
and is always rendered in full. It is reported because it is the number an ATS
keyword filter actually sees.

**Body coverage** is the same measure over the summary and the selected bullets
only. That is the part a human reads and the part tailoring changes, and it is
the number that moves. On the current corpus it moves by roughly five points.

Both are computed against the same controlled vocabulary the scorer uses, so a
posting asking for "Torch" and a resume saying "PyTorch" count as a match here
exactly as they do there.

The point of storing both is the scatter on the analytics page in Phase 3:
coverage against response rate. That is what answers whether tailoring is doing
anything, and the honest answer might be no.

## Tuning

Read the tailoring diff on a few applications. It is on the job detail page and
in `tailoring_diff.json` next to each resume, and it shows every bullet that was
kept or dropped with the reason.

- **A bullet you expected and did not get:** its tags do not overlap what the
  posting asked for. Add the tag, or raise its priority.
- **A bullet you keep having to explain away:** lower its priority to 3 and it
  becomes reserve material.
- **The wrong summary variant:** compare the variant scores in the diff. The
  fix is usually a tag on the variant rather than a change to the text.
- **"Asked for and not on the resume" keeps naming the same thing:** that is
  the career signal rather than the application signal. The place to act is the
  master file, or a weekend, rather than this application.

Run `uv run shortlist check-profile` after any edit. It loads both files with
the same validation the pipeline uses, so a tag typo shows up there rather than
in the middle of a batch.
