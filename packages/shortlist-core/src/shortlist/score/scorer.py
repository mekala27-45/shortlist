"""The weighted fit score.

Six components, every one stored with its raw value, its weight, the points it
contributed and a line of detail. The dashboard renders those as a bar per
component, and the stored explanation is the field you will read more than any
other in this system.

Nothing here is magic and nothing here is tuned against a benchmark, because
there is no benchmark for one person's job search. The weights in
config/scoring.yaml are a starting position; the golden set in the tests is what
tells you whether they track your judgement, and it needs relabelling as the
search progresses.
"""

from __future__ import annotations

from dataclasses import dataclass

from shortlist.extract.vocabulary import SkillVocabulary
from shortlist.logging_setup import get_logger
from shortlist.normalize.title import extract_seniority, mentions_phd_requirement
from shortlist.schema.canonical import FilterVerdict, JobPosting, Score, ScoreComponent
from shortlist.schema.enums import ScoreBand, Seniority
from shortlist.schema.requirements import Requirements
from shortlist.score.candidate import CandidateProfile
from shortlist.score.config import ScoringConfig
from shortlist.score.embeddings import Calibration

log = get_logger(__name__)


@dataclass(slots=True)
class ScoringInputs:
    """Everything the scorer needs that is not on the posting."""

    candidate: CandidateProfile
    config: ScoringConfig
    vocabulary: SkillVocabulary
    calibration: Calibration
    semantic_similarity: float = 0.0
    is_target_company: bool = False


def score_posting(
    posting: JobPosting, inputs: ScoringInputs, *, flags: list[FilterVerdict] | None = None
) -> Score:
    """Produce the stored score for one posting."""
    config = inputs.config
    requirements = posting.requirements

    title = _title_component(posting, config)
    coverage, matched, missing = _skill_component(posting, inputs)
    semantic = _semantic_component(inputs)
    seniority = _seniority_component(posting, requirements, config)
    domain = _domain_component(requirements, inputs)
    company = _company_component(posting, inputs)

    components = [title, coverage, semantic, seniority, domain, company]
    total = round(sum(c.points for c in components), 2)
    band = config.band_for(total)

    # A posting that is still a snippet after enrichment is not tailorable. Its
    # score is built mostly from its title, and preparing an application from a
    # two line summary produces a worse application than not preparing one.
    # The band is capped so it stays visible on the dashboard and never enters
    # the prepared batch, and the reason says why.
    capped = False
    if not posting.has_full_description and band in {ScoreBand.TIER_A, ScoreBand.TIER_B}:
        band = ScoreBand.TIER_C
        capped = True

    strongest = [c.detail for c in sorted(components, key=lambda c: -c.points)[:3] if c.detail]
    missing_labels = [inputs.vocabulary.label(s) for s in missing]

    return Score(
        total=max(0.0, min(100.0, total)),
        band=band,
        components=components,
        matched_skills=[inputs.vocabulary.label(s) for s in matched],
        missing_skills=missing_labels,
        strongest_matches=strongest,
        band_reason=_band_reason(band, total, config, posting, capped=capped),
        flags=list(flags or []),
        scorer_version=config.scorer_version,
    )


# --- Components -----------------------------------------------------------


def _title_component(posting: JobPosting, config: ScoringConfig) -> ScoreComponent:
    weight = config.weights.get("title_match", 25.0)
    role = posting.title_normalized
    raw = config.title_scores.get(role, config.title_scores.get("other", 0.3))

    detail_bits = [f"title maps to {role.replace('_', ' ')}"]
    if role == "research_scientist" and mentions_phd_requirement(posting.title):
        penalty = config.title_penalties.get("phd_gated_research", 1.0)
        raw *= penalty
        detail_bits.append("gated on a doctorate")
    if role == "data_analyst":
        raw *= config.title_penalties.get("pure_analyst", 1.0)
        detail_bits.append("analyst track")

    raw = max(0.0, min(1.0, raw))
    return ScoreComponent(
        name="title_match",
        weight=weight,
        raw=raw,
        points=round(raw * weight, 2),
        detail=", ".join(detail_bits),
    )


def _skill_component(
    posting: JobPosting, inputs: ScoringInputs
) -> tuple[ScoreComponent, list[str], list[str]]:
    """Matched required skills over total required skills.

    The most actionable number in the system, which is why the unmatched list is
    stored rather than only the ratio. A posting scoring 62 because it wants Ray
    and Kubeflow tells you something a 62 on its own does not.
    """
    settings = inputs.config.skill_coverage
    weight = inputs.config.weights.get("skill_coverage", 30.0)
    requirements = posting.requirements

    if requirements is None:
        neutral = float(settings.get("neutral_value", 0.55))
        return (
            ScoreComponent(
                name="skill_coverage",
                weight=weight,
                raw=neutral,
                points=round(neutral * weight, 2),
                detail="no requirements extracted, scored neutral",
            ),
            [],
            [],
        )

    cap = int(settings.get("max_required_considered", 15))
    minimum = int(settings.get("min_required_for_signal", 3))
    preferred_weight = float(settings.get("preferred_weight", 0.35))

    required = requirements.required_skills[:cap]
    preferred = requirements.preferred_skills[:cap]

    if len(required) < minimum:
        neutral = float(settings.get("neutral_value", 0.55))
        # Fall back to preferred skills when a posting listed only those.
        if preferred:
            earned = sum(inputs.candidate.coverage_weight(s) for s in preferred)
            raw = earned / len(preferred)
            detail = f"only preferred skills listed, {_pct(raw)} covered"
        else:
            raw = neutral
            detail = f"only {len(required)} required skills extracted, scored neutral"
        matched_ids = [s for s in preferred if inputs.candidate.coverage_weight(s) > 0]
        missing_ids = [s for s in preferred if inputs.candidate.coverage_weight(s) == 0]
        return (
            ScoreComponent(
                name="skill_coverage",
                weight=weight,
                raw=max(0.0, min(1.0, raw)),
                points=round(max(0.0, min(1.0, raw)) * weight, 2),
                detail=detail,
            ),
            matched_ids,
            missing_ids,
        )

    required_earned = sum(inputs.candidate.coverage_weight(s) for s in required)
    required_total = float(len(required))
    preferred_earned = sum(inputs.candidate.coverage_weight(s) for s in preferred)
    preferred_total = float(len(preferred))

    numerator = required_earned + preferred_weight * preferred_earned
    denominator = required_total + preferred_weight * preferred_total
    raw = numerator / denominator if denominator else 0.0
    raw = max(0.0, min(1.0, raw))

    matched_ids = [s for s in required if inputs.candidate.coverage_weight(s) > 0]
    missing_ids = [s for s in required if inputs.candidate.coverage_weight(s) == 0]

    detail = (
        f"{len(matched_ids)} of {len(required)} required skills matched"
        if required
        else "no required skills"
    )
    if missing_ids:
        labels = ", ".join(inputs.vocabulary.label(s) for s in missing_ids[:3])
        detail += f", missing {labels}"

    return (
        ScoreComponent(
            name="skill_coverage",
            weight=weight,
            raw=raw,
            points=round(raw * weight, 2),
            detail=detail,
        ),
        matched_ids,
        missing_ids,
    )


def _semantic_component(inputs: ScoringInputs) -> ScoreComponent:
    """Cosine similarity, rescaled against the observed distribution.

    Raw cosine against one resume clusters in a narrow band, so using it
    directly makes the component nearly constant and therefore useless. The
    percentile within everything this system has seen is what carries signal.
    Until enough observations exist, the raw value is linearly rescaled between
    a configured floor and ceiling and the detail line says so.
    """
    weight = inputs.config.weights.get("semantic_fit", 20.0)
    settings = inputs.config.semantic
    similarity = inputs.semantic_similarity
    threshold = int(settings.get("min_samples_for_percentile", 60))

    if inputs.calibration.ready:
        raw = inputs.calibration.percentile(similarity)
        scope = (
            f"{inputs.calibration.count} postings seen"
            if inputs.calibration.count >= threshold
            else f"{inputs.calibration.count} postings in this run"
        )
        detail = f"resume similarity {similarity:.2f}, {_pct(raw)} of {scope}"
    else:
        # Last resort: a single posting with no distribution to rank it in.
        # The bounds are encoder specific and are the weakest part of this
        # component, which is why the batch calibration above exists.
        floor = float(settings.get("cold_start_floor", 0.05))
        ceiling = float(settings.get("cold_start_ceiling", 0.55))
        span = max(ceiling - floor, 1e-6)
        raw = (similarity - floor) / span
        detail = f"resume similarity {similarity:.2f}, no distribution to rank it against"

    raw = max(0.0, min(1.0, raw))
    return ScoreComponent(
        name="semantic_fit", weight=weight, raw=raw, points=round(raw * weight, 2), detail=detail
    )


def _seniority_component(
    posting: JobPosting, requirements: Requirements | None, config: ScoringConfig
) -> ScoreComponent:
    """Required years against the candidate's, as a soft curve rather than a cliff."""
    weight = config.weights.get("seniority_fit", 10.0)
    settings = config.seniority
    candidate_years = int(settings.get("candidate_years", 4))
    over = float(settings.get("penalty_per_year_over", 0.18))
    under = float(settings.get("penalty_per_year_under", 0.10))

    required_years = requirements.min_years_experience if requirements else None
    if required_years is None:
        level = (
            requirements.seniority
            if requirements and requirements.seniority is not Seniority.UNSPECIFIED
            else extract_seniority(posting.title)
        )
        raw = config.seniority_score(level)
        detail = f"no years stated, seniority reads as {level.value}"
    else:
        gap = required_years - candidate_years
        penalty = (gap * over) if gap > 0 else (abs(gap) * under)
        raw = max(0.0, 1.0 - penalty)
        if gap > 0:
            detail = f"asks for {required_years} years against {candidate_years}"
        elif gap < 0:
            detail = f"asks for {required_years} years, below the {candidate_years} on hand"
        else:
            detail = f"asks for exactly {candidate_years} years"

    raw = max(0.0, min(1.0, raw))
    return ScoreComponent(
        name="seniority_fit", weight=weight, raw=raw, points=round(raw * weight, 2), detail=detail
    )


def _domain_component(requirements: Requirements | None, inputs: ScoringInputs) -> ScoreComponent:
    weight = inputs.config.weights.get("domain_bonus", 10.0)
    if requirements is None or not requirements.domain_tags:
        return ScoreComponent(
            name="domain_bonus", weight=weight, raw=0.0, points=0.0, detail="no domain identified"
        )

    scored = [(tag, inputs.config.domain_bonus.get(tag, 0.0)) for tag in requirements.domain_tags]
    scored = [pair for pair in scored if pair[1] > 0]
    if not scored:
        return ScoreComponent(
            name="domain_bonus",
            weight=weight,
            raw=0.0,
            points=0.0,
            detail=f"domains {', '.join(requirements.domain_tags[:3])} carry no bonus",
        )

    scored.sort(key=lambda pair: -pair[1])
    # The best domain carries the component; a second relevant domain adds a
    # third of its value. Summing them outright would let a posting tagged with
    # six weak domains beat one squarely in the target area.
    raw = scored[0][1] + sum(value for _, value in scored[1:3]) / 3.0
    raw = max(0.0, min(1.0, raw))
    top = ", ".join(tag.replace("_", " ") for tag, _ in scored[:2])
    return ScoreComponent(
        name="domain_bonus",
        weight=weight,
        raw=raw,
        points=round(raw * weight, 2),
        detail=f"domain match on {top}",
    )


def _company_component(posting: JobPosting, inputs: ScoringInputs) -> ScoreComponent:
    """Signals that the employer is serious and the description was written by someone who does the work."""
    weight = inputs.config.weights.get("company_signal", 5.0)
    settings = inputs.config.company_signal
    raw = 0.0
    reasons: list[str] = []

    if posting.salary.is_posted:
        raw += float(settings.get("salary_posted", 0.35))
        reasons.append("salary posted")

    signals = [str(s).casefold() for s in settings.get("engineered_signals", [])]
    lowered = posting.description_raw.casefold()
    hits = sum(1 for signal in signals if signal in lowered)
    if hits >= 3:
        raw += float(settings.get("description_reads_engineered", 0.3))
        reasons.append(f"description names its stack and problems ({hits} signals)")

    if inputs.is_target_company:
        raw += float(settings.get("known_target_company", 0.2))
        reasons.append("on the watchlist")

    if len(posting.description_raw) > 1500:
        raw += float(settings.get("size_in_band", 0.15))
        reasons.append("substantial description")

    raw = max(0.0, min(1.0, raw))
    return ScoreComponent(
        name="company_signal",
        weight=weight,
        raw=raw,
        points=round(raw * weight, 2),
        detail=", ".join(reasons) or "no company signals",
    )


def _band_reason(
    band: object, total: float, config: ScoringConfig, posting: JobPosting, *, capped: bool = False
) -> str:
    thresholds = config.bands
    if capped:
        return (
            f"Scored {total:.0f} but the description is still a snippet from "
            f"{posting.source}, so the band is held at tier C. Nothing is prepared from a "
            "truncated description. Enrich it by resolving the employer's board, or open "
            "the listing and apply by hand."
        )
    match band:
        case ScoreBand.TIER_A:
            return (
                f"At or above {thresholds.get('tier_a', 80):.0f}, so full tailoring, a custom "
                "letter and a company research note. Hold for careful review."
            )
        case ScoreBand.TIER_B:
            return (
                f"Between {thresholds.get('tier_b', 65):.0f} and "
                f"{thresholds.get('tier_a', 80):.0f}, so standard tailoring and a template "
                "letter, reviewed in a batch."
            )
        case ScoreBand.TIER_C:
            return (
                f"Between {thresholds.get('tier_c', 50):.0f} and "
                f"{thresholds.get('tier_b', 65):.0f}. Watchlist only, nothing prepared."
            )
        case _:
            gap = thresholds.get("tier_c", 50) - total
            return (
                f"Below {thresholds.get('tier_c', 50):.0f} by {gap:.0f} points. Archived, "
                f"kept for the analytics. {posting.title_normalized.replace('_', ' ')} role."
            )


def _pct(value: float) -> str:
    return f"{value * 100:.0f}%"
