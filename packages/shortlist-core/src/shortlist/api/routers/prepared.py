"""Read access to what the prepare step produced.

Three shapes, because the dashboard reads them at three different moments: the
list, for the Today page deciding what to show; one application in full, for the
detail page; and the resume itself as bytes, for the inline preview.

The resume route serves a file off disk, so it validates the path against the
row that names it rather than against the filesystem. A path parameter that
reaches an open() call is the classic way a read only service becomes a file
server for its own host, and the fix is not to sanitize the string, it is to
never accept one: the only paths this route will open are the ones already
written into the database by the prepare step.
"""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import FileResponse, PlainTextResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col

from shortlist.api.deps import get_session
from shortlist.api.schemas import PreparedDetail, PreparedSummary
from shortlist.db.models import JobPostingRow, PreparedApplicationRow
from shortlist.schema.enums import ApplicationStatus
from shortlist.settings import Settings, get_settings
from shortlist.tracking.state import has_been_submitted

router = APIRouter(prefix="/prepared", tags=["prepared"])


@router.get("", response_model=list[PreparedSummary])
async def list_prepared(
    session: Annotated[AsyncSession, Depends(get_session)],
    batch: Annotated[str | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
) -> list[PreparedSummary]:
    query = select(PreparedApplicationRow, JobPostingRow).join(
        JobPostingRow, col(PreparedApplicationRow.job_id) == col(JobPostingRow.id)
    )
    if batch:
        query = query.where(col(PreparedApplicationRow.batch_id) == batch)
    query = query.order_by(col(JobPostingRow.score_total).desc().nulls_last()).limit(limit)

    rows = (await session.execute(query)).all()
    return [_summary(prepared, job) for prepared, job in rows]


@router.get("/{job_id}", response_model=PreparedDetail)
async def prepared_detail(
    job_id: uuid.UUID,
    session: Annotated[AsyncSession, Depends(get_session)],
) -> PreparedDetail:
    prepared, job = await _load(session, job_id)
    summary = _summary(prepared, job)
    return PreparedDetail(
        **summary.model_dump(),
        tailoring_diff=prepared.tailoring_diff,
        answer_sheet=prepared.answer_sheet,
        cover_letter=prepared.cover_letter,
        open_questions=list(prepared.open_questions),
    )


@router.get("/{job_id}/resume.pdf", response_class=FileResponse)
async def resume_pdf(
    job_id: uuid.UUID,
    session: Annotated[AsyncSession, Depends(get_session)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> FileResponse:
    prepared, _ = await _load(session, job_id)
    path = _artifact(prepared.resume_pdf_path, settings)
    return FileResponse(
        path,
        media_type="application/pdf",
        # inline so the dashboard can preview it, and a stable download name so
        # saving it produces the file an employer should receive.
        headers={"Content-Disposition": f'inline; filename="{path.name}"'},
    )


@router.get("/{job_id}/resume.docx", response_class=FileResponse)
async def resume_docx(
    job_id: uuid.UUID,
    session: Annotated[AsyncSession, Depends(get_session)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> FileResponse:
    prepared, _ = await _load(session, job_id)
    path = _artifact(prepared.resume_docx_path, settings)
    return FileResponse(
        path,
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        filename=path.name,
    )


@router.get("/{job_id}/cover-letter.txt", response_class=PlainTextResponse)
async def cover_letter(
    job_id: uuid.UUID,
    session: Annotated[AsyncSession, Depends(get_session)],
) -> PlainTextResponse:
    prepared, _ = await _load(session, job_id)
    text = str((prepared.cover_letter or {}).get("text") or "")
    if not text:
        raise HTTPException(status_code=404, detail="no cover letter was generated for this one")
    return PlainTextResponse(text)


async def _load(
    session: AsyncSession, job_id: uuid.UUID
) -> tuple[PreparedApplicationRow, JobPostingRow]:
    row = (
        await session.execute(
            select(PreparedApplicationRow, JobPostingRow)
            .join(JobPostingRow, col(PreparedApplicationRow.job_id) == col(JobPostingRow.id))
            .where(col(PreparedApplicationRow.job_id) == job_id)
        )
    ).first()
    if row is None:
        raise HTTPException(
            status_code=404,
            detail="nothing prepared for that posting yet; run 'shortlist prepare'",
        )
    prepared, job = row
    return prepared, job


def _artifact(stored: str, settings: Settings) -> Path:
    """Resolve a path the prepare step wrote, and refuse anything else.

    The string comes from the database rather than from the request, but it is
    still checked against the artifact directory: a row written by an older
    version, or by a run configured with a different artifact directory, should
    fail closed rather than read whatever it names.

    Settings arrive as a dependency rather than through ``get_settings`` so the
    check reads the same artifact directory the rest of the request does.
    """
    root = Path(settings.artifact_dir).resolve()
    path = Path(stored).resolve()
    if not path.is_relative_to(root):
        raise HTTPException(
            status_code=410,
            detail=(
                "that artifact was written outside the current artifact directory. "
                "Re-run 'shortlist prepare' for this posting."
            ),
        )
    if not path.exists():
        raise HTTPException(
            status_code=410,
            detail="the file is no longer on disk. Re-run 'shortlist prepare' for this posting.",
        )
    return path


def _summary(prepared: PreparedApplicationRow, job: JobPostingRow) -> PreparedSummary:
    letter: dict[str, Any] = prepared.cover_letter or {}
    return PreparedSummary(
        job_id=prepared.job_id,
        batch_id=prepared.batch_id,
        company=job.company_raw or job.company,
        title=job.title,
        score_total=job.score_total,
        score_band=job.score_band,
        apply_url=job.source_url,
        resume_variant=prepared.resume_variant,
        resume_page_count=prepared.resume_page_count,
        bullets_selected=list(prepared.bullets_selected),
        keyword_coverage_before=prepared.keyword_coverage_before,
        keyword_coverage_after=prepared.keyword_coverage_after,
        needs_attention=list(prepared.needs_attention),
        letter_needs_review=prepared.letter_needs_review,
        letter_review_note=str(letter.get("review_note") or ""),
        prepared_at=prepared.prepared_at,
        status=job.status,
        already_sent=has_been_submitted(ApplicationStatus(job.status)),
    )
