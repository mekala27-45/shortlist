"""The approved answer library.

Forms keep asking the same four or five open questions. "Why do you want to work
here." "Describe a challenging project." "What interests you about this role."
Answering them well takes twenty minutes the first time and zero minutes every
time after, provided the answer is stored and matched back reliably.

Nothing in here writes an answer. An entry is text the user wrote, and it is
only reused once he has marked it approved. An unapproved or absent entry
surfaces the question on the dashboard with the form's own wording, which is the
prompt to write it once.

Reuse is verbatim. Regenerating an approved answer with small variations each
time would make his applications inconsistent with each other and would quietly
put words he did not approve back into circulation.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml
from rapidfuzz import fuzz

from shortlist.logging_setup import get_logger
from shortlist.tailor.sentences import normalize_line

log = get_logger(__name__)

# Higher than the answer sheet's threshold. Getting a short factual field
# slightly wrong is a typo; pasting the wrong paragraph into "why do you want to
# work here" is an application a person stops reading.
MATCH_THRESHOLD = 88.0


@dataclass(frozen=True, slots=True)
class ApprovedAnswer:
    id: str
    question_shapes: tuple[str, ...]
    answer: str | None
    approved: bool
    tags: tuple[str, ...] = ()
    note: str = ""

    @property
    def usable(self) -> bool:
        return bool(self.answer) and self.approved

    def as_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "question_shapes": list(self.question_shapes),
            "answer": self.answer,
            "approved": self.approved,
            "usable": self.usable,
            "note": self.note,
        }


@dataclass(frozen=True, slots=True)
class LibraryMatch:
    entry: ApprovedAnswer | None
    score: float
    reason: str

    @property
    def answer(self) -> str | None:
        return self.entry.answer if self.entry and self.entry.usable else None


@dataclass(slots=True)
class AnswerLibrary:
    entries: tuple[ApprovedAnswer, ...] = field(default=())

    @classmethod
    def from_file(cls, path: Path) -> AnswerLibrary:
        if not path.exists():
            return cls(())
        raw: Any = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        out: list[ApprovedAnswer] = []
        for item in raw.get("answers") or []:
            answer = item.get("answer")
            text = normalize_line(str(answer)) if answer else None
            approved = bool(item.get("approved", False))
            if approved and not text:
                log.warning(
                    "answers.approved_but_empty",
                    entry=item.get("id"),
                    detail="an entry marked approved with no text; treated as unapproved",
                )
                approved = False
            out.append(
                ApprovedAnswer(
                    id=str(item["id"]),
                    question_shapes=tuple(str(s) for s in item.get("question_shapes") or []),
                    answer=text,
                    approved=approved,
                    tags=tuple(str(t) for t in item.get("tags") or []),
                    note=str(item.get("note") or ""),
                )
            )
        return cls(tuple(out))

    def match(self, question: str) -> LibraryMatch:
        text = " ".join(str(question or "").casefold().split()).strip(" ?:*")
        if not text or not self.entries:
            return LibraryMatch(None, 0.0, "no library entry")

        best: ApprovedAnswer | None = None
        best_score = 0.0
        for entry in self.entries:
            for shape in entry.question_shapes:
                score = float(
                    max(
                        fuzz.token_set_ratio(text, shape.casefold()),
                        fuzz.token_sort_ratio(text, shape.casefold()),
                    )
                )
                if score > best_score:
                    best, best_score = entry, score

        if best is None or best_score < MATCH_THRESHOLD:
            return LibraryMatch(None, best_score, "no library entry matched this question")
        if not best.usable:
            return LibraryMatch(
                best,
                best_score,
                f"{best.id} matches this question but has no approved answer yet. Write it once "
                f"in config/approved_answers.yaml and set approved: true.",
            )
        return LibraryMatch(best, best_score, f"reused the approved answer {best.id}")

    @property
    def unanswered(self) -> tuple[ApprovedAnswer, ...]:
        return tuple(entry for entry in self.entries if not entry.usable)


def load_library(path: Path) -> AnswerLibrary:
    return AnswerLibrary.from_file(path)
