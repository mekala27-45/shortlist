"""Row to API model conversion."""

from __future__ import annotations

from typing import Any

from shortlist.api.schemas import (
    AdapterRunOut,
    JobDetail,
    JobSummary,
    RunOut,
    ScoreComponentOut,
    SightingOut,
)
from shortlist.db.models import AdapterRunRow, IngestionRunRow, JobPostingRow, PostingSightingRow
from shortlist.db.repository import row_to_posting
from shortlist.score.recruiter import fold
from shortlist.tracking.state import has_been_submitted


def to_summary(row: JobPostingRow, sightings: list[PostingSightingRow] | None = None) -> JobSummary:
    posting = row_to_posting(row, sightings or [])
    score = posting.score
    reqs = posting.requirements
    return JobSummary(
        id=posting.id,
        already_sent=has_been_submitted(posting.status),
        company=posting.company_raw,
        company_domain=posting.company_domain,
        title=posting.title,
        role=posting.title_normalized,
        location=posting.location.display,
        remote_type=posting.location.remote_type.value,
        employment_type=posting.employment_type.value,
        apply_url=posting.source_url,
        status=posting.status.value,
        score=score.total if score else None,
        band=score.band.value if score else None,
        explanation=score.explanation if score else None,
        strongest_matches=score.strongest_matches if score else [],
        missing_skills=score.missing_skills if score else [],
        salary_min=posting.salary.minimum,
        salary_max=posting.salary.maximum,
        salary_currency=posting.salary.currency,
        salary_posted=posting.salary.is_posted,
        min_years_experience=reqs.min_years_experience if reqs else None,
        max_years_experience=reqs.max_years_experience if reqs else None,
        seniority=reqs.seniority.value if reqs else None,
        posted_at=posting.posted_at,
        first_seen_at=posting.first_seen_at,
        last_seen_at=posting.last_seen_at,
        closed_at=posting.closed_at,
        days_live=posting.days_live,
        age_days_when_seen=posting.age_days_when_seen,
        sources=posting.source_adapters or [posting.source],
        source_confidence=posting.source_confidence.value,
        is_agency_repost=posting.is_agency_repost,
        flags=[str(f.get("rule")) for f in (row.filter_flags or []) if f.get("rule")],
        extraction_method=row.extraction_method,
        recruiter_score=(folded.as_dict() if (folded := fold(row.score)) else None),
    )


def to_detail(row: JobPostingRow, sightings: list[PostingSightingRow]) -> JobDetail:
    summary = to_summary(row, sightings)
    posting = row_to_posting(row, sightings)
    score = posting.score
    return JobDetail(
        **summary.model_dump(),
        description=posting.description_raw,
        description_hash=posting.description_hash,
        requirements=posting.requirements.model_dump(mode="json") if posting.requirements else None,
        components=[
            ScoreComponentOut(
                name=c.name, weight=c.weight, raw=c.raw, points=c.points, detail=c.detail
            )
            for c in (score.components if score else [])
        ],
        matched_skills=score.matched_skills if score else [],
        band_reason=score.band_reason if score else "",
        sightings=[
            SightingOut(
                adapter=s.adapter,
                source_tier=s.source_tier,
                source_confidence=s.source_confidence,
                url=s.url,
                first_seen_at=s.first_seen_at,
                last_seen_at=s.last_seen_at,
                missed_runs=s.missed_runs,
            )
            for s in sightings
        ],
        filter_rule=row.filter_rule,
        filter_reason=row.filter_reason,
        filter_flags=list(row.filter_flags or []),
    )


def to_run(row: IngestionRunRow, adapters: list[AdapterRunRow]) -> RunOut:
    return RunOut(
        id=row.id,
        started_at=row.started_at,
        finished_at=row.finished_at,
        status=row.status,
        trigger=row.trigger,
        raw_postings=row.raw_postings,
        new_postings=row.new_postings,
        merged_postings=row.merged_postings,
        reposts_detected=row.reposts_detected,
        closed_postings=row.closed_postings,
        filtered_postings=row.filtered_postings,
        scored_postings=row.scored_postings,
        extractions_performed=row.extractions_performed,
        extractions_cached=row.extractions_cached,
        notes=dict(row.notes or {}),
        adapters=[
            AdapterRunOut(
                adapter=a.adapter,
                outcome=a.outcome,
                postings_returned=a.postings_returned,
                requests_made=a.requests_made,
                duration_seconds=a.duration_seconds,
                disabled_reason=a.disabled_reason,
                error_count=len(a.errors or []),
                errors=list(a.errors or [])[:10],
            )
            for a in adapters
        ],
    )


def group_sightings(rows: list[PostingSightingRow]) -> dict[Any, list[PostingSightingRow]]:
    grouped: dict[Any, list[PostingSightingRow]] = {}
    for row in rows:
        grouped.setdefault(row.job_id, []).append(row)
    return grouped
