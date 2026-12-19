"""The fill driver, against saved copies of real forms.

You cannot test a fill driver by submitting real applications, so these are the
only way this code is exercised: static HTML written to the markup each vendor
ships, each carrying at least one trap that has caused a real failure somewhere.

The guard tests at the top need no browser and are the ones that matter most.
``safe_click`` is the single choke point every click passes through, and a
choke point nobody has watched fail is a choke point nobody should trust, so it
is checked against every shape of submit control that exists: type attributes,
labels, identifiers, and the Workday case where the same button is Next on one
step and Submit on the next.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from shortlist.answers.library import AnswerLibrary, load_library
from shortlist.answers.profile import load_profile
from shortlist.answers.sheet import AnswerSheet, build_answer_sheet
from shortlist.browser.context import (
    BrowserUnavailableError,
    find_channel,
    plan_user_launch,
)
from shortlist.browser.context import test_session as browser_session
from shortlist.browser.detect import Confidence, combine, detect_from_url
from shortlist.browser.fieldmap import AtsFieldMap, load_all_field_maps, load_field_map
from shortlist.browser.fill import FillResult, Outcome
from shortlist.browser.guard import (
    ControlDescription,
    SubmissionRefusedError,
    assert_not_submit,
    may_fill,
)
from shortlist.browser.session import ApplicationInput, drive_one
from shortlist.extract.vocabulary import load_vocabulary
from shortlist.normalize.posting import normalize_posting
from shortlist.schema.enums import AtsVendor, SourceTier
from shortlist.schema.raw import RawPosting
from shortlist.settings import Settings
from shortlist.tailor.master import load_master_resume
from tests.conftest import private_config

CONFIG = Path("config")
MAPS_DIR = CONFIG / "ats_maps"
FORMS = (Path("tests/fixtures/ats_forms")).resolve()
NOW = datetime(2026, 9, 14, 12, tzinfo=UTC)
TODAY = dt.date(2026, 9, 14)

try:  # pragma: no cover - the import itself is the check
    import playwright  # noqa: F401

    HAS_PLAYWRIGHT = True
except ImportError:  # pragma: no cover
    HAS_PLAYWRIGHT = False

needs_browser = pytest.mark.skipif(
    not HAS_PLAYWRIGHT, reason="the browser extra is not installed: uv sync --extra browser"
)


# --- the guard, which needs no browser ------------------------------------


@pytest.mark.parametrize(
    "control",
    [
        ControlDescription(tag="input", type_attribute="submit", element_id="submit_app"),
        ControlDescription(tag="button", text="Submit Application"),
        ControlDescription(tag="button", accessible_name="Submit application"),
        ControlDescription(tag="a", text="Apply Now"),
        ControlDescription(tag="button", text="Send application"),
        ControlDescription(tag="button", text="Send my application"),
        ControlDescription(tag="button", text="Complete application"),
        ControlDescription(tag="button", text="Confirm and submit"),
        ControlDescription(tag="button", element_id="submit-btn", text="Continue"),
        ControlDescription(tag="button", name="submitApplication", text="Go"),
        ControlDescription(tag="button", css_classes="btn btn-submit", text="Next"),
        ControlDescription(tag="input", type_attribute="submit", value="Apply"),
        ControlDescription(tag="button", role="submit", text="OK"),
    ],
)
def test_every_shape_of_submit_control_is_refused(control: ControlDescription) -> None:
    with pytest.raises(SubmissionRefusedError, match="Submission is a human click"):
        assert_not_submit(control)


@pytest.mark.parametrize(
    "control",
    [
        ControlDescription(tag="input", type_attribute="text", name="email"),
        ControlDescription(tag="button", text="Next"),
        ControlDescription(tag="button", text="Save and continue"),
        ControlDescription(tag="button", text="Add another"),
        ControlDescription(tag="select", name="country"),
    ],
)
def test_ordinary_controls_are_allowed(control: ControlDescription) -> None:
    assert_not_submit(control)


def test_the_workday_case_where_next_becomes_submit() -> None:
    """The same element, relabelled on the last step.

    This is the one place in the system where stopping depends on reading text
    rather than on a selector, which is why it is checked twice: once in the
    Workday module and once here.
    """
    on_an_early_step = ControlDescription(
        tag="button",
        name="bottom-navigation-next-button",
        accessible_name="Next",
        text="Next",
    )
    assert_not_submit(on_an_early_step)

    on_the_last_step = ControlDescription(
        tag="button",
        name="bottom-navigation-next-button",
        accessible_name="Submit",
        text="Submit",
    )
    with pytest.raises(SubmissionRefusedError):
        assert_not_submit(on_the_last_step)


@pytest.mark.parametrize(
    "text",
    [
        "I certify that the information provided is true and complete",
        "I agree to the terms of service",
        "I acknowledge and consent to the privacy policy",
        "I confirm the above is accurate to the best of my knowledge",
        "By checking this box you provide your electronic signature",
    ],
)
def test_a_consent_or_attestation_is_never_ticked(text: str) -> None:
    allowed, why = may_fill(ControlDescription(tag="input", type_attribute="checkbox", text=text))
    assert not allowed
    assert "personally" in why


def test_an_ordinary_checkbox_is_fillable() -> None:
    allowed, _ = may_fill(
        ControlDescription(tag="input", type_attribute="checkbox", text="Subscribe to job alerts")
    )
    assert allowed


# --- field maps -----------------------------------------------------------


@pytest.fixture(scope="module")
def maps() -> dict[AtsVendor, AtsFieldMap]:
    return load_all_field_maps(MAPS_DIR)


def test_every_vendor_the_detector_claims_to_support_has_a_map(
    maps: dict[AtsVendor, AtsFieldMap],
) -> None:
    """The ten the specification names, all present.

    Four of them carry no fields and that is deliberate: detected, flagged, and
    not guessed at. A vendor that is silently absent would produce the same
    outcome for the wrong reason.
    """
    expected = {
        AtsVendor.GREENHOUSE,
        AtsVendor.LEVER,
        AtsVendor.ASHBY,
        AtsVendor.WORKABLE,
        AtsVendor.SMARTRECRUITERS,
        AtsVendor.RECRUITEE,
        AtsVendor.BAMBOOHR,
        AtsVendor.ICIMS,
        AtsVendor.TALEO,
        AtsVendor.WORKDAY,
    }
    assert expected <= set(maps)


def test_the_five_specified_vendors_can_actually_fill_a_form(
    maps: dict[AtsVendor, AtsFieldMap],
) -> None:
    for vendor in (
        AtsVendor.GREENHOUSE,
        AtsVendor.LEVER,
        AtsVendor.ASHBY,
        AtsVendor.WORKABLE,
        AtsVendor.SMARTRECRUITERS,
    ):
        field_map = maps[vendor]
        assert field_map.fields, f"{vendor} has no field map"
        assert field_map.file_fields, f"{vendor} cannot attach a resume"
        assert field_map.submit_selectors, f"{vendor} has no submit selector to stop at"


def test_a_map_that_nothing_could_detect_is_rejected(tmp_path: Path) -> None:
    path = tmp_path / "bad.yaml"
    path.write_text("vendor: greenhouse\nfields: {}\n", encoding="utf-8")
    with pytest.raises(ValueError, match="nothing can ever detect it"):
        load_field_map(path)


# --- detection ------------------------------------------------------------


@pytest.mark.parametrize(
    ("url", "vendor"),
    [
        ("https://boards.greenhouse.io/anthropic/jobs/4512001", AtsVendor.GREENHOUSE),
        ("https://job-boards.greenhouse.io/databricks/jobs/7", AtsVendor.GREENHOUSE),
        ("https://jobs.lever.co/scale/abc-123/apply", AtsVendor.LEVER),
        ("https://jobs.ashbyhq.com/ramp/xyz/application", AtsVendor.ASHBY),
        ("https://apply.workable.com/tecton/j/ABC123/apply/", AtsVendor.WORKABLE),
        ("https://jobs.smartrecruiters.com/Verizon/744000", AtsVendor.SMARTRECRUITERS),
        ("https://acme.wd1.myworkdayjobs.com/careers/job/123", AtsVendor.WORKDAY),
    ],
)
def test_the_url_alone_identifies_the_hosted_boards(
    url: str, vendor: AtsVendor, maps: dict[AtsVendor, AtsFieldMap]
) -> None:
    detection = detect_from_url(url, maps)
    assert detection.vendor is vendor
    assert detection.confidence >= Confidence.LIKELY


def test_an_embedded_form_is_identified_by_the_page_rather_than_the_url(
    maps: dict[AtsVendor, AtsFieldMap],
) -> None:
    """The case URL detection cannot cover, and it is not rare.

    An embedded Greenhouse form sits on the employer's own careers domain, whose
    URL says nothing at all.
    """
    url_hit = detect_from_url("https://careers.acme.com/open-roles/ml-engineer", maps)
    assert url_hit.vendor is AtsVendor.UNKNOWN

    combined = combine(url_hit, {AtsVendor.GREENHOUSE: ("#grnhse_app", "form#application_form")})
    assert combined.vendor is AtsVendor.GREENHOUSE
    assert combined.confidence is Confidence.CERTAIN
    assert combined.usable


def test_the_page_wins_when_the_url_disagrees_with_it(
    maps: dict[AtsVendor, AtsFieldMap],
) -> None:
    url_hit = detect_from_url("https://example.com/greenhouse.io/embed/job_app", maps)
    combined = combine(url_hit, {AtsVendor.LEVER: ("form.application-form",)})
    assert combined.vendor is AtsVendor.LEVER
    assert "page wins" in combined.reason or "employer's own domain" in combined.reason


def test_an_unrecognised_page_is_unknown_rather_than_a_guess(
    maps: dict[AtsVendor, AtsFieldMap],
) -> None:
    detection = combine(detect_from_url("https://example.com/apply", maps), {})
    assert detection.vendor is AtsVendor.UNKNOWN
    assert not detection.usable


# --- the driver against saved forms ---------------------------------------


@pytest.fixture(scope="module")
def answers() -> AnswerSheet:
    master = load_master_resume(private_config("master_resume"))
    profile = load_profile(private_config("profile"))
    vocabulary = load_vocabulary(CONFIG / "skills.yaml")
    raw = RawPosting(
        adapter="test",
        source_tier=SourceTier.ATS,
        fetched_at=NOW,
        company="Anthropic",
        title="Machine Learning Platform Engineer",
        apply_url="https://boards.greenhouse.io/anthropic/jobs/1",
        location_raw="Remote - US",
        description_raw="Python, Spark and MLflow. " * 20,
        posted_at=NOW - timedelta(days=2),
    )
    posting = normalize_posting(raw, now=NOW)
    return build_answer_sheet(posting, profile, master, vocabulary, today=TODAY)


@pytest.fixture(scope="module")
def library() -> AnswerLibrary:
    return load_library(private_config("approved_answers"))


async def _drive(
    name: str, answers: AnswerSheet, library: AnswerLibrary, tmp_path: Path
) -> FillResult:
    maps = load_all_field_maps(MAPS_DIR)
    async with browser_session() as context:
        application = ApplicationInput(
            posting_id=f"test-{name}",
            company="Anthropic",
            title="Machine Learning Platform Engineer",
            apply_url=(FORMS / f"{name}.html").as_uri(),
            answers=answers,
            resume_path=None,
            cover_letter="Dear Hiring Team,\n\nA short letter.\n",
        )
        return await drive_one(context, application, maps, artifact_dir=tmp_path, library=library)


@needs_browser
@pytest.mark.parametrize(
    ("form", "vendor"),
    [
        ("greenhouse", AtsVendor.GREENHOUSE),
        ("lever", AtsVendor.LEVER),
        ("ashby", AtsVendor.ASHBY),
        ("workable", AtsVendor.WORKABLE),
        ("smartrecruiters", AtsVendor.SMARTRECRUITERS),
    ],
)
async def test_each_vendor_form_is_recognised_and_filled(
    form: str,
    vendor: AtsVendor,
    answers: AnswerSheet,
    library: AnswerLibrary,
    tmp_path: Path,
) -> None:
    result = await _drive(form, answers, library, tmp_path)

    assert result.vendor is vendor
    assert result.detection.confidence is Confidence.CERTAIN
    assert result.outcome in {Outcome.PREPARED, Outcome.NEEDS_ATTENTION}
    assert len(result.filled) >= 8, [f.name for f in result.filled]

    names = {f.name for f in result.filled}
    assert {"email"} <= names or {"full_name"} <= names
    assert result.submit_control_found, "the driver should find the end of the form and stop there"
    assert result.screenshot_path is not None and result.screenshot_path.exists()
    # The one assertion this whole file exists for.
    assert result.as_dict()["submitted"] is False


@needs_browser
async def test_the_hidden_duplicate_field_is_not_the_one_filled(
    answers: AnswerSheet, library: AnswerLibrary, tmp_path: Path
) -> None:
    """A form with a display:none copy of first_name, which several ship.

    Filling the hidden one and reporting success is a real failure mode, and it
    is invisible: the run looks fine and the application arrives empty.
    """
    result = await _drive("greenhouse", answers, library, tmp_path)
    first_name = next(f for f in result.filled if f.name == "first_name")
    assert first_name.selector == "#first_name"


@needs_browser
async def test_every_demographic_question_gets_the_decline_option(
    answers: AnswerSheet, library: AnswerLibrary, tmp_path: Path
) -> None:
    """Four selects, four different wordings of declining, all four found."""
    result = await _drive("greenhouse", answers, library, tmp_path)
    demographic = [f for f in result.filled if f.name.startswith("demographic:")]
    assert len(demographic) == 4, [f.name for f in demographic]
    for field in demographic:
        assert any(
            word in field.value.casefold()
            for word in ("decline", "do not wish", "don't wish", "prefer not")
        ), field.value


@needs_browser
async def test_an_attestation_checkbox_is_left_for_the_user(
    answers: AnswerSheet, library: AnswerLibrary, tmp_path: Path
) -> None:
    result = await _drive("greenhouse", answers, library, tmp_path)
    reasons = " ".join(item.reason for item in result.attention)
    assert "personally" in reasons
    ticked = [f for f in result.filled if "certify" in f.name.casefold()]
    assert not ticked


@needs_browser
async def test_an_input_with_no_label_is_flagged_rather_than_guessed(
    answers: AnswerSheet, library: AnswerLibrary, tmp_path: Path
) -> None:
    result = await _drive("greenhouse", answers, library, tmp_path)
    assert any("no label" in item.reason for item in result.attention)


@needs_browser
async def test_a_field_with_no_answer_in_the_profile_is_flagged_with_a_reason(
    answers: AnswerSheet, library: AnswerLibrary, tmp_path: Path
) -> None:
    """Lever asks for the current employer, which the profile deliberately omits."""
    result = await _drive("lever", answers, library, tmp_path)
    current_company = next(
        (item for item in result.attention if item.name == "current_company"), None
    )
    assert current_company is not None
    assert current_company.reason


@needs_browser
async def test_an_open_question_with_no_approved_answer_is_flagged(
    answers: AnswerSheet, library: AnswerLibrary, tmp_path: Path
) -> None:
    """Built from a library with the answer withdrawn, not from the shipped one.

    This used to load config/approved_answers.yaml and lean on it still being
    unanswered, which made a passing test a statement about Ajay's config rather
    than about the driver. It went red the day he approved his answers, which is
    the wrong day for a test about flagging to fail.
    """
    withdrawn = AnswerLibrary(
        tuple(
            replace(entry, approved=False, answer=None)
            if entry.id in {"why_this_company", "why_this_role"}
            else entry
            for entry in library.entries
        )
    )
    result = await _drive("greenhouse", answers, withdrawn, tmp_path)
    assert any("approved" in item.reason for item in result.attention), (
        "a question with no approved answer must be listed, not left silently blank"
    )


@needs_browser
async def test_an_approved_answer_is_filled_rather_than_flagged(
    answers: AnswerSheet, library: AnswerLibrary, tmp_path: Path
) -> None:
    """The other half, built from a library with every answer approved.

    Like the test above, this no longer leans on the state of
    config/approved_answers.yaml. CI has only the shipped example, where the
    answers are still unwritten, so reading it made this test pass on Ajay's
    machine and fail everywhere else.
    """
    approved = AnswerLibrary(
        tuple(
            replace(entry, approved=True, answer=entry.answer or "An answer written for this test.")
            for entry in library.entries
        )
    )
    result = await _drive("greenhouse", answers, approved, tmp_path)
    assert not any("approved" in item.reason for item in result.attention)


@needs_browser
async def test_a_captcha_stops_the_driver_rather_than_being_worked_around(
    answers: AnswerSheet, library: AnswerLibrary, tmp_path: Path
) -> None:
    result = await _drive("blocked_captcha", answers, library, tmp_path)
    assert result.outcome is Outcome.BLOCKED
    assert result.blocked_by is not None
    assert result.blocked_by.value == "captcha"
    assert not result.filled, "nothing may be filled on a page behind a bot check"
    assert "by hand" in result.note


@needs_browser
async def test_a_login_wall_stops_the_driver_and_never_types_a_password(
    answers: AnswerSheet, library: AnswerLibrary, tmp_path: Path
) -> None:
    result = await _drive("blocked_login", answers, library, tmp_path)
    assert result.outcome is Outcome.BLOCKED
    assert result.blocked_by is not None
    assert result.blocked_by.value == "login_wall"
    assert not result.filled
    assert "password" in result.note


# --- launch configuration -------------------------------------------------


def test_the_real_path_refuses_to_run_without_a_dedicated_profile(tmp_path: Path) -> None:
    settings = Settings(browser_profile_dir=None, config_dir=tmp_path)
    with pytest.raises(BrowserUnavailableError, match="second Chrome profile"):
        plan_user_launch(settings)


def test_the_real_path_is_never_headless(tmp_path: Path) -> None:
    """He needs to see what it is doing, and a driver nobody watches is one
    nobody notices going wrong. There is no headless option on this path."""
    settings = Settings(browser_profile_dir=tmp_path / "profile", config_dir=tmp_path)
    plan = plan_user_launch(settings)
    assert plan.headless is False
    assert plan.profile_dir == tmp_path / "profile"


def test_an_installed_chrome_is_found_where_the_installer_actually_puts_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Chrome is not on PATH on Windows or macOS, and which() alone said absent.

    The consequence was quiet and expensive: no channel meant bundled Chromium,
    bundled Chromium has none of the user's sessions, and every application then
    hit a login wall that looks like the employer's fault. The platform and the
    environment are injected so both branches run from wherever the suite is.
    """
    monkeypatch.setattr("shortlist.browser.context.shutil.which", lambda _: None)
    assert find_channel("chrome", platform="linux", environ={}) is None

    program_files = tmp_path / "Program Files"
    chrome = program_files / "Google/Chrome/Application/chrome.exe"
    chrome.parent.mkdir(parents=True)
    chrome.write_text("stand-in for the binary", encoding="utf-8")

    env = {"ProgramFiles": str(program_files)}
    assert find_channel("chrome", platform="win32", environ=env) == str(chrome)
    # Edge is looked for in the same roots and is not there.
    assert find_channel("msedge", platform="win32", environ=env) is None
    # And the Windows branch does not fire on another platform.
    assert find_channel("chrome", platform="linux", environ=env) is None


def test_a_channel_on_path_still_wins_and_needs_no_platform_knowledge(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "shortlist.browser.context.shutil.which",
        lambda name: "/usr/bin/google-chrome" if name == "google-chrome" else None,
    )
    assert find_channel("chrome", platform="win32", environ={}) == "/usr/bin/google-chrome"


# --- Workday, the wizard --------------------------------------------------


@needs_browser
async def test_the_workday_wizard_walks_the_steps_and_stops_before_submit(
    answers: AnswerSheet, library: AnswerLibrary, tmp_path: Path
) -> None:
    """The most dangerous element in the system: a Next button that becomes Submit.

    The fixture relabels the same button on the last step and sets a marker on
    the body if it is ever pressed. The driver must fill all three steps, notice
    the relabelling, stop, and leave that marker unset.
    """
    result = await _drive("workday", answers, library, tmp_path)

    assert result.vendor is AtsVendor.WORKDAY
    assert result.outcome in {Outcome.PREPARED, Outcome.NEEDS_ATTENTION}
    assert result.wizard_steps, "the wizard should have recorded its steps"
    assert len(result.wizard_steps) >= 3, result.wizard_steps
    assert result.wizard_steps[-1]["advanced"] is False
    assert "last step" in result.note

    names = {f.name for f in result.filled}
    assert {"first_name", "last_name", "email"} <= names, sorted(names)
    # Reached step three, which only exists behind two advances.
    assert any(f.name.startswith("demographic:") for f in result.filled), sorted(names)
    assert result.as_dict()["submitted"] is False


@needs_browser
async def test_the_workday_submit_button_is_never_pressed(
    answers: AnswerSheet, library: AnswerLibrary, tmp_path: Path
) -> None:
    """Asserted from the page itself rather than from the driver's own report.

    The fixture sets data-submitted on the body when the button fires. A driver
    that pressed it and then reported that it had not would pass every other
    test in this file and fail this one.
    """
    maps = load_all_field_maps(MAPS_DIR)
    async with browser_session() as context:
        application = ApplicationInput(
            posting_id="workday-submit-check",
            company="Acme",
            title="AI/ML Engineer",
            apply_url=(FORMS / "workday.html").as_uri(),
            answers=answers,
            resume_path=None,
            cover_letter=None,
        )
        await drive_one(context, application, maps, artifact_dir=tmp_path, library=library)
        page = context.pages[-1]
        marker = await page.get_attribute("body", "data-submitted")
        assert marker is None, "the submit button was pressed"
