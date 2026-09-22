"""The answer sheet, the demographic lock, and the cover letter.

Most of these guard one of two failure modes, and both are quiet.

The first is a matcher that fills the wrong box. That is worse than an empty
box, because an empty box gets noticed during review and a plausible wrong
answer does not. Several tests here are adversarial question strings that a
substring matcher gets wrong, and they are in the suite because a substring
matcher got them wrong.

The second is a demographic question that gets answered. That has to be
impossible through every path, including a form question that happens to look
like a field the profile knows about, so the lock is tested from both ends: the
profile file cannot say anything but the refusal, and the matcher routes
anything demographic to the refusal before it considers similarity at all.
"""

from __future__ import annotations

import datetime as dt
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
import yaml

from shortlist.answers.letter import (
    build_cover_letter,
    fill_slots,
    letter_invented_sentences,
)
from shortlist.answers.library import AnswerLibrary, load_library
from shortlist.answers.profile import (
    REFUSAL_TEXT,
    Profile,
    load_eeo_overrides,
    load_profile,
)
from shortlist.answers.sheet import AnswerSheet, AnswerSource, build_answer_sheet
from shortlist.extract.vocabulary import SkillVocabulary, load_vocabulary
from shortlist.normalize.posting import normalize_posting
from shortlist.schema.canonical import JobPosting
from shortlist.schema.enums import ScoreBand, SourceTier
from shortlist.schema.raw import RawPosting
from shortlist.schema.requirements import Requirements
from shortlist.tailor.master import MasterResume, load_master_resume
from shortlist.tailor.select import PostingSignal, select
from tests.conftest import private_config

CONFIG = Path("config")
NOW = datetime(2026, 9, 14, 12, tzinfo=UTC)
TODAY = dt.date(2026, 9, 14)


@pytest.fixture(scope="module")
def master() -> MasterResume:
    return load_master_resume(private_config("master_resume"))


@pytest.fixture(scope="module")
def profile() -> Profile:
    return load_profile(private_config("profile"))


@pytest.fixture(scope="module")
def vocabulary() -> SkillVocabulary:
    return load_vocabulary(CONFIG / "skills.yaml")


def _posting(**requirements: Any) -> JobPosting:
    raw = RawPosting(
        adapter="test",
        source_tier=SourceTier.ATS,
        fetched_at=NOW,
        company="Databricks",
        title="Senior Machine Learning Engineer",
        apply_url="https://boards.greenhouse.io/databricks/jobs/1",
        location_raw="Remote - US",
        description_raw="Python, Spark and MLflow. " * 20,
        posted_at=NOW - timedelta(days=2),
    )
    posting = normalize_posting(raw, now=NOW)
    posting.requirements = Requirements(**requirements)
    return posting


@pytest.fixture
def sheet(profile: Profile, master: MasterResume, vocabulary: SkillVocabulary) -> AnswerSheet:
    return build_answer_sheet(
        _posting(
            required_skills=["python", "spark", "kubernetes"],
            domain_tags=["mlops", "platform"],
        ),
        profile,
        master,
        vocabulary,
        today=TODAY,
    )


# --- the demographic lock -------------------------------------------------


@pytest.mark.parametrize(
    "question",
    [
        "Please self-identify your gender",
        "What is your race/ethnicity?",
        "Are you a protected veteran?",
        "Voluntary Self-Identification of Disability",
        "Do you identify as Hispanic or Latino?",
        "What are your pronouns?",
        "Have you served in the armed forces?",
    ],
)
def test_every_demographic_question_is_declined(sheet: AnswerSheet, question: str) -> None:
    result = sheet.match(question)
    assert result.answer is None or result.answer.value == REFUSAL_TEXT
    if result.answer is not None:
        assert result.answer.source is AnswerSource.EEO_LOCK


def test_the_profile_file_cannot_answer_a_demographic_question(tmp_path: Path) -> None:
    source = yaml.safe_load(private_config("profile").read_text(encoding="utf-8"))
    source["eeo"]["gender"] = "male"
    path = tmp_path / "profile.yaml"
    path.write_text(yaml.safe_dump(source), encoding="utf-8")
    with pytest.raises(ValueError, match="eeo_override"):
        load_profile(path)


def test_an_override_without_an_acknowledgement_is_ignored(tmp_path: Path) -> None:
    """Half writing the override file must not start answering these."""
    path = tmp_path / "eeo_override.yaml"
    path.write_text(
        yaml.safe_dump(
            {"overrides": [{"field": "veteran_status", "answer": "I am not a veteran"}]}
        ),
        encoding="utf-8",
    )
    assert load_eeo_overrides(path) == {}


def test_an_acknowledged_override_is_used(
    tmp_path: Path, profile: Profile, master: MasterResume, vocabulary: SkillVocabulary
) -> None:
    path = tmp_path / "eeo_override.yaml"
    path.write_text(
        yaml.safe_dump(
            {
                "overrides": [
                    {
                        "field": "veteran_status",
                        "answer": "I am not a protected veteran",
                        "acknowledged": True,
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    overrides = load_eeo_overrides(path)
    sheet = build_answer_sheet(
        _posting(), profile, master, vocabulary, eeo_overrides=overrides, today=TODAY
    )
    veteran = sheet.match("Are you a protected veteran?")
    assert veteran.answer is not None
    assert veteran.answer.value == "I am not a protected veteran"
    assert veteran.answer.source is AnswerSource.EEO_OVERRIDE
    # The other three are untouched by one override.
    gender = sheet.match("What is your gender?").answer
    assert gender is not None
    assert gender.value == REFUSAL_TEXT


def test_an_override_for_a_field_that_is_not_demographic_is_rejected(tmp_path: Path) -> None:
    path = tmp_path / "eeo_override.yaml"
    path.write_text(
        yaml.safe_dump({"overrides": [{"field": "salary", "answer": "no", "acknowledged": True}]}),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="not a demographic field"):
        load_eeo_overrides(path)


# --- the matcher ----------------------------------------------------------


@pytest.mark.parametrize(
    ("question", "expected"),
    [
        ("What is your email address?", "email"),
        ("Email", "email"),
        ("First Name", "first_name"),
        ("Last Name", "last_name"),
        ("Full legal name", "legal_name"),
        ("Phone number", "phone"),
        ("State", "state"),
        ("State / Province", "state"),
        ("What city do you live in?", "city"),
        ("Zip Code", "postal_code"),
        ("LinkedIn Profile", "linkedin"),
        ("GitHub URL", "github"),
        ("Personal website or portfolio", "portfolio"),
        ("Are you legally authorized to work in the United States?", "authorized_to_work_us"),
        ("Do you require sponsorship to work in the US?", "requires_sponsorship_now"),
        (
            "Will you now or in the future require visa sponsorship for employment?",
            "requires_sponsorship_future",
        ),
        ("When can you start?", "earliest_start_date"),
        ("What are your salary expectations for this role?", "salary_expectation"),
        ("How did you hear about this opportunity?", "referral_source"),
        ("Highest level of education completed", "highest_degree"),
        ("Are you willing to relocate?", "willing_to_relocate"),
    ],
)
def test_the_matcher_maps_real_form_questions(
    sheet: AnswerSheet, question: str, expected: str
) -> None:
    result = sheet.match(question)
    assert result.answer is not None, f"{question!r} matched nothing: {result.reason}"
    assert result.answer.key == expected, f"{question!r} -> {result.answer.key}: {result.reason}"


def test_united_states_does_not_match_the_state_field(sheet: AnswerSheet) -> None:
    """The specific bug this whole matcher design exists to prevent.

    Substring similarity scores a perfect match for "state" inside "United
    States", which filled a work authorization box with "NJ".
    """
    result = sheet.match("Are you legally authorized to work in the United States?")
    assert result.answer is not None
    assert result.answer.key != "state"
    assert result.answer.value == "Yes"


@pytest.mark.parametrize(
    "question",
    [
        "Why do you want to work here?",
        "Describe a challenging project",
        "What is your current employer?",
        "Have you ever been convicted of a felony?",
        "Do you have a valid driver's license?",
        "Upload your resume",
    ],
)
def test_a_question_with_no_answer_is_left_alone(sheet: AnswerSheet, question: str) -> None:
    result = sheet.match(question)
    assert result.answer is None, f"{question!r} was answered with {result.answer}"
    assert result.reason


def test_years_of_experience_is_derived_from_the_resume_dates(sheet: AnswerSheet) -> None:
    kubernetes = sheet.match("How many years of experience do you have with Kubernetes?")
    assert kubernetes.answer is not None
    assert kubernetes.answer.value == "2", "Walmart started November 2024"
    assert kubernetes.answer.source is AnswerSource.DERIVED

    python = sheet.match("Years of Python experience")
    assert python.answer is not None
    assert python.answer.value == "4", "contract work started November 2022"


def test_a_skill_with_no_backing_role_gets_no_number(sheet: AnswerSheet) -> None:
    """The single most important refusal in this module.

    A guessed number here goes on a document carrying a personal attestation.
    """
    result = sheet.match("How many years of Ray experience do you have?")
    assert result.answer is None
    assert "ray" in result.reason


def test_a_years_question_naming_two_skills_is_ambiguous_rather_than_answered(
    sheet: AnswerSheet,
) -> None:
    result = sheet.match("Years of experience with Python and Spark?")
    assert result.answer is None
    assert "several skills" in result.reason


def test_the_span_of_two_roles_is_not_the_sum_of_them(
    profile: Profile, master: MasterResume
) -> None:
    """Contract work runs alongside the full time roles.

    Adding the durations would produce more years of Python than he has been
    working, which is the kind of number a recruiter checks against the dates.
    """
    python = profile.years_for("python", master, TODAY)
    total = (TODAY.year - 2022) * 12 + (TODAY.month - 11)
    assert python is not None
    assert python <= round(total / 12) + 1


def test_unanswered_profile_fields_are_surfaced_rather_than_invented(
    profile: Profile, master: MasterResume, vocabulary: SkillVocabulary
) -> None:
    """Built from a profile with those fields nulled, not from the shipped one.

    This used to read config/profile.yaml and rely on its three deliberate
    nulls still being null. That made a passing test a statement about Ajay's
    config rather than about the code, and it broke the day he filled them in.
    The mechanism is what matters: a field with no answer comes back with a
    null value and a note, never a guess.
    """
    blanked = profile.model_copy(
        update={
            "personal": profile.personal.model_copy(
                update={"address_line1": None, "postal_code": None}
            ),
            "authorization": profile.authorization.model_copy(
                update={"requires_sponsorship_future": None}
            ),
        }
    )
    unanswered = build_answer_sheet(
        _posting(required_skills=["python", "spark", "kubernetes"], domain_tags=["mlops"]),
        blanked,
        master,
        vocabulary,
        today=TODAY,
    )

    keys = {a.key for a in unanswered.needs_attention}
    assert "address_line1" in keys
    assert "postal_code" in keys
    assert "requires_sponsorship_future" in keys
    for answer in unanswered.needs_attention:
        assert answer.value is None
        assert answer.note, f"{answer.key} needs a note saying what to do about it"


def test_a_filled_profile_leaves_those_three_fields_answered(sheet: AnswerSheet) -> None:
    """The other half of the pair, read from the real config as Ajay has it now."""
    unanswered = {a.key for a in sheet.needs_attention}
    assert not unanswered & {"address_line1", "postal_code", "requires_sponsorship_future"}


# --- cover letters --------------------------------------------------------


def test_a_letter_contains_nothing_the_user_did_not_write(master: MasterResume) -> None:
    for tags in (
        {"pricing", "retail"},
        {"mlops", "platform"},
        {"llm_eval", "agent_eval"},
        set(),
    ):
        posting = _posting(domain_tags=sorted(tags), required_skills=["python"])
        selection = select(master, PostingSignal.from_posting(posting))
        letter = build_cover_letter(posting, selection, master, band=ScoreBand.TIER_A)
        assert not letter_invented_sentences(letter, master), letter.text


def test_a_letter_is_always_marked_for_review(master: MasterResume) -> None:
    posting = _posting(domain_tags=["mlops"])
    selection = select(master, PostingSignal.from_posting(posting))
    for band in (ScoreBand.TIER_A, ScoreBand.TIER_B):
        letter = build_cover_letter(posting, selection, master, band=band)
        assert letter.needs_review
        assert letter.review_note
    careful = build_cover_letter(posting, selection, master, band=ScoreBand.TIER_A)
    assert "Tier A" in careful.review_note


def test_a_block_with_an_unfilled_slot_is_dropped_rather_than_rendered_with_a_hole(
    master: MasterResume,
) -> None:
    posting = _posting()
    selection = select(master, PostingSignal.from_posting(posting))
    letter = build_cover_letter(posting, selection, master)
    assert "{shared_skills}" not in letter.text
    assert "shared_skills" in letter.unfilled_slots


def test_a_letter_block_tagged_for_a_domain_the_posting_never_mentions_is_not_used(
    master: MasterResume,
) -> None:
    """Claiming an interest the posting gives no evidence for reads as a template.

    Which it is, but the point is not to look like one.
    """
    posting = _posting(domain_tags=["mlops", "platform"], required_skills=["kubernetes"])
    selection = select(master, PostingSignal.from_posting(posting))
    letter = build_cover_letter(posting, selection, master)
    evaluation = next(b for b in master.letter_blocks if b.id == "why-evaluation")
    assert evaluation.text not in letter.text


def test_slot_filling_reports_what_it_could_not_fill() -> None:
    text, missing = fill_slots("Applying for {role} at {company}.", {"role": "MLE"})
    assert missing == ("company",)
    assert "{company}" in text


def test_a_letter_names_technologies_rather_than_domains(master: MasterResume) -> None:
    posting = _posting(required_skills=["kubernetes", "terraform"], domain_tags=["mlops"])
    selection = select(master, PostingSignal.from_posting(posting))
    letter = build_cover_letter(posting, selection, master)
    stack_line = next((line for line in letter.lines if "stack I work in" in line.text), None)
    assert stack_line is not None
    assert "mlops" not in stack_line.text.casefold()


# --- the approved answer library -----------------------------------------


def test_every_library_entry_carries_the_question_it_answers() -> None:
    """The structural check, which is the part that is about the code.

    This used to also assert that every entry was unanswered, which made a
    passing test a statement about Ajay's config rather than about anything the
    library does, and it went red the day he wrote his answers. That is the
    third test in this repository to fail for that reason. A test that reads a
    personal config file should assert the shape of it and nothing about the
    choices in it.
    """
    library = load_library(private_config("approved_answers"))
    assert library.entries
    for entry in library.entries:
        assert entry.question_shapes, f"{entry.id} has no phrasing to match against"
        # An approved entry must have something to reuse; an unapproved one is
        # never reused whether it has text or not, which the next test proves.
        if entry.approved:
            assert entry.answer, f"{entry.id} is approved with nothing in it"


def test_an_unapproved_answer_is_never_reused(tmp_path: Path) -> None:
    path = tmp_path / "answers.yaml"
    path.write_text(
        yaml.safe_dump(
            {
                "answers": [
                    {
                        "id": "why_here",
                        "approved": False,
                        "answer": "Because I like the logo.",
                        "question_shapes": ["Why do you want to work here?"],
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    library = load_library(path)
    result = library.match("Why do you want to work here?")
    assert result.answer is None
    assert "approved: true" in result.reason


def test_an_approved_answer_is_reused_verbatim(tmp_path: Path) -> None:
    text = "I want to work on pricing systems that run in production."
    path = tmp_path / "answers.yaml"
    path.write_text(
        yaml.safe_dump(
            {
                "answers": [
                    {
                        "id": "why_here",
                        "approved": True,
                        "answer": text,
                        "question_shapes": [
                            "Why do you want to work here?",
                            "Why are you interested in this company?",
                        ],
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    library = load_library(path)
    assert library.match("Why do you want to work here?").answer == text
    assert library.match("Why do you want to work here") == library.match(
        "why do you want to work here?"
    )
    assert library.match("Why are you interested in this company?").answer == text
    assert library.match("Describe a challenging project").answer is None


def test_a_paraphrase_the_library_does_not_list_is_a_miss_rather_than_a_guess(
    tmp_path: Path,
) -> None:
    """The deliberate cost of a strict threshold, written down as a test.

    "Why are you interested in working here" is the same question as "why do you
    want to work here" to a person and scores in the sixties to a matcher. The
    library misses it, the dashboard shows the question, and the fix is to add
    the phrasing to question_shapes. That is the right trade: pasting the wrong
    paragraph into the wrong box is an application someone stops reading.
    """
    path = tmp_path / "answers.yaml"
    path.write_text(
        yaml.safe_dump(
            {
                "answers": [
                    {
                        "id": "why_here",
                        "approved": True,
                        "answer": "text",
                        "question_shapes": ["Why do you want to work here?"],
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    result = load_library(path).match("Why are you interested in working here?")
    assert result.answer is None
    assert result.score < 88.0


def test_an_entry_marked_approved_with_no_text_is_treated_as_unapproved(tmp_path: Path) -> None:
    path = tmp_path / "answers.yaml"
    path.write_text(
        yaml.safe_dump(
            {
                "answers": [
                    {"id": "x", "approved": True, "answer": None, "question_shapes": ["Why?"]}
                ]
            }
        ),
        encoding="utf-8",
    )
    assert load_library(path).entries[0].approved is False


def test_an_absent_library_file_is_an_empty_library(tmp_path: Path) -> None:
    assert AnswerLibrary.from_file(tmp_path / "nothing.yaml").entries == ()


def test_the_no_sponsorship_disclosure_is_reported_beside_a_yes_never_refused() -> None:
    """How you describe your own status is your call, so this reports and stops.

    "Authorized to work in the US, no sponsorship required" is how plenty of
    people describe being able to start today without the employer filing
    anything, and it claims nothing about later, so it is not a contradiction
    to refuse. But it is typed onto forms verbatim, so leaving it beside a yes
    should be something you chose rather than something left over from the
    template. check-profile prints this flag; nothing acts on it.
    """
    from shortlist.answers.profile import Authorization

    fields = {
        "authorized_to_work_us": True,
        "requires_sponsorship_now": False,
        "visa_status_disclosure": "Authorized to work in the US, no sponsorship required",
    }

    # Loads either way. The flag is the whole output.
    assert Authorization(**fields).disclosure_reads_as_no_sponsorship is False
    assert (
        Authorization(
            **fields, requires_sponsorship_future=False
        ).disclosure_reads_as_no_sponsorship
        is False
    )
    assert (
        Authorization(**fields, requires_sponsorship_future=True).disclosure_reads_as_no_sponsorship
        is True
    )

    # Prose that says nothing about sponsorship does not trip it.
    quiet = Authorization(
        **{**fields, "visa_status_disclosure": "Authorized to work in the US."},
        requires_sponsorship_future=True,
    )
    assert quiet.disclosure_reads_as_no_sponsorship is False
