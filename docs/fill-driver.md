# The fill driver

It fills the form, screenshots it, and stops. Submission is a human click, every
time, and there is no configuration that changes that.

## How stopping is enforced

Not by a rule in a comment. Every click in the `shortlist.browser` package goes
through one function:

```python
async def safe_click(locator, *, what="control"):
    control = await describe(locator)      # read every attribute the guard needs
    assert_not_submit(control, ...)        # refuse, or fall through
    await locator.click()
```

`assert_not_submit` refuses a control that matches any of:

- a `type` or `role` attribute of `submit`
- a label, accessible name or value reading submit, apply now, send
  application, complete application, confirm and submit, and the rest of the
  list in `guard.py`
- an id, name or class containing submit, apply-now or send-application

It raises rather than returning false, because a code path that reached it
should not exist and should fail the run loudly.

The guard takes no parameter that turns it off. There is no `force`, no `allow`,
no environment variable. A test asserts that: it walks the AST of `guard.py` and
fails if any function grows an argument whose name suggests an override. A guard
with an override is a guard that gets overridden at 1am by someone who means to
put it back.

Four more tests in `test_no_submit.py` cover the ways a driver submits without
calling click:

- a bare `.click()` anywhere in the package that did not go through `safe_click`
- pressing Enter in a form, which submits it on most forms
- `form.submit()` or `requestSubmit()` from injected script
- the browser being launched headless on the real path, where nobody would see
  it happen

And `tests/fixtures/ats_forms/workday.html` sets a marker on the body if its
submit button ever fires, so one test asserts from the page rather than from the
driver's own report that it was never pressed.

## Consent and attestation

Never ticked. "I certify that the information provided is true and complete to
the best of my knowledge" is a statement you make personally, and a checkbox
agreeing to a privacy policy is a decision. Both are left alone, outlined, and
listed.

The guard reads the label text that wraps the checkbox rather than the input
itself, because a checkbox carries no text of its own and a guard reading only
the input sees something unremarkable.

## Demographic questions

Answered with the decline option the form offers, and nothing else.

Selecting "I do not wish to answer" is not the same as answering: it is the
option the form provides for declining, and leaving four required selects empty
stalls the form without protecting anything. When no decline option exists, the
field is left blank and listed.

The wording varies, so the driver matches several: "Decline To Self Identify",
"I don't wish to answer", "I do not wish to answer", "Prefer not to say".
`config/ats_maps/*.yaml` carries the list per vendor.

## What gets filled, and what does not

Three passes, in this order:

1. **The vendor field map.** `config/ats_maps/{vendor}.yaml` maps semantic names
   to selectors with fallbacks, tried in order. Selectors live in YAML rather
   than in code because they are the part of this system most certain to be
   wrong tomorrow, and the fix should be a one line edit by someone with
   devtools open.
2. **Custom questions.** Every remaining visible, empty input, matched to the
   answer sheet by its label text, then to the approved answer library.
3. **The end of the form.** The submit control is located, scrolled into view,
   and left alone, so the screenshot shows you where it is and that nothing
   pressed it.

Anything not confidently matched is left empty, outlined in red on the live page
and in the screenshot, and listed in the run record with a reason in plain
language. A blank costs you ten seconds. A confident wrong answer sits on a
document carrying a personal attestation.

The resume goes last on every vendor except Workday, where it goes first,
because Workday's resume parser rewrites fields typed before the upload.

## When it stops

| It sees | It does |
|---|---|
| A CAPTCHA or bot check | stops, screenshots, flags. Nothing here solves one. |
| A login wall | stops. It never creates an account and never types a password. |
| A verification code prompt | stops. That one is yours. |
| An ATS it does not recognise | stops. The answer sheet is on the dashboard; fill it in by hand. |
| A recognised ATS with no field map | stops. Nothing half guessed. |
| A form that rendered nothing fillable | stops, and says it is probably in an iframe. |

None of these fail the batch. The next application opens.

## Workday

Budget for roughly a third of Workday applications needing manual completion.
That is a property of Workday, not a bug here, and there are three reasons:

**An account per employer tenant.** There is no guest apply. A tenant you have
not signed into stops the driver at the first screen with a note saying so.

**A wizard.** Fields on step three do not exist while step one is on screen, so
filling and advancing interleave. On the last step the Next control and the
Submit control are the same element with a different label, which is the single
most dangerous element in this system. The driver reads that label before every
advance and refuses when it says Submit; the shared click guard reads it again.
Two checks for one action.

**A resume parser that overwrites.** Fields typed before the upload get replaced
by whatever it read out of the PDF, which is why the field map puts the resume
first for this vendor alone.

## Running it

```bash
uv sync --extra browser
uv run playwright install chromium     # only if you will use the bundled one
uv run shortlist fill --limit 10
```

Needs `SHORTLIST_BROWSER_PROFILE_DIR` pointing at a **second** Chrome profile,
signed into the ATS accounts you already have. Not your daily profile: the
driver opens tabs in it and you do not want that mixed with your own browsing.

It is never headless. You should be able to watch it, and a driver nobody
watches is a driver nobody notices going wrong.

The tabs stay open when it finishes. They are the deliverable: move through
them, read each form, fill in anything outlined in red, and click submit
yourself. Then tell the dashboard, which is what makes the analytics real.

## Adding a vendor

1. Open one of its application forms with devtools.
2. Copy `config/ats_maps/greenhouse.yaml` and replace the selectors. Put the
   most stable selector first and an `autocomplete` hint last.
3. Save the page as a fixture in `tests/fixtures/ats_forms/`, including at least
   one trap: a hidden duplicate field, an unlabeled input, a consent checkbox.
4. Add it to the parametrised test in `tests/test_browser.py`.

Update the map and the fixture in the same commit, so the test proves the new
selectors work against the markup you actually saw.
