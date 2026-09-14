# The answer sheet

Every field an application form keeps asking for, answered once in
`config/profile.yaml`, matched back to whatever wording a particular form used.

Filling this file in properly is the highest leverage hour in the whole system.
A prepared application is only fast to review when the twenty small fields are
already right, and it is the same twenty fields on almost every form.

## The rule

Never guess at a field.

A blank costs you thirty seconds during review. A plausible wrong answer sits on
a document carrying a personal attestation and nobody catches it until it
matters. So every answer carries a source, anything the matcher is not confident
about comes back as needing attention rather than as a value, and the fill
driver in Phase 3 leaves those fields alone and outlines them in red.

That shows up in four places:

- A question the pattern table does not cover is left alone.
- A question that two fields describe about equally well is left alone, because
  "what is your email address" reads as both an email field and an address
  field and a matcher that picks one confidently will eventually put a street
  address in a work authorization box.
- A years-of-experience question about a skill with no role behind it gets no
  number.
- A field with no value in `profile.yaml` is reported, with a note saying what
  to write and where.

## Demographic questions

Every one of them is answered "I do not wish to answer".

Self identification is voluntary, and it is yours to give. There is no setting
in `config/profile.yaml` that changes this: the loader rejects any value in the
`eeo` block other than the refusal, and the error tells you where the override
file lives.

To answer one deliberately, create `config/eeo_override.yaml`, which is
gitignored and never committed:

```yaml
overrides:
  - field: veteran_status
    answer: "I am not a protected veteran"
    acknowledged: true
```

`acknowledged: true` is required. An entry without it is ignored and logged,
because a half written override file must not start answering these on your
behalf. Each field is named separately; there is no "answer all of them" switch.

Detection runs before anything else and never through the fuzzy matcher. A
question carrying "gender", "race", "ethnicity", "veteran", "disability",
"pronouns" or a self-identification phrase is demographic, full stop. Over
detection is the safe direction: a question wrongly treated as demographic gets
left for you, which is the same outcome as any other unmatched field.

## Years of experience

Derived, not typed.

A form asking how many years of Kubernetes you have is asking for a number that
goes on a document you personally attest to. So it is computed from the role
dates in `config/master_resume.yaml`:

```yaml
experience_years:
  kubernetes: {from_role: walmart}
  spark:      {from_role: [tech-mahindra, walmart]}
  python:     {from_role: [contract-evaluation, tech-mahindra, walmart]}
  something:  {years: 3}        # explicit override where the derived one is wrong
```

Several roles give the calendar span from the earliest start to the latest end,
not the sum of the durations. The contract evaluation work runs alongside the
full time roles, and adding those months together would produce more years of
Python than you have been working, which is exactly the number a recruiter
checks against the dates on the resume attached to the same application.

Rounded to the nearest year rather than truncated: three years and ten months of
Python is four years of Python, and entering three understates the resume.

A skill not listed here has no answer. The form field comes back flagged. That
is the correct behaviour and it is worth the twenty seconds.

## What is deliberately unset

Three fields ship as `null` and the system will keep telling you about them
until you decide:

- **`personal.address_line1` and `personal.postal_code`.** Forms ask for a
  street address more often than you would expect, and this system will not put
  an address it was not given on a document you are signing.
- **`authorization.requires_sponsorship_future`.** "Will you now or in the
  future require sponsorship" has a different right answer depending on your
  status and on how a particular employer reads the question. It is not a field
  to leave to a default.
- **`compensation.acceptable_range`.** While it is null the system defers on
  every salary question using `deferral_text`, which is a real answer to an
  optional field and not to a mandatory one. Set a range before you apply
  somewhere that requires a number.

`uv run shortlist check-profile` lists all of them.

## How matching works

A form question arrives as a short, ambiguous string written by someone in a
hurry. The matcher runs four passes in order:

1. **Demographic detection.** Keyword based, never similarity.
2. **Years of experience.** Recognised by shape, then the skill is identified
   through the controlled vocabulary.
3. **Explicit disambiguation rules.** A small set of questions whose meaning
   turns on one phrase. "Now or in the future require sponsorship" is a
   different field from "do you require sponsorship", and no similarity score
   can know that.
4. **The pattern table.** Every field lists the phrasings a form uses for it.

The pattern pass has two rules that exist because the obvious implementation got
them wrong:

- **Short patterns are matched whole against whole.** "state" is a form label,
  not a phrase, and substring similarity scores a perfect match for it inside
  "are you legally authorized to work in the United States".
- **Short questions are matched the same way, whatever the pattern length.**
  Token overlap scores 100 for a one word question against any pattern
  containing that word, which is how the bare label "State" came to match the
  work authorization question from the other direction.

Then a confidence floor of 82, and an ambiguity check: if two different fields
score within three points of each other, the question is left for you.

If a real question is missing, add its phrasing to `FIELD_PATTERNS` in
`shortlist/answers/sheet.py` rather than lowering the threshold.

## The approved answer library

`config/approved_answers.yaml` holds the open questions: why this company, why
this role, describe a challenging project.

It ships with the questions and no answers, and that is deliberate. Nothing in
this system writes these for you. A generated paragraph about why you want to
work somewhere is the one part of an application that is obvious to the reader
and wrong, and it is the part that is actually yours.

Write each one once, set `approved: true`, and every application after that
reuses your text verbatim. Not regenerated with small variations, which would
make your applications inconsistent with each other and quietly put words you
did not approve back into circulation.

Matching is stricter here than for short fields, at 88, because pasting the
wrong paragraph into the wrong box is an application someone stops reading. When
a phrasing misses, add it to that entry's `question_shapes`.

Until an entry is written, every prepared application lists the question, which
is the point: it keeps asking until you have done it once.

## Cover letters

Assembled, not written. A letter is built from blocks you wrote in the
`letter_blocks` section of `config/master_resume.yaml`, bullets you wrote in the
same file, and facts quoted out of the posting. Every line records which of
those it came from, and `letter_invented_sentences` checks the finished letter
against the master file the same way the resume is checked.

That constraint shows. These letters are plain: which role, why the stack
overlaps, which two systems are relevant, and that you would like to talk. They
do not perform enthusiasm. The alternative produces better looking letters and
puts sentences you did not write under your name.

Every letter is flagged for review. Tier A letters are flagged for careful
review, which means something different: those are the applications worth a
paragraph of your own writing, and the system's job there is to get the
scaffolding out of the way rather than to pretend the job is done.

The blocks shipped in the master file are a starting draft. Edit them into your
own voice; they are the only sentences a letter can contain.
