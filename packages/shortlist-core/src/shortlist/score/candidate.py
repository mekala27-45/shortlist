"""The candidate model that scoring compares against.

Loaded from config/candidate.yaml. Phase 2 adds the master resume, which is the
bullet library the tailoring engine selects from; this is the compact model of
capability that the scorer needs.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

import yaml

from shortlist.config_files import read_private_config


@dataclass(frozen=True, slots=True)
class CandidateProfile:
    name: str
    total_years: int
    target_roles: frozenset[str]
    core_skills: frozenset[str]
    working_skills: frozenset[str]
    core_weight: float
    working_weight: float
    domains: frozenset[str]
    semantic_profile: str
    accepts_remote: bool = True
    accepts_hybrid_in_metro: bool = True
    willing_to_relocate: bool = False
    breakdown: dict[str, int] = field(default_factory=dict)

    @classmethod
    def from_file(cls, path: Path) -> CandidateProfile:
        data = yaml.safe_load(read_private_config(path)) or {}
        skills = data.get("skills") or {}
        experience = data.get("experience") or {}
        location = data.get("location") or {}
        return cls(
            name=str((data.get("identity") or {}).get("name") or "candidate"),
            total_years=int(experience.get("total_years") or 0),
            target_roles=frozenset(str(r) for r in (data.get("target_roles") or [])),
            core_skills=frozenset(str(s) for s in (skills.get("core") or [])),
            working_skills=frozenset(str(s) for s in (skills.get("working") or [])),
            core_weight=float(skills.get("core_weight", 1.0)),
            working_weight=float(skills.get("working_weight", 0.7)),
            domains=frozenset(str(d) for d in (data.get("domains") or [])),
            semantic_profile=str(data.get("semantic_profile") or "").strip(),
            accepts_remote=bool(location.get("accepts_remote", True)),
            accepts_hybrid_in_metro=bool(location.get("accepts_hybrid_in_metro", True)),
            willing_to_relocate=bool(location.get("willing_to_relocate", False)),
            breakdown={str(k): int(v) for k, v in (experience.get("breakdown") or {}).items()},
        )

    def coverage_weight(self, skill_id: str) -> float:
        """How much of a required skill this candidate covers, 0 to 1."""
        if skill_id in self.core_skills:
            return self.core_weight
        if skill_id in self.working_skills:
            return self.working_weight
        return 0.0

    @property
    def all_skills(self) -> frozenset[str]:
        return self.core_skills | self.working_skills


@lru_cache(maxsize=4)
def load_candidate(path: Path) -> CandidateProfile:
    return CandidateProfile.from_file(path)
