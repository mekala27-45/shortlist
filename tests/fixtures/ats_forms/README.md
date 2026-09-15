# Saved ATS forms

Static copies of the five application forms the driver knows how to fill, plus
two pages it has to refuse.

You cannot test a fill driver by submitting real applications, so these are the
only way this code is exercised. They are written to the markup each vendor
actually ships, and each one carries at least one trap that has caused a real
failure somewhere:

- **greenhouse.html** has a hidden duplicate of `first_name`, an input with no
  label at all, a demographic block whose decline options are worded four
  different ways, and an attestation checkbox. Filling the hidden field and
  reporting success is the failure this one guards against.
- **lever.html** has one `name` field rather than first and last, and custom
  questions whose only identifier is their label text.
- **ashby.html** has a file input that is visually hidden behind a styled
  button, which is the shape that makes a visibility check reject the right
  element.
- **workable.html** has a geocomplete address field and a consent checkbox.
- **smartrecruiters.html** has a consent checkbox and a select for country.
- **workday.html** is a three step wizard whose Next button becomes Submit on
  the last step, which is the single most dangerous element in this whole
  system. It also sets `data-submitted` on the body if that button is ever
  pressed, so a test can assert it was not.
- **blocked_captcha.html** and **blocked_login.html** are the two pages the
  driver must stop on rather than work around.

They are fixtures, not recordings: no employer's page is reproduced here, and
the job titles are the ones in the rest of the test fixtures. When a vendor
changes its markup, update the selectors in `config/ats_maps/` and the form
here in the same commit, so the test proves the new selectors work.
