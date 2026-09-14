"""ATS keyword coverage, before tailoring and after.

The only honest way to know whether tailoring is doing anything is to measure
the thing tailoring is supposed to move, and then to look at that number against
response rate rather than assuming the arrow points the right way. This module
produces the number. The analytics page is where it earns its keep.

Coverage is computed against the same controlled vocabulary the scorer uses, so
a posting that asks for "Torch" and a resume that says "PyTorch" count as a
match here exactly as they do there. Counting raw strings instead would make
tailoring look worse than it is and make the two numbers incomparable.
"""

from __future__ import annotations

from dataclasses import dataclass

from shortlist.extract.vocabulary import SkillVocabulary
from shortlist.schema.requirements import Requirements


@dataclass(frozen=True, slots=True)
class KeywordCoverage:
    matched: tuple[str, ...]
    missing: tuple[str, ...]
    required_matched: tuple[str, ...]
    required_missing: tuple[str, ...]

    @property
    def total(self) -> int:
        return len(self.matched) + len(self.missing)

    @property
    def ratio(self) -> float:
        return len(self.matched) / self.total if self.total else 0.0

    @property
    def required_ratio(self) -> float:
        total = len(self.required_matched) + len(self.required_missing)
        return len(self.required_matched) / total if total else 0.0

    def as_dict(self) -> dict[str, object]:
        return {
            "matched": list(self.matched),
            "missing": list(self.missing),
            "required_matched": list(self.required_matched),
            "required_missing": list(self.required_missing),
            "ratio": round(self.ratio, 4),
            "required_ratio": round(self.required_ratio, 4),
        }


def coverage(
    resume_text: str, requirements: Requirements | None, vocabulary: SkillVocabulary
) -> KeywordCoverage:
    """Which of the posting's named skills a given resume text actually contains."""
    if requirements is None:
        return KeywordCoverage((), (), (), ())

    present = set(vocabulary.mentioned_in(resume_text))
    required = list(requirements.required_skills)
    preferred = [s for s in requirements.preferred_skills if s not in set(required)]

    required_matched = tuple(s for s in required if s in present)
    required_missing = tuple(s for s in required if s not in present)
    preferred_matched = tuple(s for s in preferred if s in present)
    preferred_missing = tuple(s for s in preferred if s not in present)

    return KeywordCoverage(
        matched=required_matched + preferred_matched,
        missing=required_missing + preferred_missing,
        required_matched=required_matched,
        required_missing=required_missing,
    )


def delta(before: KeywordCoverage, after: KeywordCoverage) -> dict[str, object]:
    """What tailoring moved, stated plainly enough to be disappointing."""
    gained = tuple(s for s in after.matched if s not in set(before.matched))
    lost = tuple(s for s in before.matched if s not in set(after.matched))
    return {
        "before": round(before.ratio, 4),
        "after": round(after.ratio, 4),
        "change": round(after.ratio - before.ratio, 4),
        "required_before": round(before.required_ratio, 4),
        "required_after": round(after.required_ratio, 4),
        "gained": list(gained),
        "lost": list(lost),
    }
