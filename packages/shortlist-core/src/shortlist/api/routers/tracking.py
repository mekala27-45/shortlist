"""What came back: the digest, the follow ups, and the review queue.

Two write endpoints here and both record a human decision, which is the same
rule the rest of this API follows. Dismissing a follow up draft says "I am not
sending this"; marking one sent says "I sent it myself", because nothing in this
system can send mail and the dashboard should not imply otherwise.
"""

from __future__ import annotations

import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col

from shortlist.api.deps import get_session
from shortlist.db.models import (
    ApplicationEventRow,
    FollowUpDraftRow,
    InboundMessageRow,
    JobPostingRow,
    utcnow,
)
from shortlist.pipeline.digest import build_digest

router = APIRouter(tags=["tracking"])


@router.get("/digest")
async def digest(
    session: Annotated[AsyncSession, Depends(get_session)],
    window_hours: Annotated[int, Query(ge=1, le=336)] = 24,
) -> dict[str, Any]:
    """New tier A postings and anything with a deadline, as of now."""
    built = await build_digest(session, window_hours=window_hours)
    return {**built.as_dict(), "markdown": built.as_markdown()}


@router.get("/follow-ups")
async def follow_ups(
    session: Annotated[AsyncSession, Depends(get_session)],
    include_handled: Annotated[bool, Query()] = False,
) -> list[dict[str, Any]]:
    query = select(FollowUpDraftRow, JobPostingRow).join(
        JobPostingRow, col(FollowUpDraftRow.job_id) == col(JobPostingRow.id)
    )
    if not include_handled:
        query = query.where(
            col(FollowUpDraftRow.dismissed).is_(False),
            col(FollowUpDraftRow.sent_by_user).is_(False),
        )
    rows = (
        await session.execute(query.order_by(col(FollowUpDraftRow.days_since_submitted).desc()))
    ).all()
    return [
        {
            "id": row.id,
            "job_id": str(job.id),
            "company": job.company_raw or job.company,
            "title": job.title,
            "subject": row.subject,
            "body": row.body,
            "days_since_submitted": row.days_since_submitted,
            "dismissed": row.dismissed,
            "sent_by_user": row.sent_by_user,
            # Stated on every row. The dashboard shows a copy button, not a
            # send button, and this is the field that says why.
            "can_be_sent_by_this_system": False,
            "created_at": row.created_at.isoformat(),
        }
        for row, job in rows
    ]


@router.post("/follow-ups/{draft_id}/dismiss")
async def dismiss_follow_up(
    draft_id: int,
    session: Annotated[AsyncSession, Depends(get_session)],
) -> dict[str, Any]:
    row = await session.get(FollowUpDraftRow, draft_id)
    if row is None:
        raise HTTPException(status_code=404, detail="no draft with that id")
    row.dismissed = True
    session.add(row)
    await session.commit()
    return {"id": draft_id, "dismissed": True}


@router.post("/follow-ups/{draft_id}/sent")
async def mark_follow_up_sent(
    draft_id: int,
    session: Annotated[AsyncSession, Depends(get_session)],
) -> dict[str, Any]:
    """Record that the user sent this one himself.

    There is no endpoint that sends it. This records that a person did.
    """
    row = await session.get(FollowUpDraftRow, draft_id)
    if row is None:
        raise HTTPException(status_code=404, detail="no draft with that id")
    row.sent_by_user = True
    session.add(row)
    session.add(
        ApplicationEventRow(
            job_id=row.job_id,
            kind="follow_up_sent_by_user",
            summary=f"follow up sent by hand after {row.days_since_submitted} days",
            detail={"draft_id": draft_id, "sent_by_system": False},
            source_ref=f"followup-sent:{draft_id}",
            source="dashboard",
            occurred_at=utcnow(),
        )
    )
    await session.commit()
    return {"id": draft_id, "sent_by_user": True}


@router.get("/inbox/review")
async def review_queue(
    session: Annotated[AsyncSession, Depends(get_session)],
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> list[dict[str, Any]]:
    """Messages the matcher could not place.

    Queued rather than dropped. An unmatched rejection is still the most useful
    mail in the inbox, and if the matcher could not work out which application
    it was about, that is a fact about the matcher.
    """
    rows = (
        (
            await session.execute(
                select(InboundMessageRow)
                .where(col(InboundMessageRow.needs_review).is_(True))
                .order_by(col(InboundMessageRow.received_at).desc())
                .limit(limit)
            )
        )
        .scalars()
        .all()
    )
    return [
        {
            "message_id": row.message_id,
            "sender": row.sender,
            "subject": row.subject,
            "snippet": row.snippet[:300],
            "classification": row.classification,
            "confidence": round(row.classification_confidence, 3),
            "classification_reason": row.classification_reason,
            "match_reason": row.match_reason,
            "job_id": str(row.job_id) if row.job_id else None,
            "received_at": row.received_at.isoformat() if row.received_at else None,
        }
        for row in rows
    ]


@router.get("/jobs/{job_id}/timeline")
async def timeline(
    job_id: uuid.UUID,
    session: Annotated[AsyncSession, Depends(get_session)],
) -> list[dict[str, Any]]:
    """Everything that happened to one application, in order."""
    rows = (
        (
            await session.execute(
                select(ApplicationEventRow)
                .where(col(ApplicationEventRow.job_id) == job_id)
                .order_by(col(ApplicationEventRow.occurred_at).asc())
            )
        )
        .scalars()
        .all()
    )
    return [
        {
            "kind": row.kind,
            "from_status": row.from_status,
            "to_status": row.to_status,
            "summary": row.summary,
            "detail": row.detail,
            "source": row.source,
            "occurred_at": row.occurred_at.isoformat(),
        }
        for row in rows
    ]
