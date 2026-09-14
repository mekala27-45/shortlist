"""Cover letters, assembled rather than written.

The constraint that governs the resume governs this too: nothing here composes
prose. A letter is built from blocks the user wrote in
``config/master_resume.yaml``, bullets he wrote in the same file, and facts
quoted out of the posting, and every line records which of those it came from.

That is a real constraint and it shows. These letters are plain. They say which
role, why the stack overlaps, which two systems are relevant, and that he would
like to talk. They do not perform enthusiasm. The alternative, a model writing a
paragraph about how deeply he admires a company he read about four minutes ago,
produces better looking letters and worse outcomes, and it puts sentences he did
not write under his name on a document that carries an attestation.

Every letter is marked for review. Tier A letters are marked for careful review,
which is a different thing: those are the applications worth spending a paragraph
of his own writing on, and the system's job is to get the scaffolding out of the
way rather than to pretend the job is done.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from shortlist.schema.canonical import JobPosting
from shortlist.schema.enums import ScoreBand
from shortlist.tailor.master import MasterResume
from shortlist.tailor.select import PostingSignal, Selection
from shortlist.tailor.sentences import normalize_line, sentence_key, split_sentences

SALUTATION = "Dear Hiring Team,"
# The only strings in a letter that come from neither the master file nor the
# posting. Enumerated for the same reason the resume template strings are.
LETTER_TEMPLATE_STRINGS: frozenset[str] = frozenset({SALUTATION})
MAX_SYSTEM_BULLETS = 2
MAX_WHY_BLOCKS = 2
_SLOT = re.compile(r"\{([a-z_]+)\}")
_PARENTHETICAL = re.compile(r"\s*\([^)]*\)")


@dataclass(frozen=True, slots=True)
class LetterLine:
    kind: str
    text: str
    source: str
    template: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "text": self.text,
            "source": self.source,
            "template": self.template,
        }


@dataclass(frozen=True, slots=True)
class CoverLetter:
    posting_id: str
    company: str
    title: str
    lines: tuple[LetterLine, ...]
    slots: dict[str, str]
    needs_review: bool = True
    review_note: str = ""
    unfilled_slots: tuple[str, ...] = ()

    @property
    def text(self) -> str:
        return "\n\n".join(line.text for line in self.lines)

    def as_dict(self) -> dict[str, Any]:
        return {
            "posting_id": self.posting_id,
            "company": self.company,
            "title": self.title,
            "text": self.text,
            "lines": [line.as_dict() for line in self.lines],
            "slots": dict(self.slots),
            "needs_review": self.needs_review,
            "review_note": self.review_note,
            "unfilled_slots": list(self.unfilled_slots),
        }


def fill_slots(template: str, slots: dict[str, str]) -> tuple[str, tuple[str, ...]]:
    """Substitute ``{name}`` placeholders, reporting any that had no value.

    A block with an unfilled slot is dropped rather than rendered with a hole or
    with a plausible default. A letter that says "at the company" is worse than
    a letter that does not mention the company.
    """
    missing: list[str] = []

    def replace(match: re.Match[str]) -> str:
        key = match.group(1)
        value = slots.get(key)
        if not value:
            missing.append(key)
            return match.group(0)
        return value

    return normalize_line(_SLOT.sub(replace, template)), tuple(dict.fromkeys(missing))


def build_slots(posting: JobPosting, selection: Selection, master: MasterResume) -> dict[str, str]:
    """The values a letter block may refer to, all taken from the posting or the selection.

    ``shared_skills`` names technologies only. The domain tags are what steer
    which blocks get chosen, but a sentence about "the stack I work in daily"
    that lists "pricing" reads like it was assembled by a machine, which it was.
    """
    signal = PostingSignal.from_posting(posting)
    named = signal.required_skills | signal.preferred_skills | signal.tech_stack
    shared = [tag for tag in selection.matched_tags if tag in named and tag in _skill_ids(master)]
    labels = [_label(tag, master) for tag in shared[:3]]
    return {
        "company": posting.company_raw or posting.company.title(),
        "role": posting.title,
        "shared_skills": _join(labels),
    }


def _skill_ids(master: MasterResume) -> frozenset[str]:
    """Tags that name a technology, as opposed to a domain or a shape of work."""
    return frozenset(tag for group in master.skills for item in group.items for tag in item.tag_set)


def _label(tag: str, master: MasterResume) -> str:
    """The spelling the user uses for a skill, not the canonical id.

    "scikit_learn" is an identifier. "scikit-learn" is what he wrote in the
    skills section, and a letter should use his spelling.
    """
    for group in master.skills:
        for item in group.items:
            if tag not in item.tag_set:
                continue
            name = _PARENTHETICAL.sub("", item.name).strip()
            if name and len(name) <= 30:
                return name
    return tag.replace("_", " ")


def _join(values: list[str]) -> str:
    if not values:
        return ""
    if len(values) == 1:
        return values[0]
    return f"{', '.join(values[:-1])} and {values[-1]}"


def build_cover_letter(
    posting: JobPosting,
    selection: Selection,
    master: MasterResume,
    *,
    band: ScoreBand | None = None,
) -> CoverLetter:
    signal = PostingSignal.from_posting(posting)
    slots = build_slots(posting, selection, master)
    lines: list[LetterLine] = [LetterLine("salutation", SALUTATION, "template.salutation")]
    unfilled: list[str] = []

    def add_block(slot_name: str, limit: int = 1) -> None:
        candidates = [b for b in master.letter_blocks if b.slot == slot_name]
        scored = sorted(
            (
                (signal.match(block.tag_set)[0], -len(block.tags), block.id, block)
                for block in candidates
            ),
            key=lambda item: (-item[0], item[1], item[2]),
        )
        used = 0
        for score, _, _, block in scored:
            if used >= limit:
                break
            if slot_name == "why_company" and block.tags and score <= 0.0:
                # A block tagged for a domain the posting never mentions would
                # be claiming an interest the posting gives no evidence for.
                continue
            text, missing = fill_slots(block.text, slots)
            if missing:
                unfilled.extend(missing)
                continue
            lines.append(
                LetterLine(slot_name, text, f"master.letter_blocks[{block.id}]", block.text)
            )
            used += 1

    add_block("opening")
    add_block("why_company", limit=MAX_WHY_BLOCKS)

    systems = [b for b in selection.kept_bullets if b.matched_tags][:MAX_SYSTEM_BULLETS]
    if not systems:
        systems = list(selection.kept_bullets[:1])
    for bullet in systems:
        lines.append(
            LetterLine("systems", bullet.text, f"master.experience.bullets[{bullet.bullet_id}]")
        )

    add_block("closing")
    add_block("signoff")
    lines.append(LetterLine("signature", master.identity.signature, "master.identity.signature"))

    careful = band is ScoreBand.TIER_A
    note = (
        "Tier A. Worth replacing the middle paragraphs with something you write yourself before "
        "sending; the rest is scaffolding."
        if careful
        else "Template letter assembled from your own material. Read it before sending."
    )
    return CoverLetter(
        posting_id=str(posting.id),
        company=posting.company_raw or posting.company,
        title=posting.title,
        lines=tuple(lines),
        slots=slots,
        needs_review=True,
        review_note=note,
        unfilled_slots=tuple(dict.fromkeys(unfilled)),
    )


def letter_invented_sentences(letter: CoverLetter, master: MasterResume) -> tuple[str, ...]:
    """Sentences in a letter that trace to nothing the user wrote.

    The same independent second opinion the resume gets. It re-derives each
    line's permitted text from the master file rather than trusting the line's
    own record of where it came from, so a builder that composed a sentence and
    labelled it as a block would still fail here.
    """
    allowed: set[str] = {sentence_key(s) for s in LETTER_TEMPLATE_STRINGS}
    allowed |= {sentence_key(master.identity.signature)}
    for bullet in master.all_bullets:
        allowed |= {sentence_key(s) for s in bullet.sentences}
    for block in master.letter_blocks:
        filled, _ = fill_slots(block.text, letter.slots)
        allowed |= {sentence_key(s) for s in split_sentences(filled)}

    out: list[str] = []
    for line in letter.lines:
        for sentence in split_sentences(line.text):
            key = sentence_key(sentence)
            if key and key not in allowed:
                out.append(sentence)
    return tuple(dict.fromkeys(out))
