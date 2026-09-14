"""The controlled skill vocabulary.

Loaded from config/skills.yaml and maintained as a file, never as model output.
Its whole job is to make "PyTorch", "pytorch" and "Torch" the same thing so that
skill coverage compares like with like.

Matching is exact on the canonical id, the label and every alias, after
casefolding and light punctuation normalization. It is deliberately not fuzzy:
a fuzzy match that turns "Java" into "JavaScript" silently inflates coverage on
every posting that mentions either, and nobody would ever notice.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

import yaml

_NORMALIZE = re.compile(r"[^a-z0-9+#./ ]+")
_WS = re.compile(r"\s+")
# A dot or slash only belongs to a token when it sits between two alphanumerics:
# "node.js" and "a/b testing" keep theirs, the sentence ending "Kubernetes." does
# not. Getting this wrong is quiet and expensive, because a skill followed by a
# full stop simply stops matching and the coverage number drops with no error.
_INNER_PUNCT = re.compile(r"(?<![a-z0-9])[./]|[./](?![a-z0-9])")


def normalize_token(value: str) -> str:
    text = value.strip().casefold()
    text = text.replace("&", " and ")
    text = _NORMALIZE.sub(" ", text)
    text = _INNER_PUNCT.sub(" ", text)
    return _WS.sub(" ", text).strip()


@dataclass(frozen=True, slots=True)
class Skill:
    canonical_id: str
    label: str
    group: str
    aliases: tuple[str, ...] = field(default=())


class SkillVocabulary:
    """Alias table plus the ignore list."""

    def __init__(self, skills: dict[str, Skill], ignore: Iterable[str]) -> None:
        self.skills = skills
        self._ignore = {normalize_token(i) for i in ignore}
        self._lookup: dict[str, str] = {}
        for canonical_id, skill in skills.items():
            for spelling in (canonical_id, skill.label, *skill.aliases):
                token = normalize_token(spelling)
                if token:
                    self._lookup.setdefault(token, canonical_id)
        self._scanner = self._build_scanner()

    def _build_scanner(self) -> re.Pattern[str] | None:
        """One alternation over every spelling, longest first.

        Longest first matters: without it "SQL" consumes the "sql" inside
        "Spark SQL" and the posting looks like it wants neither. Python tries
        alternatives left to right at each position, so ordering the branches
        by length gives longest-match-at-position for free.

        The boundaries are lookarounds rather than \\b because several
        spellings end in a character \\b does not treat as a word character:
        "c++", "a/b testing", "node.js".
        """
        spellings = sorted(self._lookup, key=len, reverse=True)
        if not spellings:
            return None
        alternation = "|".join(re.escape(s) for s in spellings)
        return re.compile(rf"(?<![\w+#./])(?:{alternation})(?![\w+#.])")

    @classmethod
    def from_file(cls, path: Path) -> SkillVocabulary:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        skills: dict[str, Skill] = {}
        for canonical_id, raw_body in (data.get("skills") or {}).items():
            body = raw_body or {}
            skills[canonical_id] = Skill(
                canonical_id=canonical_id,
                label=str(body.get("label") or canonical_id),
                group=str(body.get("group") or "other"),
                aliases=tuple(str(a) for a in (body.get("aliases") or [])),
            )
        return cls(skills, data.get("ignore") or [])

    def canonical(self, raw: str) -> str | None:
        """The canonical id for one skill string, or None when unknown."""
        token = normalize_token(raw)
        if not token or token in self._ignore:
            return None
        if token in self._lookup:
            return self._lookup[token]
        # A description saying "experience with PyTorch" should still match.
        # Only leading qualifiers are stripped, never trailing words, because
        # "Spark streaming" is not "Spark".
        for prefix in (
            "experience with ",
            "experience in ",
            "strong ",
            "proficiency in ",
            "proficient in ",
            "knowledge of ",
            "hands on ",
            "hands-on ",
            "expertise in ",
            "working knowledge of ",
            "familiarity with ",
        ):
            if token.startswith(prefix):
                stripped = token[len(prefix) :].strip()
                if stripped in self._lookup:
                    return self._lookup[stripped]
        return None

    def normalize_all(self, values: Iterable[str]) -> tuple[list[str], list[str]]:
        """Split a list into canonical ids and the strings that did not match.

        The unmatched list is not discarded. It is stored on the posting and
        drives the skill gap analytics, which is the mechanism by which this
        vocabulary grows.
        """
        matched: list[str] = []
        unmatched: list[str] = []
        seen: set[str] = set()
        for value in values:
            canonical_id = self.canonical(value)
            if canonical_id is None:
                token = normalize_token(value)
                if token and token not in self._ignore and token not in seen:
                    seen.add(token)
                    unmatched.append(value.strip())
                continue
            if canonical_id not in seen:
                seen.add(canonical_id)
                matched.append(canonical_id)
        return matched, unmatched

    def label(self, canonical_id: str) -> str:
        skill = self.skills.get(canonical_id)
        return skill.label if skill else canonical_id

    def group(self, canonical_id: str) -> str:
        skill = self.skills.get(canonical_id)
        return skill.group if skill else "other"

    def mentioned_in(self, text: str) -> list[str]:
        """Canonical ids whose label or an alias appears in free text.

        Used by the vocabulary extractor, in posting order, so that the first
        skills a description names come first and the coverage window in
        scoring sees the ones the employer put up front.
        """
        haystack = normalize_token(text)
        if not haystack or self._scanner is None:
            return []
        found: list[str] = []
        seen: set[str] = set()
        for match in self._scanner.finditer(haystack):
            canonical_id = self._lookup.get(match.group(0))
            if canonical_id and canonical_id not in seen:
                seen.add(canonical_id)
                found.append(canonical_id)
        return found

    def __len__(self) -> int:
        return len(self.skills)


@lru_cache(maxsize=4)
def load_vocabulary(path: Path) -> SkillVocabulary:
    return SkillVocabulary.from_file(path)
