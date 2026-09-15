"""Driving the prepared batch through a browser, and recording what happened.

Runs on the user's machine rather than in the cloud, because the point is a
browser he can see, signed into accounts that are his. Everything else in this
system runs on a schedule; this is the one part that runs because he sat down.

One browser context for the whole batch, one tab per application, all left open.
The tabs are the deliverable: he moves through them, reads each form, and clicks
submit himself. Closing them would be tidier and would take the work away.
"""

from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import select as sa_select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col

from shortlist.answers.library import AnswerLibrary, load_library
from shortlist.answers.profile import Profile, load_profile
from shortlist.answers.sheet import build_answer_sheet
from shortlist.browser.context import user_session
from shortlist.browser.fieldmap import load_all_field_maps
from shortlist.browser.fill import FillResult, Outcome
from shortlist.browser.session import ApplicationInput, drive_one
from shortlist.db.models import (
    ApplicationEventRow,
    FillRunRow,
    JobPostingRow,
    PostingSightingRow,
    PreparedApplicationRow,
    utcnow,
)
from shortlist.db.repository import row_to_posting
from shortlist.extract.vocabulary import load_vocabulary
from shortlist.logging_setup import get_logger
from shortlist.schema.enums import ApplicationStatus
from shortlist.settings import Settings, get_settings
from shortlist.tailor.master import load_master_resume

log = get_logger(__name__)


@dataclass(slots=True)
class FillReport:
    started_at: datetime
    finished_at: datetime | None = None
    results: list[tuple[str, str, FillResult]] = field(default_factory=list)

    @property
    def by_outcome(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        for _, _, result in self.results:
            counts[result.outcome.value] = counts.get(result.outcome.value, 0) + 1
        return counts

    def as_dict(self) -> dict[str, Any]:
        return {
            "started_at": self.started_at.isoformat(),
            "finished_at": self.finished_at.isoformat() if self.finished_at else None,
            "count": len(self.results),
            "by_outcome": self.by_outcome,
            # Stated rather than implied. A reader of this file should not have
            # to infer it from the absence of a submit count.
            "submitted": 0,
            "applications": [
                {"posting_id": pid, "company": company, **result.as_dict()}
                for pid, company, result in self.results
            ],
        }


class FillService:
    def __init__(
        self,
        session: AsyncSession,
        *,
        settings: Settings | None = None,
        library: AnswerLibrary | None = None,
        profile: Profile | None = None,
    ) -> None:
        self.session = session
        self.settings = settings or get_settings()
        config_dir = Path(self.settings.config_dir)
        self.master = load_master_resume(config_dir / "master_resume.yaml", settings=self.settings)
        self.profile = profile or load_profile(config_dir / "profile.yaml")
        self.vocabulary = load_vocabulary(config_dir / "skills.yaml")
        self.library = library or load_library(config_dir / "approved_answers.yaml")
        self.maps = load_all_field_maps(config_dir / "ats_maps")
        self.artifact_dir = Path(self.settings.artifact_dir)

    async def candidates(self, limit: int) -> list[tuple[JobPostingRow, PreparedApplicationRow]]:
        """Prepared, not yet submitted, best first.

        A posting already past ``submitted`` is excluded: re-filling a form for
        an application that is out is how a duplicate gets sent.
        """
        rows = (
            await self.session.execute(
                sa_select(JobPostingRow, PreparedApplicationRow)
                .join(
                    PreparedApplicationRow,
                    col(PreparedApplicationRow.job_id) == col(JobPostingRow.id),
                )
                .where(
                    col(JobPostingRow.status).in_(
                        [
                            ApplicationStatus.PREPARED.value,
                            ApplicationStatus.QUEUED.value,
                        ]
                    ),
                    col(JobPostingRow.closed_at).is_(None),
                )
                .order_by(col(JobPostingRow.score_total).desc().nulls_last())
                .limit(limit)
            )
        ).all()
        return [(job, prepared) for job, prepared in rows]

    async def _to_input(
        self, job: JobPostingRow, prepared: PreparedApplicationRow
    ) -> ApplicationInput:
        sightings = (
            (
                await self.session.execute(
                    sa_select(PostingSightingRow).where(col(PostingSightingRow.job_id) == job.id)
                )
            )
            .scalars()
            .all()
        )
        posting = row_to_posting(job, list(sightings))
        answers = build_answer_sheet(
            posting,
            self.profile,
            self.master,
            self.vocabulary,
            eeo_overrides={},
            today=utcnow().date(),
        )
        letter = str((prepared.cover_letter or {}).get("text") or "") or None
        resume = _existing(prepared.resume_pdf_path)
        return ApplicationInput(
            posting_id=str(job.id),
            company=job.company_raw or job.company,
            title=job.title,
            apply_url=job.source_url,
            answers=answers,
            resume_path=resume,
            cover_letter=letter,
        )

    async def run(self, *, limit: int = 10, json_report: Path | None = None) -> FillReport:
        report = FillReport(started_at=utcnow())
        pairs = await self.candidates(limit)
        if not pairs:
            report.finished_at = utcnow()
            return report

        inputs = [(job, await self._to_input(job, prepared)) for job, prepared in pairs]

        async with user_session(self.settings) as context:
            for job, application in inputs:
                result = await drive_one(
                    context,
                    application,
                    self.maps,
                    artifact_dir=self.artifact_dir,
                    library=self.library,
                )
                await self._record(job, result)
                report.results.append((application.posting_id, application.company, result))

        await self.session.commit()
        report.finished_at = utcnow()
        if json_report is not None:
            await asyncio.to_thread(_write_report, json_report, report.as_dict())
        log.info(
            "fill.batch_done",
            count=len(report.results),
            outcomes=report.by_outcome,
            submitted=0,
        )
        return report

    async def _record(self, job: JobPostingRow, result: FillResult) -> None:
        row = FillRunRow(
            job_id=job.id,
            ats_vendor=result.vendor.value,
            detection_confidence=int(result.detection.confidence),
            detection_reason=result.detection.reason,
            outcome=result.outcome.value,
            blocked_by=result.blocked_by.value if result.blocked_by else None,
            fields_filled=len(result.filled),
            filled=[{"name": f.name, "kind": f.kind} for f in result.filled],
            needs_attention=[item.as_dict() for item in result.attention],
            wizard_steps=[dict(step) for step in result.wizard_steps],
            screenshot_path=str(result.screenshot_path) if result.screenshot_path else None,
            submit_control_found=result.submit_control_found,
            submitted=False,
            note=result.note,
            started_at=result.started_at,
            finished_at=result.finished_at or datetime.now(UTC),
        )
        self.session.add(row)
        await self.session.flush()

        self.session.add(
            ApplicationEventRow(
                job_id=job.id,
                kind=f"fill_{result.outcome.value}",
                from_status=job.status,
                to_status=job.status,
                summary=result.note[:500],
                detail={
                    "vendor": result.vendor.value,
                    "filled": len(result.filled),
                    "attention": len(result.attention),
                    "submitted": False,
                },
                source_ref=f"fill:{row.id}",
                source="fill_driver",
            )
        )


def _write_report(path: Path, payload: dict[str, Any]) -> None:
    """Off the loop. The batch has a browser attached to it and every other
    application is waiting behind whatever this thread is doing."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2), encoding="utf-8")


def _existing(path: str | None) -> Path | None:
    """The resume, if it is still on disk.

    Checked synchronously and off the event loop, which is the reason it is a
    function rather than a condition inline: a filesystem stat inside a
    coroutine blocks every other application in the batch behind it.
    """
    if not path:
        return None
    candidate = Path(path)
    return candidate if candidate.exists() else None


def outcome_line(company: str, title: str, result: FillResult) -> str:
    """One line per application, for the terminal."""
    marker = {
        Outcome.PREPARED: "ready",
        Outcome.NEEDS_ATTENTION: "needs you",
        Outcome.BLOCKED: "blocked",
        Outcome.UNSUPPORTED: "not supported",
        Outcome.FAILED: "failed",
    }[result.outcome]
    return (
        f"  {marker:<14} {company[:22]:<24} {title[:38]:<40} "
        f"{result.vendor.value:<16} {len(result.filled):>2} filled  "
        f"{len(result.attention):>2} for you"
    )
