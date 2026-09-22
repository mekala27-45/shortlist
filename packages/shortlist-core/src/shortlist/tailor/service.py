"""The tailoring pipeline: select, render, convert, measure, adjust, validate.

The loop in ``tailor`` is the part worth reading. Selection works from a line
estimate, and a line estimate cannot know where a page break lands, so the first
render is a proposal rather than an answer. The finished PDF is measured: if it
ran over the page budget the weakest unlocked bullet comes off and it renders
again; if it came in with a third of a page empty, the strongest bullet that was
cut goes back on and it renders again. Both directions matter. Overflowing loses
content silently, and a resume with a half empty second page wastes the only
space a recruiter was ever going to read.

The loop is bounded, deterministic and logged. If it cannot reach a document
that both fits and validates, it raises rather than writing a plausible looking
artifact, because a resume that is wrong in a way nobody notices is the single
worst output this system could produce.
"""

from __future__ import annotations

import shutil
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from shortlist.extract.vocabulary import SkillVocabulary
from shortlist.logging_setup import get_logger
from shortlist.schema.canonical import JobPosting
from shortlist.tailor.keywords import KeywordCoverage, coverage, delta
from shortlist.tailor.master import MasterResume
from shortlist.tailor.pdf import (
    PdfValidation,
    PdfValidationError,
    convert_to_pdf,
    measure_lines,
    validate_pdf,
)
from shortlist.tailor.render_docx import RenderManifest, identity_lines_for, render_resume
from shortlist.tailor.select import (
    DEFAULT_MAX_PAGES,
    LINES_PER_PAGE,
    PostingSignal,
    Selection,
    select,
)

log = get_logger(__name__)

MAX_FIT_ATTEMPTS = 5
# Reclaim the tail of page two only when there is enough of it to be worth a
# bullet. Below this the loop would oscillate by one line forever.
MIN_SLACK_LINES = 4.0
# The first render starts from everything the per-role caps in the master file
# allow, rather than from the line estimate. Those caps are already sized to two
# pages, so the common case is one render and one conversion; the loop then only
# has to handle the posting whose selected bullets happen to run long.
OPENING_BUDGET_MULTIPLIER = 3.0
RESUME_STEM = "Ajay_Mekala_AI_ML_Engineer"


class TailoringError(RuntimeError):
    """A resume could not be produced that both fits and validates."""


@dataclass(frozen=True, slots=True)
class FitAttempt:
    attempt: int
    line_budget: float
    bullets: int
    pages: int
    rendered_lines: int
    slack_lines: float
    action: str


@dataclass(slots=True)
class TailoredResume:
    posting_id: str
    company: str
    title: str
    selection: Selection
    manifest: RenderManifest
    docx_path: Path
    pdf_path: Path
    validation: PdfValidation
    coverage_before: KeywordCoverage
    coverage_after: KeywordCoverage
    body_before: KeywordCoverage
    body_after: KeywordCoverage
    attempts: tuple[FitAttempt, ...] = field(default=())

    @property
    def page_count(self) -> int:
        return self.validation.page_count

    def diff(self) -> dict[str, Any]:
        """What the engine chose, and why, in the shape the dashboard renders."""
        return {
            "summary_variant": self.selection.summary.variant_id,
            "summary_reason": self.selection.summary.reason,
            "variants_considered": [
                {"id": v.variant_id, "score": round(v.score, 2), "matched": list(v.matched_tags)}
                for v in self.selection.considered_variants
            ],
            "roles": [
                {
                    "role_id": role.role_id,
                    "header": role.header,
                    "kept": [
                        {
                            "id": b.bullet_id,
                            "score": round(b.score, 2),
                            "matched": list(b.matched_tags),
                            "locked": b.locked,
                            "reason": b.reason,
                            "text": b.text,
                        }
                        for b in role.kept
                    ],
                    "dropped": [
                        {
                            "id": b.bullet_id,
                            "score": round(b.score, 2),
                            "matched": list(b.matched_tags),
                            "reason": b.reason,
                            "text": b.text,
                        }
                        for b in role.dropped
                    ],
                }
                for role in self.selection.roles
            ],
            "skills_order": [
                {"group": g.name, "matched": list(g.matched_items), "items": list(g.items)}
                for g in self.selection.skills
            ],
            "unmatched_posting_tags": list(self.selection.unmatched_posting_tags),
            "omitted_projects": [
                {"role_id": role_id, "reason": reason}
                for role_id, reason in self.selection.omitted_projects
            ],
            "keyword_coverage": delta(self.coverage_before, self.coverage_after),
            "body_coverage": delta(self.body_before, self.body_after),
            "pages": self.page_count,
            "fit_attempts": [
                {
                    "attempt": a.attempt,
                    "budget": round(a.line_budget, 1),
                    "bullets": a.bullets,
                    "pages": a.pages,
                    "lines": a.rendered_lines,
                    "slack": round(a.slack_lines, 1),
                    "action": a.action,
                }
                for a in self.attempts
            ],
        }


def _promote_winner(docx: Path, pdf: Path, target: Path) -> tuple[Path, Path]:
    """Move the winning attempt's files up, and delete every other attempt.

    So the only documents left in the posting directory are the two that were
    measured and validated, under the names an employer sees.
    """

    def move(source: Path) -> Path:
        destination = target / source.name
        if destination.exists():
            destination.unlink()
        shutil.move(str(source), str(destination))
        return destination

    moved = (move(docx), move(pdf))
    for leftover in target.glob(".attempt-*"):
        shutil.rmtree(leftover, ignore_errors=True)
    return moved


class TailoringService:
    def __init__(
        self,
        master: MasterResume,
        vocabulary: SkillVocabulary,
        *,
        artifact_dir: Path,
        max_pages: int = DEFAULT_MAX_PAGES,
    ) -> None:
        self.master = master
        self.vocabulary = vocabulary
        self.artifact_dir = artifact_dir
        self.max_pages = max_pages
        self.identity_lines = identity_lines_for(master)
        self._baseline_text: str | None = None
        self._baseline_body: str | None = None

    # --- the untailored reference -----------------------------------------

    def baseline_selection(self) -> Selection:
        """What the resume looks like with no posting to aim at.

        The reference point for keyword coverage. Defined as the selection an
        empty signal produces, which falls back to the priority order the user
        wrote, so it is exactly the resume he would send without this system.
        """
        return select(self.master, PostingSignal(), max_pages=self.max_pages)

    def baseline_text(self) -> str:
        if self._baseline_text is None:
            self._baseline_text = selection_text(self.baseline_selection(), self.identity_lines)
        return self._baseline_text

    def baseline_body(self) -> str:
        """The same reference point with the skills section removed.

        Worth measuring separately, and the reason is uncomfortable: the skills
        section lists every skill the user has and is always rendered in full,
        so whole-document keyword coverage is close to 1.0 on almost every
        posting whether tailoring happened or not. The number that actually
        moves is coverage inside the summary and the selected bullets, which is
        the part a human reads and the part tailoring changes.
        """
        if self._baseline_body is None:
            self._baseline_body = selection_text(
                self.baseline_selection(), self.identity_lines, include_skills=False
            )
        return self._baseline_body

    # --- the main path ----------------------------------------------------

    def tailor(self, posting: JobPosting, *, out_dir: Path | None = None) -> TailoredResume:
        signal = PostingSignal.from_posting(posting)
        target = out_dir or (self.artifact_dir / str(posting.id))
        target.mkdir(parents=True, exist_ok=True)
        # The file an employer receives is named for the candidate and the role,
        # and nothing else. A company slug or a version number in the filename
        # is visible to whoever opens it, and "Ajay_Mekala_AI_ML_Engineer_v3_
        # acme.pdf" tells a reader more about your process than you meant to.
        # Uniqueness comes from the per posting directory instead.
        stem = RESUME_STEM

        budget = float(self.max_pages) * LINES_PER_PAGE * OPENING_BUDGET_MULTIPLIER
        attempts: list[FitAttempt] = []
        best: tuple[Selection, RenderManifest, Path, Path, PdfValidation] | None = None
        previous_bullets: tuple[str, ...] | None = None

        for attempt in range(1, MAX_FIT_ATTEMPTS + 1):
            selection = select(self.master, signal, line_budget=budget)
            chosen = tuple(b.bullet_id for b in selection.kept_bullets)
            if chosen == previous_bullets:
                # The budget moved and the selection did not, which means the
                # per-role caps in the master file are the binding constraint,
                # not the page. Those caps are the user's editorial decision:
                # his own resume leaves roughly a third of page two open on
                # purpose. Stop without re-rendering an identical document.
                attempts[-1] = replace(
                    attempts[-1], action="fits; per-role caps, not the page, are binding"
                )
                break
            previous_bullets = chosen
            # Its own directory per attempt. Every attempt used to render to the
            # same two filenames, so a later attempt overwrote the files of an
            # earlier one that was already recorded as the best. The caller then
            # received a manifest and a validation belonging to a document that
            # was no longer on disk, which is the one thing this class exists to
            # make impossible. It never showed up because the loop had never run
            # more than once until the master file grew a projects section.
            scratch = target / f".attempt-{attempt}"
            scratch.mkdir(parents=True, exist_ok=True)
            docx_path = scratch / f"{stem}.docx"
            manifest = render_resume(selection, self.identity_lines, docx_path)
            pdf_path = convert_to_pdf(docx_path, scratch)
            pages, rendered_lines, slack = measure_lines(pdf_path)

            if pages > self.max_pages:
                action = "over budget, trimming"
                capacity = self.max_pages * LINES_PER_PAGE
                # Aim at the capacity directly rather than stepping down from
                # wherever the budget happens to be: the budget can be far above
                # the rendered length, and decrementing from there would spend
                # several conversions doing nothing.
                budget = min(budget, float(rendered_lines)) - max(2.0, rendered_lines - capacity)
            elif slack >= MIN_SLACK_LINES and selection.dropped_bullets:
                action = "room left, adding back"
                budget += max(1.0, slack - 1.0)
            else:
                action = "fits"

            attempts.append(
                FitAttempt(
                    attempt=attempt,
                    line_budget=budget,
                    bullets=len(selection.kept_bullets),
                    pages=pages,
                    rendered_lines=rendered_lines,
                    slack_lines=slack,
                    action=action,
                )
            )

            if pages <= self.max_pages:
                validation = validate_pdf(
                    pdf_path, selection, manifest, self.master, max_pages=self.max_pages
                )
                best = (selection, manifest, docx_path, pdf_path, validation)
                if action == "fits":
                    break
            if action == "fits":
                break

        if best is None:
            msg = (
                f"could not fit a resume for {posting.company} {posting.title!r} inside "
                f"{self.max_pages} pages in {MAX_FIT_ATTEMPTS} attempts. Lower max_bullets on a "
                f"role in config/master_resume.yaml, or shorten a bullet."
            )
            raise TailoringError(msg)

        selection, manifest, docx_path, pdf_path, validation = best
        docx_path, pdf_path = _promote_winner(docx_path, pdf_path, target)

        if not validation.ok:
            msg = (
                f"the generated resume for {posting.company} {posting.title!r} did not survive "
                f"validation and was not written as a finished artifact: "
                f"{validation.failure_report()}"
            )
            raise PdfValidationError(msg)

        tailored_text = selection_text(selection, self.identity_lines)
        tailored_body = selection_text(selection, self.identity_lines, include_skills=False)
        result = TailoredResume(
            posting_id=str(posting.id),
            company=posting.company,
            title=posting.title,
            selection=selection,
            manifest=manifest,
            docx_path=docx_path,
            pdf_path=pdf_path,
            validation=validation,
            coverage_before=coverage(self.baseline_text(), posting.requirements, self.vocabulary),
            coverage_after=coverage(tailored_text, posting.requirements, self.vocabulary),
            body_before=coverage(self.baseline_body(), posting.requirements, self.vocabulary),
            body_after=coverage(tailored_body, posting.requirements, self.vocabulary),
            attempts=tuple(attempts),
        )
        log.info(
            "tailor.resume_ready",
            posting=str(posting.id),
            company=posting.company,
            variant=selection.summary.variant_id,
            bullets=len(selection.kept_bullets),
            pages=validation.page_count,
            attempts=len(attempts),
            coverage_before=round(result.coverage_before.ratio, 3),
            coverage_after=round(result.coverage_after.ratio, 3),
        )
        return result


def selection_text(
    selection: Selection, identity_lines: dict[str, str], *, include_skills: bool = True
) -> str:
    """The plain text of a selection, in reading order.

    What an ATS would see. Used for keyword coverage rather than reading the PDF
    back, because coverage is a property of the content that was chosen, and
    reading it out of the PDF would make the number depend on the converter.
    """
    parts: list[str] = [
        identity_lines["name"],
        identity_lines["subtitle"],
        selection.summary.text,
    ]
    if include_skills:
        parts.extend(group.rendered_line for group in selection.skills)
    for role in selection.roles:
        parts.append(role.header)
        if role.clients:
            parts.append(role.clients)
        parts.extend(bullet.text for bullet in role.kept)
    parts.append(identity_lines["education"])
    return "\n".join(parts)
