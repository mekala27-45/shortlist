"""Folding extracted requirements onto the vocabulary.

A pure function of the requirements and the vocabulary, deliberately separate
from the service that caches extractions. The scorer compares canonical skill
ids; an extractor emits whatever a job description called the skill. If those
two ever meet without this function in between, skill coverage silently reads
zero for every posting and thirty points of a hundred point score go missing
without an error anywhere.
"""

from __future__ import annotations

from shortlist.extract.vocabulary import SkillVocabulary
from shortlist.schema.requirements import KNOWN_DOMAIN_TAGS, KNOWN_RED_FLAGS, Requirements


def normalize_requirements(
    requirements: Requirements, vocabulary: SkillVocabulary
) -> Requirements:
    """Canonical skill ids, closed vocabularies, unknown terms preserved.

    Idempotent: running it twice is the same as running it once, because a
    canonical id maps to itself.

    Skill strings the vocabulary does not know are not discarded. They move to
    ``tech_stack``, which is what feeds the vocabulary growth queue on the
    dashboard and is how config/skills.yaml is meant to grow.
    """
    required, unmatched_required = vocabulary.normalize_all(requirements.required_skills)
    preferred, unmatched_preferred = vocabulary.normalize_all(requirements.preferred_skills)
    stack, unmatched_stack = vocabulary.normalize_all(requirements.tech_stack)

    unknown = _dedupe([*unmatched_required, *unmatched_preferred, *unmatched_stack])

    return requirements.model_copy(
        update={
            "required_skills": required,
            "preferred_skills": [p for p in preferred if p not in required],
            "tech_stack": _dedupe([*stack, *unknown]),
            "domain_tags": [
                t
                for t in (d.strip().casefold() for d in requirements.domain_tags)
                if t in KNOWN_DOMAIN_TAGS
            ],
            "red_flags": [
                f
                for f in (r.strip().casefold() for r in requirements.red_flags)
                if f in KNOWN_RED_FLAGS
            ],
        }
    )


def _dedupe(values: list[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for value in values:
        key = value.casefold()
        if key and key not in seen:
            seen.add(key)
            out.append(value)
    return out
