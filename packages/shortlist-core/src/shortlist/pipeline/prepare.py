"""Preparing a batch: tailored resume, answer sheet, cover letter, per posting.

This is the step between "here are the roles worth applying to" and twenty
minutes of the user's evening. What it produces has to be reviewable at a glance
and trustworthy without re-reading, so the emphasis throughout is on refusing
rather than approximating: a posting whose resume fails validation is not
prepared, a form field with no defensible answer is listed rather than filled,
and a letter that would need a sentence nobody wrote is short instead.

The batch cap is enforced here and it is the last place it could be. The
ceiling of twenty five lives in the settings class, which rejects a larger
value at startup, so there is no path through this function that prepares more
than that regardless of what it is asked for.
"""

from __future__ import annotations

import datetime as dt
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from sqlalchemy import select as sa_select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col

from shortlist.answers.letter import CoverLetter, build_cover_letter, letter_invented_sentences
from shortlist.answers.library import AnswerLibrary, load_library
from shortlist.answers.profile import Profile, load_eeo_overrides, load_profile, today_utc
from shortlist.answers.sheet import AnswerSheet, build_answer_sheet
from shortlist.db.models import (
    JobPostingRow,
    PostingSightingRow,
    PreparedApplicationRow,
    utcnow,
)
from shortlist.db.repository import row_to_posting
from shortlist.extract.vocabulary import SkillVocabulary, load_vocabulary
from shortlist.logging_setup import get_logger
from shortlist.schema.canonical import JobPosting
from shortlist.schema.enums import ApplicationStatus, ScoreBand
from shortlist.settings import Settings, get_settings
from shortlist.tailor.master import MasterResume, load_master_resume
from shortlist.tailor.pdf import PdfConversionError, PdfValidationError
from shortlist.tailor.service import TailoredResume, TailoringError, TailoringService
from shortlist.tracking.state import FINISHED_STATUSES

log = get_logger(__name__)

# Bands that get a prepared application at all. Tier C is a watchlist, and
# preparing a watchlist is how a person ends up applying to it.
PREPARABLE_BANDS: frozenset[ScoreBand] = frozenset({ScoreBand.TIER_A, ScoreBand.TIER_B})


@dataclass(frozen=True, slots=True)
class PreparedApplication:
    posting: JobPosting
    resume: TailoredResume
    answers: AnswerSheet
    letter: CoverLetter
    letter_path: Path
    open_questions: tuple[str, ...]

    @property
    def needs_attention(self) -> tuple[str, ...]:
        return tuple(a.key for a in self.answers.needs_attention)


@dataclass(frozen=True, slots=True)
class SkippedPosting:
    posting_id: str
    company: str
    title: str
    reason: str


@dataclass(slots=True)
class PrepareReport:
    batch_id: str
    started_at: dt.datetime
    finished_at: dt.datetime | None = None
    cap: int = 0
    considered: int = 0
    prepared: tuple[PreparedApplication, ...] = field(default=())
    skipped: tuple[SkippedPosting, ...] = field(default=())

    def as_dict(self) -> dict[str, Any]:
        return {
            "batch_id": self.batch_id,
            "started_at": self.started_at.isoformat(),
            "finished_at": self.finished_at.isoformat() if self.finished_at else None,
            "cap": self.cap,
            "considered": self.considered,
            "prepared_count": len(self.prepared),
            "skipped_count": len(self.skipped),
            "prepared": [
                {
                    "posting_id": item.resume.posting_id,
                    "company": item.posting.company_raw or item.posting.company,
                    "title": item.posting.title,
                    "band": item.posting.score.band.value if item.posting.score else None,
                    "score": round(item.posting.score.total, 1) if item.posting.score else None,
                    "variant": item.resume.selection.summary.variant_id,
                    "pages": item.resume.page_count,
                    "resume": str(item.resume.pdf_path),
                    "letter": str(item.letter_path),
                    "needs_attention": list(item.needs_attention),
                    "open_questions": list(item.open_questions),
                    "coverage": item.resume.diff()["keyword_coverage"],
                }
                for item in self.prepared
            ],
            "skipped": [
                {
                    "posting_id": s.posting_id,
                    "company": s.company,
                    "title": s.title,
                    "reason": s.reason,
                }
                for s in self.skipped
            ],
        }


class PreparationService:
    def __init__(
        self,
        session: AsyncSession,
        *,
        settings: Settings | None = None,
        master: MasterResume | None = None,
        profile: Profile | None = None,
        vocabulary: SkillVocabulary | None = None,
        library: AnswerLibrary | None = None,
        today: dt.date | None = None,
    ) -> None:
        self.session = session
        self.settings = settings or get_settings()
        config_dir = Path(self.settings.config_dir)
        self.master = master or load_master_resume(
            config_dir / "master_resume.yaml", settings=self.settings
        )
        self.profile = profile or load_profile(config_dir / "profile.yaml")
        self.vocabulary = vocabulary or load_vocabulary(config_dir / "skills.yaml")
        self.library = library or load_library(config_dir / "approved_answers.yaml")
        self.eeo_overrides = load_eeo_overrides(self.settings.eeo_override_path)
        self.today = today or today_utc()
        self.artifact_dir = Path(self.settings.artifact_dir)
        self.tailoring = TailoringService(
            self.master, self.vocabulary, artifact_dir=self.artifact_dir
        )

    async def prepare_batch(
        self, *, limit: int | None = None, batch_id: str | None = None, force: bool = False
    ) -> PrepareReport:
        cap = min(limit or self.settings.daily_batch_cap, self.settings.daily_batch_cap)
        stamp = batch_id or self.today.isoformat()
        report = PrepareReport(batch_id=stamp, started_at=utcnow(), cap=cap)

        candidates = await self._candidates(cap, force=force)
        report.considered = len(candidates)
        prepared: list[PreparedApplication] = []
        skipped: list[SkippedPosting] = []

        for posting in candidates:
            try:
                prepared.append(await self.prepare(posting, batch_id=stamp))
            except (TailoringError, PdfValidationError, PdfConversionError) as exc:
                skipped.append(
                    SkippedPosting(
                        posting_id=str(posting.id),
                        company=posting.company_raw or posting.company,
                        title=posting.title,
                        reason=str(exc),
                    )
                )
                log.warning(
                    "prepare.skipped",
                    posting=str(posting.id),
                    company=posting.company,
                    reason=str(exc)[:300],
                )

        await self.session.commit()
        report.prepared = tuple(prepared)
        report.skipped = tuple(skipped)
        report.finished_at = utcnow()
        log.info(
            "prepare.batch_done",
            batch=stamp,
            cap=cap,
            considered=report.considered,
            prepared=len(prepared),
            skipped=len(skipped),
        )
        return report

    async def prepare(
        self, posting: JobPosting, *, batch_id: str | None = None
    ) -> PreparedApplication:
        target = self.artifact_dir / str(posting.id)
        resume = self.tailoring.tailor(posting, out_dir=target)

        answers = build_answer_sheet(
            posting,
            self.profile,
            self.master,
            self.vocabulary,
            eeo_overrides=self.eeo_overrides,
            today=self.today,
        )
        band = posting.score.band if posting.score else None
        letter = build_cover_letter(posting, resume.selection, self.master, band=band)

        invented = letter_invented_sentences(letter, self.master)
        if invented:
            msg = (
                f"the cover letter for {posting.company} contains text that is in neither "
                f"config/master_resume.yaml nor the posting: {list(invented)[:2]}"
            )
            raise PdfValidationError(msg)

        letter_path = target / "cover_letter.txt"
        letter_path.write_text(letter.text + "\n", encoding="utf-8")
        (target / "answer_sheet.json").write_text(
            json.dumps(answers.as_dict(), indent=2), encoding="utf-8"
        )
        (target / "tailoring_diff.json").write_text(
            json.dumps(resume.diff(), indent=2), encoding="utf-8"
        )

        open_questions = tuple(
            f"{entry.id}: {entry.question_shapes[0] if entry.question_shapes else entry.id}"
            for entry in self.library.unanswered
        )

        prepared = PreparedApplication(
            posting=posting,
            resume=resume,
            answers=answers,
            letter=letter,
            letter_path=letter_path,
            open_questions=open_questions,
        )
        await self._persist(prepared, batch_id)
        return prepared

    # --- persistence ------------------------------------------------------

    async def _persist(self, prepared: PreparedApplication, batch_id: str | None) -> None:
        posting = prepared.posting
        existing = (
            await self.session.execute(
                sa_select(PreparedApplicationRow).where(
                    col(PreparedApplicationRow.job_id) == posting.id
                )
            )
        ).scalar_one_or_none()

        row = existing or PreparedApplicationRow(job_id=posting.id)
        row.batch_id = batch_id
        row.resume_variant = prepared.resume.selection.summary.variant_id
        row.resume_docx_path = str(prepared.resume.docx_path)
        row.resume_pdf_path = str(prepared.resume.pdf_path)
        row.resume_page_count = prepared.resume.page_count
        row.bullets_selected = [b.bullet_id for b in prepared.resume.selection.kept_bullets]
        row.tailoring_diff = prepared.resume.diff()
        row.keyword_coverage_before = prepared.resume.coverage_before.ratio
        row.keyword_coverage_after = prepared.resume.coverage_after.ratio
        row.answer_sheet = prepared.answers.as_dict()
        row.needs_attention = list(prepared.needs_attention)
        row.open_questions = list(prepared.open_questions)
        row.cover_letter = prepared.letter.as_dict()
        row.cover_letter_path = str(prepared.letter_path)
        row.letter_needs_review = prepared.letter.needs_review
        row.prepared_at = utcnow()
        self.session.add(row)

        job = await self.session.get(JobPostingRow, posting.id)
        if job is not None and job.status in {
            ApplicationStatus.SCORED.value,
            ApplicationStatus.DISCOVERED.value,
            ApplicationStatus.QUEUED.value,
        }:
            job.status = ApplicationStatus.PREPARED.value
            self.session.add(job)

    async def _candidates(self, cap: int, *, force: bool) -> list[JobPosting]:
        """Open, unfiltered, still ahead of him, tier A or B, not an agency
        repost, best first.

        The agency exclusion is the one that matters most here. A staffing firm's
        copy of someone else's requisition scores like the real thing, and
        applying to it puts a resume in a pipeline the employer never sees.

        The status exclusion is what keeps the day's batch about work he has not
        done. Without it ``--force`` rebuilt a resume for every application he
        had already sent and every job he had already skipped, and each one took
        one of the twenty five slots away from a job he had not seen.
        """
        query = (
            sa_select(JobPostingRow)
            .where(
                col(JobPostingRow.closed_at).is_(None),
                col(JobPostingRow.filtered).is_(False),
                col(JobPostingRow.is_agency_repost).is_(False),
                col(JobPostingRow.status).not_in([s.value for s in FINISHED_STATUSES]),
                col(JobPostingRow.score_band).in_([b.value for b in PREPARABLE_BANDS]),
            )
            .order_by(col(JobPostingRow.score_total).desc())
        )
        if not force:
            prepared_ids = (
                (await self.session.execute(sa_select(col(PreparedApplicationRow.job_id))))
                .scalars()
                .all()
            )
            if prepared_ids:
                query = query.where(col(JobPostingRow.id).not_in(list(prepared_ids)))

        rows = (await self.session.execute(query.limit(cap))).scalars().all()
        out: list[JobPosting] = []
        for row in rows:
            sightings = (
                (
                    await self.session.execute(
                        sa_select(PostingSightingRow).where(
                            col(PostingSightingRow.job_id) == row.id
                        )
                    )
                )
                .scalars()
                .all()
            )
            out.append(row_to_posting(row, list(sightings)))
        return out
