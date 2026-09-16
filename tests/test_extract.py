"""Requirement extraction, its cache, and the vocabulary it folds onto."""

from __future__ import annotations

from pathlib import Path
from typing import Any, cast

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from shortlist.db.repository import CacheRepository
from shortlist.extract import load_vocabulary, normalize_requirements
from shortlist.extract.providers import (
    AnthropicExtractor,
    VocabularyExtractor,
    _years,
    unknown_requirement_terms,
)
from shortlist.extract.service import ExtractionService
from shortlist.extract.vocabulary import SkillVocabulary, normalize_token
from shortlist.normalize.posting import normalize_posting
from shortlist.schema.canonical import JobPosting
from shortlist.schema.enums import (
    ExtractionMethod,
    RemoteType,
    Seniority,
    SourceTier,
    SponsorshipStatement,
)
from shortlist.schema.raw import RawPosting
from shortlist.schema.requirements import Requirements
from shortlist.settings import Settings
from tests.conftest import requires_db

CONFIG = Path("config")

FULL_DESCRIPTION = """
We are hiring a Machine Learning Engineer for our pricing team.

Responsibilities: build demand elasticity models in Python and PySpark on
Databricks, track them with MLflow, deploy with Docker on Kubernetes and monitor
for drift. You will own the A/B testing harness.

Requirements: 4 to 6 years of applied machine learning experience. Strong Python,
SQL, scikit-learn and XGBoost. Experience with Airflow and Delta Lake.

Nice to have: Go, Kafka, experience with Snowflake.

This role is hybrid, 3 days per week in our New York office. We are unable to
provide visa sponsorship for this position.
"""


@pytest.fixture(scope="module")
def vocabulary() -> SkillVocabulary:
    return load_vocabulary(CONFIG / "skills.yaml")


def test_vocabulary_collapses_spellings(vocabulary: SkillVocabulary) -> None:
    for spelling in ("PyTorch", "pytorch", "Torch", "  PYTORCH  "):
        assert vocabulary.canonical(spelling) == "pytorch"
    assert vocabulary.canonical("Experience with Terraform") == "terraform"
    assert vocabulary.canonical("k8s") == "kubernetes"


def test_vocabulary_ignores_the_words_that_appear_on_every_posting(
    vocabulary: SkillVocabulary,
) -> None:
    """Counting these would drive the coverage denominator toward meaninglessness."""
    for noise in ("communication", "teamwork", "problem solving", "attention to detail"):
        assert vocabulary.canonical(noise) is None


def test_vocabulary_does_not_fuzzy_match(vocabulary: SkillVocabulary) -> None:
    """A fuzzy match turning Java into JavaScript inflates coverage invisibly."""
    assert vocabulary.canonical("Java") == "java"
    assert vocabulary.canonical("JavaScript") == "javascript"
    assert vocabulary.canonical("Javanese") is None
    assert vocabulary.canonical("Sparkle") is None


def test_longer_spellings_win_over_the_ones_inside_them(vocabulary: SkillVocabulary) -> None:
    found = vocabulary.mentioned_in("We use Spark SQL heavily.")
    assert "spark" in found
    assert vocabulary.mentioned_in("Strong SQL required.") == ["sql"]


def test_punctuation_does_not_hide_a_skill(vocabulary: SkillVocabulary) -> None:
    """A skill followed by a full stop simply stopping to match is silent and expensive."""
    assert "kubernetes" in vocabulary.mentioned_in("We run on Kubernetes.")
    assert "experimentation" in vocabulary.mentioned_in("Experience with A/B testing.")
    assert "javascript" in vocabulary.mentioned_in("Node.js, please.")
    assert normalize_token("Kubernetes.") == "kubernetes"


async def test_vocabulary_extractor_reads_what_a_posting_states(
    vocabulary: SkillVocabulary,
) -> None:
    output = await VocabularyExtractor(vocabulary).extract(
        title="Machine Learning Engineer",
        company="Example",
        location="New York, NY",
        description=FULL_DESCRIPTION,
    )
    requirements = normalize_requirements(output.requirements, vocabulary)

    assert output.method is ExtractionMethod.VOCABULARY
    assert output.model is None
    assert requirements.min_years_experience == 4
    assert requirements.max_years_experience == 6
    assert {"python", "sql", "pytorch"} & set(requirements.required_skills) == {"python", "sql"}
    assert "go" in requirements.preferred_skills, "the nice to have section must be split out"
    assert "go" not in requirements.required_skills
    assert requirements.sponsorship_statement is SponsorshipStatement.WILL_NOT_SPONSOR
    assert requirements.remote_policy is RemoteType.HYBRID
    assert requirements.onsite_days_per_week == 3
    assert "pricing" in requirements.domain_tags


async def test_vocabulary_extractor_reads_clearance_and_citizenship(
    vocabulary: SkillVocabulary,
) -> None:
    text = (
        "This position requires an active TS/SCI security clearance with polygraph. "
        "US citizenship is required. Build models in Python. " + "Filler text. " * 30
    )
    output = await VocabularyExtractor(vocabulary).extract(
        title="ML Engineer", company="Gov", location="Ashburn, VA", description=text
    )
    assert output.requirements.requires_clearance is True
    assert output.requirements.requires_citizenship is True


async def test_vocabulary_extractor_never_invents_a_seniority(
    vocabulary: SkillVocabulary,
) -> None:
    """ "Senior" is not a number of years and a number of years is not a level."""
    output = await VocabularyExtractor(vocabulary).extract(
        title="Machine Learning Engineer",
        company="Example",
        location="Remote",
        description="Build models in Python and SQL. " * 20,
    )
    assert output.requirements.seniority is Seniority.UNSPECIFIED
    assert output.requirements.min_years_experience is None


def test_unknown_terms_feed_the_vocabulary_growth_queue(vocabulary: SkillVocabulary) -> None:
    """Without this the gap analytics reads empty forever."""
    terms = unknown_requirement_terms(
        "Required: Python, Kubeflow, ONNX, gRPC and Triton. We use Vertex.", vocabulary
    )
    assert "Kubeflow" in terms
    assert "ONNX" in terms
    assert "Python" not in terms, "a known skill is not an unknown term"
    assert not any(t.casefold() in {"required", "we", "and"} for t in terms)


def test_normalization_is_idempotent_and_keeps_unknowns(vocabulary: SkillVocabulary) -> None:
    raw = Requirements(
        required_skills=["Python", "PyTorch", "Kubeflow"],
        preferred_skills=["Go", "Python"],
        domain_tags=["mlops", "not_a_real_domain"],
        red_flags=["unpaid", "invented_flag"],
    )
    once = normalize_requirements(raw, vocabulary)
    assert once.required_skills == ["python", "pytorch"]
    assert once.preferred_skills == ["go"], "a preferred skill already required is dropped"
    assert "Kubeflow" in once.tech_stack
    assert once.domain_tags == ["mlops"]
    assert once.red_flags == ["unpaid"]
    assert normalize_requirements(once, vocabulary) == once


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("5+ years of experience in machine learning", (5, None)),
        ("3-5 years of professional experience", (3, 5)),
        ("Minimum 8 years of industry experience required", (8, None)),
        ("Bachelor's degree plus 1 year of experience", (1, None)),
        ("6 to 9 years of relevant experience", (6, 9)),
        ("At least 10 years experience leading teams", (10, None)),
        # A number of years that is not a requirement.
        ("We have delivered five years of double digit growth. 3+ years of experience.", (3, None)),
        ("Requires a 4 year degree and 2+ years of hands-on experience", (2, None)),
        ("You will own a 3 year product vision", (None, None)),
        ("Our two year roadmap is ambitious", (None, None)),
        ("No experience requirement is stated here", (None, None)),
    ],
)
def test_years_reads_the_requirement_and_not_the_first_number(
    text: str, expected: tuple[int | None, int | None]
) -> None:
    """The figure that decides whether a job reaches him has to be the right one.

    Postings are full of numbers of years that are not requirements. Reading a
    four year degree or five years of company growth as the experience bar was
    survivable while the ceiling sat at eight and almost nothing hit it. At four
    it decides what he sees.
    """
    assert _years(text) == expected


def test_requirements_model_rejects_unknown_fields() -> None:
    with pytest.raises(ValueError, match="Extra inputs are not permitted"):
        Requirements.model_validate({"required_skills": [], "invented_field": 1})


def test_requirements_model_repairs_a_reversed_year_range() -> None:
    """Descriptions do say "8 to 5 years". Do not lose the posting over a typo."""
    requirements = Requirements(min_years_experience=8, max_years_experience=5)
    assert requirements.min_years_experience == 5
    assert requirements.max_years_experience == 8


def test_the_llm_tool_schema_is_generated_from_the_model() -> None:
    """Hand writing a copy of the schema guarantees it falls out of date."""
    schema = AnthropicExtractor.tool_schema()
    properties = schema["input_schema"]["properties"]
    assert set(properties) == set(Requirements.model_fields)
    assert "$defs" not in str(schema), "enum definitions must be inlined"
    assert schema["name"] == "record_requirements"


@requires_db
async def test_extraction_is_cached_by_content_hash(
    session: AsyncSession, settings: Settings, vocabulary: SkillVocabulary
) -> None:
    """Two sources carrying the same description produce one extraction."""
    service = ExtractionService(CacheRepository(session), settings=settings, vocabulary=vocabulary)

    def posting(company: str) -> JobPosting:
        return normalize_posting(
            RawPosting(
                adapter="test",
                source_tier=SourceTier.ATS,
                fetched_at=__import__("datetime").datetime.now(__import__("datetime").UTC),
                company=company,
                title="Machine Learning Engineer",
                apply_url=f"https://boards.greenhouse.io/{company}/jobs/1",
                description_raw=FULL_DESCRIPTION,
            )
        )

    first = await service.requirements_for(posting("alpha"))
    assert first is not None
    assert service.stats.performed == 1

    second = await service.requirements_for(posting("beta"))
    assert second is not None
    assert service.stats.performed == 1
    assert service.stats.cached == 1
    assert first[0] == second[0]


@requires_db
async def test_a_snippet_is_never_sent_to_an_extractor(
    session: AsyncSession, settings: Settings, vocabulary: SkillVocabulary
) -> None:
    """Extracting from two lines produces confident nonsense."""
    import datetime as dt

    service = ExtractionService(CacheRepository(session), settings=settings, vocabulary=vocabulary)
    posting = normalize_posting(
        RawPosting(
            adapter="email_alerts",
            source_tier=SourceTier.EMAIL_ALERT,
            fetched_at=dt.datetime.now(dt.UTC),
            company="Example",
            title="ML Engineer",
            apply_url="https://www.linkedin.com/comm/jobs/view/1",
            description_raw="ML Engineer at Example, New York",
        )
    )
    assert await service.requirements_for(posting) is None
    assert service.stats.skipped_short == 1
    assert service.stats.performed == 0


def test_the_provider_is_chosen_by_configuration_not_by_guessing(
    settings: Settings, vocabulary: SkillVocabulary
) -> None:
    """Which extractor ran is a stored fact, never an inference."""
    from shortlist.db.repository import CacheRepository as Repo

    service = ExtractionService(Repo(cast("Any", None)), settings=settings, vocabulary=vocabulary)
    assert isinstance(service.provider, VocabularyExtractor)
    assert settings.extraction_is_llm_backed is False

    keyed = settings.model_copy(update={"anthropic_api_key": None})
    assert keyed.extraction_is_llm_backed is False
