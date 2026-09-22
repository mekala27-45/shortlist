"""The score, folded into the four dimensions a recruiter reads it in.

The scorer works in six components because that is how the evidence divides:
a title, a skill list, an embedding, a years figure, a domain tag and a company
signal. A recruiter reads a match in four: technical fit, domain fit,
experience level fit, and keyword or ATS alignment. This is the fold from one
to the other, and it is arithmetic on the stored components rather than a
second opinion, so the two views can never disagree about the total.

Each dimension reports points earned against points available rather than a
percentage of the whole, because "domain fit 12 of 15" says what it is and
"domain fit 12 percent" says something false.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

# Which components fold into which dimension. Every component appears exactly
# once, asserted below, so the four dimensions sum to the total.
DIMENSIONS: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    ("technical_fit", "Technical fit", ("skill_coverage", "semantic_fit")),
    ("domain_fit", "Domain fit", ("domain_bonus", "company_signal")),
    ("experience_fit", "Experience level fit", ("seniority_fit",)),
    ("keyword_alignment", "Keyword and ATS alignment", ("title_match",)),
)

TOP_MISSING = 5


@dataclass(frozen=True, slots=True)
class Dimension:
    key: str
    label: str
    points: float
    available: float
    detail: str

    @property
    def share(self) -> float:
        return self.points / self.available if self.available else 0.0


@dataclass(frozen=True, slots=True)
class RecruiterScore:
    total: float
    dimensions: tuple[Dimension, ...]
    missing_keywords: tuple[str, ...]

    def as_dict(self) -> dict[str, Any]:
        return {
            "total": round(self.total, 1),
            "dimensions": [
                {
                    "key": d.key,
                    "label": d.label,
                    "points": round(d.points, 1),
                    "available": round(d.available, 1),
                    "detail": d.detail,
                }
                for d in self.dimensions
            ],
            "missing_keywords": list(self.missing_keywords),
        }


def fold(score: dict[str, Any] | None) -> RecruiterScore | None:
    """Fold a stored score into the four dimensions, or None when unscored."""
    if not score:
        return None
    components = {
        str(c.get("name")): c for c in score.get("components") or [] if isinstance(c, dict)
    }
    if not components:
        return None

    folded = set()
    dimensions: list[Dimension] = []
    for key, label, parts in DIMENSIONS:
        points = 0.0
        available = 0.0
        details: list[str] = []
        for part in parts:
            component = components.get(part)
            if component is None:
                continue
            folded.add(part)
            points += float(component.get("points") or 0.0)
            available += float(component.get("weight") or 0.0)
            if component.get("detail"):
                details.append(str(component["detail"]))
        dimensions.append(Dimension(key, label, points, available, "; ".join(details)))

    # A component that folds nowhere is a component the recruiter view silently
    # drops, and the total would stop matching. Raise, because that is a bug in
    # this file and not a property of the data.
    stray = set(components) - folded
    if stray:
        msg = f"score components not folded into any dimension: {sorted(stray)}"
        raise ValueError(msg)

    missing = [str(m) for m in score.get("missing_skills") or []]
    return RecruiterScore(
        total=float(score.get("total") or sum(d.points for d in dimensions)),
        dimensions=tuple(dimensions),
        missing_keywords=tuple(missing[:TOP_MISSING]),
    )
