"""Scoring and filter configuration, loaded and validated.

A weights block that does not sum to one hundred would silently change the
meaning of every band threshold, so it is checked at load time rather than
discovered later by wondering why nothing reaches tier A.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

from shortlist.schema.enums import ScoreBand, Seniority


@dataclass(frozen=True, slots=True)
class FilterRule:
    id: str
    action: str
    enabled: bool
    reason: str
    params: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class FilterConfig:
    rules: tuple[FilterRule, ...]

    @classmethod
    def from_file(cls, path: Path) -> FilterConfig:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        rules: list[FilterRule] = []
        for raw in data.get("rules") or []:
            rule_id = str(raw.get("id") or "")
            if not rule_id:
                continue
            action = str(raw.get("action") or "reject")
            if action not in {"reject", "flag"}:
                msg = f"filter rule {rule_id!r} has action {action!r}; expected reject or flag"
                raise ValueError(msg)
            params = {
                k: v for k, v in raw.items() if k not in {"id", "action", "enabled", "reason"}
            }
            rules.append(
                FilterRule(
                    id=rule_id,
                    action=action,
                    enabled=bool(raw.get("enabled", True)),
                    reason=str(raw.get("reason") or rule_id),
                    params=params,
                )
            )
        return cls(tuple(rules))

    def rule(self, rule_id: str) -> FilterRule | None:
        for rule in self.rules:
            if rule.id == rule_id:
                return rule
        return None


@dataclass(frozen=True, slots=True)
class ScoringConfig:
    scorer_version: str
    weights: dict[str, float]
    bands: dict[str, float]
    title_scores: dict[str, float]
    title_penalties: dict[str, float]
    seniority: dict[str, Any]
    domain_bonus: dict[str, float]
    company_signal: dict[str, Any]
    semantic: dict[str, Any]
    skill_coverage: dict[str, Any]

    @classmethod
    def from_file(cls, path: Path) -> ScoringConfig:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        weights = {str(k): float(v) for k, v in (data.get("weights") or {}).items()}
        total = sum(weights.values())
        if abs(total - 100.0) > 0.01:
            msg = (
                f"scoring weights sum to {total}, not 100. The band thresholds in "
                "config/scoring.yaml are expressed on a 0 to 100 scale and would no "
                "longer mean what they say."
            )
            raise ValueError(msg)

        bands = {str(k): float(v) for k, v in (data.get("bands") or {}).items()}
        if not (bands.get("tier_a", 80) > bands.get("tier_b", 65) > bands.get("tier_c", 50)):
            msg = "band thresholds must descend: tier_a > tier_b > tier_c"
            raise ValueError(msg)

        return cls(
            scorer_version=str(data.get("scorer_version") or "1"),
            weights=weights,
            bands=bands,
            title_scores={str(k): float(v) for k, v in (data.get("title_scores") or {}).items()},
            title_penalties={
                str(k): float(v) for k, v in (data.get("title_penalties") or {}).items()
            },
            seniority=dict(data.get("seniority_fit") or {}),
            domain_bonus={str(k): float(v) for k, v in (data.get("domain_bonus") or {}).items()},
            company_signal=dict(data.get("company_signal") or {}),
            semantic=dict(data.get("semantic_fit") or {}),
            skill_coverage=dict(data.get("skill_coverage") or {}),
        )

    def band_for(self, total: float) -> ScoreBand:
        if total >= self.bands.get("tier_a", 80):
            return ScoreBand.TIER_A
        if total >= self.bands.get("tier_b", 65):
            return ScoreBand.TIER_B
        if total >= self.bands.get("tier_c", 50):
            return ScoreBand.TIER_C
        return ScoreBand.ARCHIVE

    def seniority_score(self, level: Seniority) -> float:
        scores = self.seniority.get("seniority_scores") or {}
        return float(scores.get(level.value, 0.8))


@lru_cache(maxsize=4)
def load_scoring_config(path: Path) -> ScoringConfig:
    return ScoringConfig.from_file(path)


@lru_cache(maxsize=4)
def load_filter_config(path: Path) -> FilterConfig:
    return FilterConfig.from_file(path)
