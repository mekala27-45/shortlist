"""Scoring, including the golden set.

The golden set is the only real check on whether the fit score tracks the
user's judgement. Everything else here checks that a component does the
arithmetic it claims to.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
import yaml

from shortlist.dedupe.agency import AgencyList, classify_repost
from shortlist.extract.normalize import normalize_requirements
from shortlist.extract.providers import VocabularyExtractor
from shortlist.extract.vocabulary import load_vocabulary
from shortlist.normalize.posting import normalize_posting
from shortlist.schema.canonical import JobPosting
from shortlist.schema.enums import RemoteType, ScoreBand, SourceTier
from shortlist.schema.raw import RawPosting
from shortlist.schema.requirements import Requirements
from shortlist.score.candidate import load_candidate
from shortlist.score.config import load_filter_config, load_scoring_config
from shortlist.score.embeddings import Calibration, HashedLexicalEncoder, cosine
from shortlist.score.filters import apply_filters
from shortlist.score.scorer import ScoringInputs, score_posting
from tests.conftest import private_config

CONFIG = Path("config")
GOLDEN = Path("tests/golden/scorer_golden_set.yaml")
NOW = datetime(2026, 9, 14, 12, tzinfo=UTC)

# Bands each label is allowed to land in. "apply" must reach the prepared batch,
# "skip" must never reach it, and "maybe" is the honest middle.
ACCEPTABLE: dict[str, set[str]] = {
    "apply": {ScoreBand.TIER_A.value, ScoreBand.TIER_B.value},
    "maybe": {ScoreBand.TIER_B.value, ScoreBand.TIER_C.value},
    "skip": {ScoreBand.TIER_C.value, ScoreBand.ARCHIVE.value, "filtered"},
}
AGREEMENT_FLOOR = 0.80


@pytest.fixture(scope="module")
def scoring_parts() -> dict[str, Any]:
    vocabulary = load_vocabulary(CONFIG / "skills.yaml")
    return {
        "vocabulary": vocabulary,
        "config": load_scoring_config(CONFIG / "scoring.yaml"),
        "filters": load_filter_config(CONFIG / "filters.yaml"),
        "candidate": load_candidate(private_config("candidate")),
        "extractor": VocabularyExtractor(vocabulary),
        "encoder": HashedLexicalEncoder(384),
        "agencies": AgencyList.from_file(CONFIG / "agencies.yaml"),
    }


def _build(entry: dict[str, Any]) -> RawPosting:
    salary = entry.get("salary") or [None, None]
    return RawPosting(
        adapter="golden",
        source_tier=SourceTier.ATS,
        fetched_at=NOW,
        company=entry["company"],
        title=entry["title"],
        apply_url=f"https://boards.greenhouse.io/golden/jobs/{entry['id']}",
        location_raw=entry["location"],
        description_raw=entry["description"],
        posted_at=NOW - timedelta(days=int(entry.get("posted_days_ago", 5))),
        salary_min=salary[0],
        salary_max=salary[1],
        salary_currency="USD" if salary[0] else None,
        salary_period_raw="year" if salary[0] else None,
    )


def _score_set(
    entries: list[dict[str, Any]], parts: dict[str, Any]
) -> list[tuple[dict[str, Any], JobPosting, str]]:
    """Score the whole set the way the pipeline does: filter, then calibrate, then score.

    The semantic component ranks a posting inside a distribution. Scoring one
    posting against an empty distribution measures the rescale constants rather
    than the posting, so the set is scored as a batch exactly as a run is.
    """
    encoder = parts["encoder"]
    reference = encoder.encode(parts["candidate"].semantic_profile)

    prepared: list[tuple[dict[str, Any], JobPosting, Any]] = []
    results: list[tuple[dict[str, Any], JobPosting, str]] = []

    for entry in entries:
        posting = normalize_posting(_build(entry), now=NOW)
        output = asyncio.run(
            parts["extractor"].extract(
                title=posting.title,
                company=posting.company_raw,
                location=posting.location.display,
                description=posting.description_raw,
            )
        )
        # Exactly what the pipeline does: an extractor emits whatever the
        # description called a skill, and normalization folds it onto the
        # canonical ids the scorer compares.
        posting.requirements = normalize_requirements(output.requirements, parts["vocabulary"])
        # The pipeline flags agency reposts before filtering, and the flag is
        # what keeps a staffing firm's copy of someone else's requisition out of
        # the prepared batch.
        if parts["agencies"].matches(posting.company_raw):
            posting.is_agency_repost = classify_repost(posting, [], parts["agencies"]).is_repost
        outcome = apply_filters(posting, parts["filters"], now=NOW)
        if outcome.rejected:
            results.append((entry, posting, "filtered"))
            continue
        prepared.append((entry, posting, outcome))

    similarities = {
        posting.id: cosine(encoder.encode(posting.description_raw), reference)
        for _entry, posting, _outcome in prepared
    }
    calibration = Calibration.from_batch("test", list(similarities.values()))

    for entry, posting, outcome in prepared:
        posting.score = score_posting(
            posting,
            ScoringInputs(
                candidate=parts["candidate"],
                config=parts["config"],
                vocabulary=parts["vocabulary"],
                calibration=calibration,
                semantic_similarity=similarities[posting.id],
            ),
            flags=outcome.flags,
        )
        results.append((entry, posting, posting.score.band.value))
    return results


@pytest.fixture(scope="module")
def golden_results(scoring_parts: dict[str, Any]) -> list[tuple[dict[str, Any], JobPosting, str]]:
    data = yaml.safe_load(GOLDEN.read_text(encoding="utf-8"))
    assert len(data["postings"]) >= 30, (
        "the golden set needs at least thirty postings to mean anything"
    )
    return _score_set(data["postings"], scoring_parts)


def test_golden_set_bands_agree_with_the_labels(
    golden_results: list[tuple[dict[str, Any], JobPosting, str]],
) -> None:
    disagreements: list[str] = []
    for entry, posting, band in golden_results:
        if band not in ACCEPTABLE[entry["label"]]:
            score = f"{posting.score.total:.0f}" if posting.score else "filtered"
            disagreements.append(
                f"{entry['id']} {entry['company']} {entry['title']!r}: "
                f"labeled {entry['label']}, scored {score} -> {band}"
            )

    agreement = 1 - len(disagreements) / len(golden_results)
    assert agreement >= AGREEMENT_FLOOR, (
        f"band agreement {agreement:.0%} is below the {AGREEMENT_FLOOR:.0%} floor.\n"
        + "\n".join(disagreements)
    )


def _reaches_prepared_batch(posting: JobPosting, band: str) -> bool:
    """What /jobs/today actually returns.

    Band alone is not the gate: agency reposts are excluded by the query that
    builds the batch, which is why the flag exists rather than a rejection.
    """
    return band in {ScoreBand.TIER_A.value, ScoreBand.TIER_B.value} and not posting.is_agency_repost


def test_no_skip_labeled_posting_reaches_the_prepared_batch(
    golden_results: list[tuple[dict[str, Any], JobPosting, str]],
) -> None:
    """A false positive costs an application. This is the expensive direction."""
    leaked = [
        f"{entry['id']} {entry['company']} {entry['title']} -> {band}"
        for entry, posting, band in golden_results
        if entry["label"] == "skip" and _reaches_prepared_batch(posting, band)
    ]
    assert not leaked, "skip-labeled postings reached the prepared batch:\n" + "\n".join(leaked)


def test_a_staffing_firm_posting_is_flagged_rather_than_scored_out(
    golden_results: list[tuple[dict[str, Any], JobPosting, str]],
) -> None:
    """Flagged, not deleted, and kept out of the batch by the flag.

    The heuristic will be wrong sometimes, and a deleted row cannot be inspected
    when it is.
    """
    agency = next(
        (p for e, p, _b in golden_results if e["id"] == "g25"),
        None,
    )
    assert agency is not None
    assert agency.is_agency_repost is True
    assert agency.score is not None, "flagged, not rejected: it still carries a score"


def test_every_apply_labeled_posting_outscores_every_skip_labeled_one(
    golden_results: list[tuple[dict[str, Any], JobPosting, str]],
) -> None:
    """Rank order matters more than the absolute numbers.

    The bands can be retuned in an afternoon. An ordering that puts a sales role
    above a pricing role means the components are measuring the wrong thing.
    """
    applies = [p.score.total for e, p, b in golden_results if e["label"] == "apply" and p.score]
    skips = [p.score.total for e, p, b in golden_results if e["label"] == "skip" and p.score]
    assert applies, "no apply-labeled postings survived the filters"
    assert min(applies) > max(skips, default=0.0)


# --- Component behaviour --------------------------------------------------


def _posting(**kwargs: Any) -> JobPosting:
    base = {
        "adapter": "test",
        "source_tier": SourceTier.ATS,
        "fetched_at": NOW,
        "company": "Example",
        "title": "Machine Learning Engineer",
        "apply_url": "https://boards.greenhouse.io/example/jobs/1",
        "location_raw": "Remote - US",
        "description_raw": "Python and SQL. " * 40,
        "posted_at": NOW - timedelta(days=3),
    }
    base.update(kwargs)
    return normalize_posting(RawPosting(**base), now=NOW)


def _inputs(parts: dict[str, Any], **overrides: Any) -> ScoringInputs:
    defaults: dict[str, Any] = {
        "candidate": parts["candidate"],
        "config": parts["config"],
        "vocabulary": parts["vocabulary"],
        "calibration": Calibration("test", [], 0),
        "semantic_similarity": 0.3,
    }
    defaults.update(overrides)
    return ScoringInputs(**defaults)


def test_scorer_receives_canonical_skill_ids_not_labels(scoring_parts: dict[str, Any]) -> None:
    """Thirty points of the score depend on this and its failure is silent.

    An extractor emits "PyTorch"; the candidate profile holds "pytorch". Without
    normalization in between, coverage reads zero on every posting and nothing
    errors.
    """
    posting = _posting()
    raw = Requirements(required_skills=["Python", "SQL", "PyTorch"])
    posting.requirements = normalize_requirements(raw, scoring_parts["vocabulary"])
    assert posting.requirements.required_skills == ["python", "sql", "pytorch"]

    component = next(
        c
        for c in score_posting(posting, _inputs(scoring_parts)).components
        if c.name == "skill_coverage"
    )
    assert component.points > 0


def test_every_component_is_stored_with_its_points(scoring_parts: dict[str, Any]) -> None:
    posting = _posting()
    posting.requirements = Requirements(required_skills=["python", "sql", "pytorch"])
    score = score_posting(posting, _inputs(scoring_parts))

    names = {c.name for c in score.components}
    assert names == {
        "title_match",
        "skill_coverage",
        "semantic_fit",
        "seniority_fit",
        "domain_bonus",
        "company_signal",
    }
    assert abs(sum(c.points for c in score.components) - score.total) < 0.05
    assert all(c.detail for c in score.components), "every component must explain itself"


def test_missing_skills_are_stored_because_they_are_the_actionable_part(
    scoring_parts: dict[str, Any],
) -> None:
    posting = _posting()
    posting.requirements = Requirements(
        required_skills=["python", "sql", "ray", "dagster", "kubernetes"]
    )
    score = score_posting(posting, _inputs(scoring_parts))
    assert "Ray" in score.missing_skills
    assert "Python" in score.matched_skills


def test_skill_coverage_falls_back_to_neutral_when_extraction_found_almost_nothing(
    scoring_parts: dict[str, Any],
) -> None:
    """Reporting 0 or 100 from two extracted skills is worse than admitting ignorance."""
    posting = _posting()
    posting.requirements = Requirements(required_skills=["python"])
    component = next(
        c
        for c in score_posting(posting, _inputs(scoring_parts)).components
        if c.name == "skill_coverage"
    )
    assert "neutral" in component.detail


def test_seniority_is_a_curve_not_a_cliff(scoring_parts: dict[str, Any]) -> None:
    def seniority_points(years: int) -> float:
        posting = _posting()
        posting.requirements = Requirements(min_years_experience=years)
        return next(
            c
            for c in score_posting(posting, _inputs(scoring_parts)).components
            if c.name == "seniority_fit"
        ).points

    assert seniority_points(4) > seniority_points(6) > seniority_points(8)
    assert seniority_points(6) > 0, "six years against four is a penalty, not a rejection"


def test_a_phd_gated_research_title_is_penalised(scoring_parts: dict[str, Any]) -> None:
    plain = _posting(title="Research Scientist, Machine Learning")
    gated = _posting(title="Research Scientist, Machine Learning (PhD)")
    for p in (plain, gated):
        p.requirements = Requirements(required_skills=["python", "pytorch", "sql"])
    plain_points = next(
        c
        for c in score_posting(plain, _inputs(scoring_parts)).components
        if c.name == "title_match"
    ).points
    gated_points = next(
        c
        for c in score_posting(gated, _inputs(scoring_parts)).components
        if c.name == "title_match"
    ).points
    assert gated_points < plain_points


def test_semantic_component_uses_the_percentile_once_calibrated(
    scoring_parts: dict[str, Any],
) -> None:
    posting = _posting()
    posting.requirements = Requirements(required_skills=["python", "sql", "pytorch"])
    samples = [i / 200 for i in range(200)]
    calibrated = Calibration("test", samples, len(samples))

    component = next(
        c
        for c in score_posting(
            posting, _inputs(scoring_parts, calibration=calibrated, semantic_similarity=0.5)
        ).components
        if c.name == "semantic_fit"
    )
    assert "postings seen" in component.detail
    assert component.raw == pytest.approx(0.5, abs=0.02)


def test_a_partial_posting_never_reaches_the_prepared_batch(
    scoring_parts: dict[str, Any],
) -> None:
    """Preparing an application from a two line snippet produces a worse application."""
    posting = _posting(description_raw="ML Engineer at Example, New York")
    posting.requirements = Requirements(
        required_skills=["python", "sql", "pytorch", "mlflow"],
        domain_tags=["mlops", "platform"],
    )
    score = score_posting(posting, _inputs(scoring_parts, semantic_similarity=0.9))
    assert score.band is not ScoreBand.TIER_A
    assert "snippet" in score.band_reason


def test_the_explanation_names_the_strongest_matches_and_the_gaps(
    scoring_parts: dict[str, Any],
) -> None:
    posting = _posting()
    posting.requirements = Requirements(
        required_skills=["python", "sql", "pytorch", "ray"], domain_tags=["pricing"]
    )
    explanation = score_posting(posting, _inputs(scoring_parts)).explanation
    assert "Strongest:" in explanation
    assert "Missing:" in explanation
    assert "/100" in explanation


def test_scoring_weights_must_sum_to_one_hundred(tmp_path: Path) -> None:
    bad = tmp_path / "scoring.yaml"
    bad.write_text(
        "scorer_version: '1'\nweights: {title_match: 50, skill_coverage: 20}\n"
        "bands: {tier_a: 80, tier_b: 65, tier_c: 50}\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="sum to 70"):
        load_scoring_config(bad)


def test_band_thresholds_must_descend(tmp_path: Path) -> None:
    bad = tmp_path / "scoring.yaml"
    bad.write_text(
        "scorer_version: '1'\nweights: {title_match: 100}\n"
        "bands: {tier_a: 50, tier_b: 65, tier_c: 80}\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="must descend"):
        load_scoring_config(bad)


def test_hashed_encoder_is_deterministic_and_normalized() -> None:
    encoder = HashedLexicalEncoder(384)
    first = encoder.encode("python sql pytorch mlflow databricks")
    second = encoder.encode("python sql pytorch mlflow databricks")
    assert first == second
    assert abs(sum(x * x for x in first) - 1.0) < 1e-9
    assert cosine(first, encoder.encode("sales quota territory enterprise")) < 0.35
    assert encoder.encode("") == [0.0] * 384


# --- the salary floor -----------------------------------------------------
#
# The rule ships disabled: Ajay wants every matching role in front of him and
# will judge the money himself. So these build their own config with it on,
# rather than leaning on the shipped file, which would make them a statement
# about his current preference instead of about the rule.


@pytest.fixture
def floor_enabled(tmp_path: Path) -> Any:
    source = yaml.safe_load((CONFIG / "filters.yaml").read_text(encoding="utf-8"))
    for rule in source["rules"]:
        if rule["id"] == "salary_below_floor":
            rule["enabled"] = True
    path = tmp_path / "filters.yaml"
    path.write_text(yaml.safe_dump(source), encoding="utf-8")
    return load_filter_config(path)


def _salaried(minimum: float | None, maximum: float | None) -> JobPosting:
    """A posting carrying a published annual compensation band."""
    from shortlist.schema.canonical import Salary
    from shortlist.schema.enums import SalaryPeriod

    posting = _posting()
    posting.salary = Salary(
        minimum=minimum, maximum=maximum, currency="USD", period=SalaryPeriod.YEAR
    )
    return posting


def test_the_salary_floor_ships_switched_off() -> None:
    """Deliberate, and the reason is in the config file beside it.

    Asserted so that turning it on is a decision somebody makes rather than
    something that happens to a config file in passing.
    """
    config = load_filter_config(CONFIG / "filters.yaml")
    rule = next(r for r in config.rules if r.id == "salary_below_floor")
    assert rule.enabled is False


@pytest.mark.parametrize(
    ("low", "high", "rejected"),
    [
        (60_000, 80_000, True),
        (70_000, 89_999, True),
        (80_000, 130_000, False),
        (150_000, 200_000, False),
        (95_000, None, False),
        (85_000, None, True),
    ],
    ids=["well under", "just under", "straddles", "well over", "open ended ok", "open ended low"],
)
def test_the_salary_floor_judges_the_top_of_the_band(
    low: float | None, high: float | None, rejected: bool, floor_enabled: Any
) -> None:
    """A range that starts low and ends well is a job worth having.

    Judging the bottom would throw out 80k to 130k roles, which is a large part
    of the market he is actually in, because the opening number is a negotiating
    position rather than the offer.
    """
    outcome = apply_filters(_salaried(low, high), floor_enabled, now=NOW)
    hit = outcome.rejected_by is not None and outcome.rejected_by.rule == "salary_below_floor"
    assert hit is rejected


def test_a_posting_with_no_salary_is_never_rejected_for_it(floor_enabled: Any) -> None:
    """Most postings publish nothing, and silence is not a low number.

    Rejecting the silent ones would remove most of the market, which is the
    opposite of what a floor is for.
    """
    posting = _posting()
    assert posting.salary is None or not posting.salary.is_posted
    outcome = apply_filters(posting, floor_enabled, now=NOW)
    assert outcome.rejected_by is None or outcome.rejected_by.rule != "salary_below_floor"


# --- US only --------------------------------------------------------------


def _located(raw: str, remote: bool) -> JobPosting:
    posting = _posting(location_raw=raw)
    if remote:
        posting.location = posting.location.model_copy(update={"remote_type": RemoteType.REMOTE})
    return posting


@pytest.mark.parametrize(
    ("location", "remote", "rejected"),
    [
        ("Berlin, Germany", True, True),
        ("Berlin, Germany", False, True),
        ("London, United Kingdom", True, True),
        ("Toronto, Canada", True, True),
        ("Bangalore, India", True, True),
        ("New York, NY", True, False),
        ("San Francisco, CA", False, False),
        ("San Juan, Puerto Rico", True, False),
        ("Remote", True, False),
        ("", True, False),
    ],
    ids=[
        "remote germany",
        "onsite germany",
        "remote uk",
        "remote canada",
        "remote india",
        "remote us",
        "onsite us",
        "puerto rico",
        "bare remote",
        "unparsed",
    ],
)
def test_only_us_roles_survive(
    location: str, remote: bool, rejected: bool, scoring_parts: dict[str, Any]
) -> None:
    """A remote job in Berlin used to sail through.

    The commute rule returns early for anything remote, so it only ever saw
    onsite roles and a fully remote foreign posting was never examined. Both
    halves matter here: the foreign ones go, and a posting whose country nobody
    could parse stays, because most postings name no country and a parser gap is
    not evidence of a foreign job.
    """
    outcome = apply_filters(_located(location, remote), scoring_parts["filters"], now=NOW)
    # Asserted on the outcome rather than on which rule fired. An onsite job in
    # Germany is caught by the commute rule first and the first rejection wins,
    # so naming a rule here would be testing the order of a list rather than
    # whether a foreign job can reach him.
    location_rules = {"work_outside_us", "onsite_outside_commute"}
    blocked = outcome.rejected_by is not None and outcome.rejected_by.rule in location_rules
    assert blocked is rejected


# --- the recruiter fold -------------------------------------------------------


def test_the_recruiter_fold_accounts_for_every_component_and_sums_to_the_total() -> None:
    """Four dimensions, six components, one total, and nothing dropped."""
    from shortlist.score.recruiter import DIMENSIONS, fold

    components = [
        {"name": "title_match", "weight": 25, "points": 25.0, "detail": "title maps"},
        {"name": "skill_coverage", "weight": 30, "points": 24.0, "detail": "8 of 10"},
        {"name": "semantic_fit", "weight": 20, "points": 15.5, "detail": "0.71"},
        {"name": "seniority_fit", "weight": 10, "points": 10.0, "detail": "asks 3"},
        {"name": "domain_bonus", "weight": 10, "points": 5.0, "detail": "pricing"},
        {"name": "company_signal", "weight": 5, "points": 2.5, "detail": "watchlist"},
    ]
    score = {
        "total": 82.0,
        "components": components,
        "missing_skills": ["kafka", "kubernetes", "dbt", "airflow", "terraform", "go", "rust"],
    }
    folded = fold(score)
    assert folded is not None
    assert folded.total == 82.0
    assert sum(d.points for d in folded.dimensions) == 82.0
    assert sum(d.available for d in folded.dimensions) == 100.0
    assert [d.key for d in folded.dimensions] == [key for key, _, _ in DIMENSIONS]
    by_key = {d.key: d for d in folded.dimensions}
    assert by_key["technical_fit"].points == 39.5
    assert by_key["technical_fit"].available == 50.0
    assert by_key["keyword_alignment"].points == 25.0
    assert folded.missing_keywords == ("kafka", "kubernetes", "dbt", "airflow", "terraform")


def test_the_recruiter_fold_refuses_a_component_it_does_not_know() -> None:
    """A new component that folds nowhere would silently vanish from the view."""
    from shortlist.score.recruiter import fold

    score = {"total": 5.0, "components": [{"name": "novelty", "weight": 5, "points": 5.0}]}
    with pytest.raises(ValueError, match="not folded"):
        fold(score)


def test_an_unscored_posting_has_no_recruiter_view() -> None:
    from shortlist.score.recruiter import fold

    assert fold(None) is None
    assert fold({}) is None
    assert fold({"components": []}) is None
