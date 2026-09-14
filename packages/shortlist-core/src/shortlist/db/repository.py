"""The only module that converts between storage rows and domain objects.

Everything above this layer speaks ``JobPosting``. Everything below speaks
``JobPostingRow``. Keeping the mapping in one file means a column change is a
migration plus an edit here, rather than a hunt through the pipeline.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable, Sequence
from datetime import UTC, datetime
from typing import Any, cast

from sqlalchemy import CursorResult, func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col

from shortlist.db.models import (
    UQ_ADAPTER_RUN,
    UQ_COMPANY_ALIAS,
    UQ_SIGHTING_IDENTITY,
    AdapterRunRow,
    CompanyAliasRow,
    EmbeddingCacheRow,
    IngestionRunRow,
    JobPostingRow,
    PostingSightingRow,
    RequirementCacheRow,
    utcnow,
)
from shortlist.schema.canonical import (
    JobPosting,
    Location,
    Salary,
    Score,
    Sighting,
)
from shortlist.schema.enums import (
    ApplicationStatus,
    EmploymentType,
    SourceConfidence,
    SourceTier,
)
from shortlist.schema.requirements import Requirements


def _aware(value: datetime | None) -> datetime | None:
    """Postgres returns aware datetimes; SQLite and tests sometimes do not."""
    if value is None:
        return None
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def row_to_posting(row: JobPostingRow, sightings: Sequence[PostingSightingRow]) -> JobPosting:
    return JobPosting(
        id=row.id,
        dedupe_key=row.dedupe_key,
        source=row.source,
        source_url=row.source_url,
        source_confidence=SourceConfidence(row.source_confidence),
        sightings=[
            Sighting(
                adapter=s.adapter,
                source_tier=SourceTier(s.source_tier),
                source_confidence=SourceConfidence(s.source_confidence),
                url=s.url,
                external_id=s.external_id,
                first_seen_at=_aware(s.first_seen_at) or utcnow(),
                last_seen_at=_aware(s.last_seen_at) or utcnow(),
                missed_runs=s.missed_runs,
            )
            for s in sightings
        ],
        company=row.company,
        company_raw=row.company_raw,
        company_domain=row.company_domain,
        title=row.title,
        title_normalized=row.title_normalized,
        title_key=row.title_key,
        location=Location.model_validate(row.location or {}),
        employment_type=EmploymentType(row.employment_type),
        description_raw=row.description_raw,
        description_hash=row.description_hash,
        salary=Salary.model_validate(row.salary or {}),
        posted_at=_aware(row.posted_at),
        first_seen_at=_aware(row.first_seen_at) or utcnow(),
        last_seen_at=_aware(row.last_seen_at) or utcnow(),
        closed_at=_aware(row.closed_at),
        requirements=Requirements.model_validate(row.requirements) if row.requirements else None,
        score=Score.model_validate(row.score) if row.score else None,
        status=ApplicationStatus(row.status),
        is_agency_repost=row.is_agency_repost,
        agency_repost_of=row.agency_repost_of,
    )


def posting_to_row_values(posting: JobPosting) -> dict[str, Any]:
    """Column values for an upsert. Sightings are written separately."""
    # ``key`` is computed and is stored in its own indexed column, so it is
    # excluded here rather than duplicated inside the JSONB blob.
    location = posting.location.model_dump(mode="json", exclude={"key"})
    return {
        "id": posting.id,
        "dedupe_key": posting.dedupe_key,
        "source": posting.source,
        "source_url": posting.source_url,
        "source_confidence": posting.source_confidence.value,
        "company": posting.company,
        "company_raw": posting.company_raw,
        "company_domain": posting.company_domain,
        "title": posting.title,
        "title_normalized": posting.title_normalized,
        "title_key": posting.title_key,
        "location_key": posting.location.key,
        "location": location,
        "employment_type": posting.employment_type.value,
        "description_raw": posting.description_raw,
        "description_hash": posting.description_hash,
        "salary": posting.salary.model_dump(mode="json"),
        "salary_is_posted": posting.salary.is_posted,
        "posted_at": posting.posted_at,
        "first_seen_at": posting.first_seen_at,
        "last_seen_at": posting.last_seen_at,
        "closed_at": posting.closed_at,
        "requirements": posting.requirements.model_dump(mode="json")
        if posting.requirements
        else None,
        "score": posting.score.model_dump(mode="json") if posting.score else None,
        "score_total": posting.score.total if posting.score else None,
        "score_band": posting.score.band.value if posting.score else None,
        "status": posting.status.value,
        "is_agency_repost": posting.is_agency_repost,
        "agency_repost_of": posting.agency_repost_of,
        "updated_at": utcnow(),
    }


class PostingRepository:
    """Reads and writes postings. Holds no state beyond the session."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get_by_dedupe_key(self, dedupe_key: str) -> JobPosting | None:
        row = (
            await self.session.execute(
                select(JobPostingRow).where(col(JobPostingRow.dedupe_key) == dedupe_key)
            )
        ).scalar_one_or_none()
        if row is None:
            return None
        sightings = await self._sightings_for(row.id)
        return row_to_posting(row, sightings)

    async def get(self, job_id: uuid.UUID) -> JobPosting | None:
        row = await self.session.get(JobPostingRow, job_id)
        if row is None:
            return None
        return row_to_posting(row, await self._sightings_for(job_id))

    async def get_many_by_dedupe_keys(self, keys: Iterable[str]) -> dict[str, JobPosting]:
        key_list = list({k for k in keys if k})
        if not key_list:
            return {}
        rows = (
            (
                await self.session.execute(
                    select(JobPostingRow).where(col(JobPostingRow.dedupe_key).in_(key_list))
                )
            )
            .scalars()
            .all()
        )
        if not rows:
            return {}
        ids = [r.id for r in rows]
        sightings = (
            (
                await self.session.execute(
                    select(PostingSightingRow).where(col(PostingSightingRow.job_id).in_(ids))
                )
            )
            .scalars()
            .all()
        )
        grouped: dict[uuid.UUID, list[PostingSightingRow]] = {}
        for s in sightings:
            grouped.setdefault(s.job_id, []).append(s)
        return {r.dedupe_key: row_to_posting(r, grouped.get(r.id, [])) for r in rows}

    async def peers_for_agency_check(
        self, title_key: str, location_key: str, exclude: uuid.UUID
    ) -> list[JobPosting]:
        """Open postings sharing a title and location, for repost comparison."""
        rows = (
            (
                await self.session.execute(
                    select(JobPostingRow)
                    .where(
                        col(JobPostingRow.title_key) == title_key,
                        col(JobPostingRow.location_key) == location_key,
                        col(JobPostingRow.id) != exclude,
                    )
                    .limit(25)
                )
            )
            .scalars()
            .all()
        )
        return [row_to_posting(r, []) for r in rows]

    async def upsert(self, posting: JobPosting) -> None:
        values = posting_to_row_values(posting)
        insert_values = {**values, "created_at": utcnow()}
        statement = pg_insert(JobPostingRow).values(**insert_values)
        update_cols = {k: statement.excluded[k] for k in values if k not in {"id", "dedupe_key"}}
        await self.session.execute(
            statement.on_conflict_do_update(index_elements=["id"], set_=update_cols)
        )
        await self._write_sightings(posting)

    async def set_filter_verdict(
        self,
        job_id: uuid.UUID,
        *,
        rule: str | None,
        reason: str | None,
        flags: list[dict[str, Any]],
    ) -> None:
        await self.session.execute(
            update(JobPostingRow)
            .where(col(JobPostingRow.id) == job_id)
            .values(
                filtered=rule is not None,
                filter_rule=rule,
                filter_reason=reason,
                filter_flags=flags,
                updated_at=utcnow(),
            )
        )

    async def set_extraction_method(self, job_id: uuid.UUID, method: str) -> None:
        await self.session.execute(
            update(JobPostingRow)
            .where(col(JobPostingRow.id) == job_id)
            .values(extraction_method=method, updated_at=utcnow())
        )

    async def set_agency_flag(
        self, job_id: uuid.UUID, *, original: uuid.UUID | None, similarity: float
    ) -> None:
        await self.session.execute(
            update(JobPostingRow)
            .where(col(JobPostingRow.id) == job_id)
            .values(
                is_agency_repost=True,
                agency_repost_of=original,
                agency_similarity=similarity,
                updated_at=utcnow(),
            )
        )

    async def _sightings_for(self, job_id: uuid.UUID) -> list[PostingSightingRow]:
        return list(
            (
                await self.session.execute(
                    select(PostingSightingRow).where(col(PostingSightingRow.job_id) == job_id)
                )
            )
            .scalars()
            .all()
        )

    async def _write_sightings(self, posting: JobPosting) -> None:
        for sighting in posting.sightings:
            source_ref = (sighting.external_id or sighting.url)[:512]
            statement = pg_insert(PostingSightingRow).values(
                job_id=posting.id,
                adapter=sighting.adapter,
                source_ref=source_ref,
                source_tier=sighting.source_tier.value,
                source_confidence=sighting.source_confidence.value,
                url=sighting.url,
                external_id=sighting.external_id,
                first_seen_at=sighting.first_seen_at,
                last_seen_at=sighting.last_seen_at,
                missed_runs=sighting.missed_runs,
            )
            await self.session.execute(
                statement.on_conflict_do_update(
                    constraint=UQ_SIGHTING_IDENTITY,
                    set_={
                        "url": statement.excluded.url,
                        "source_confidence": statement.excluded.source_confidence,
                        "last_seen_at": statement.excluded.last_seen_at,
                        "missed_runs": statement.excluded.missed_runs,
                    },
                )
            )

    # --- Closed detection -------------------------------------------------

    async def mark_missing_sightings(
        self, adapters_that_succeeded: Sequence[str], run_started_at: datetime
    ) -> int:
        """Increment ``missed_runs`` for postings a successful adapter stopped returning.

        Only adapters that succeeded are considered. This is the whole point:
        an adapter that timed out has said nothing about whether its postings
        still exist, and treating its silence as a closure would close every
        job on that board.
        """
        if not adapters_that_succeeded:
            return 0
        result = await self.session.execute(
            update(PostingSightingRow)
            .where(
                col(PostingSightingRow.adapter).in_(list(adapters_that_succeeded)),
                col(PostingSightingRow.last_seen_at) < run_started_at,
            )
            .values(missed_runs=PostingSightingRow.missed_runs + 1)
        )
        return int(cast("CursorResult[Any]", result).rowcount or 0)

    async def close_exhausted_postings(self, threshold: int, *, now: datetime | None = None) -> int:
        """Close postings whose every sighting has gone missing ``threshold`` times."""
        closed_at = now or utcnow()
        alive = (
            select(col(PostingSightingRow.job_id))
            .where(col(PostingSightingRow.missed_runs) < threshold)
            .distinct()
        )
        result = await self.session.execute(
            update(JobPostingRow)
            .where(
                col(JobPostingRow.closed_at).is_(None),
                col(JobPostingRow.id).not_in(alive),
                col(JobPostingRow.id).in_(select(col(PostingSightingRow.job_id)).distinct()),
            )
            .values(
                closed_at=closed_at, status=ApplicationStatus.CLOSED.value, updated_at=closed_at
            )
        )
        return int(cast("CursorResult[Any]", result).rowcount or 0)

    async def count_open(self) -> int:
        return int(
            (
                await self.session.execute(
                    select(func.count())
                    .select_from(JobPostingRow)
                    .where(col(JobPostingRow.closed_at).is_(None))
                )
            ).scalar_one()
        )


class CacheRepository:
    """Extraction and embedding caches, both keyed by content hash."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get_requirements(self, description_hash: str) -> tuple[Requirements, str] | None:
        row = await self.session.get(RequirementCacheRow, description_hash)
        if row is None:
            return None
        return Requirements.model_validate(row.requirements), row.method

    async def put_requirements(
        self,
        description_hash: str,
        requirements: Requirements,
        *,
        method: str,
        model: str | None,
        prompt_version: str,
        input_tokens: int | None = None,
        output_tokens: int | None = None,
    ) -> None:
        statement = pg_insert(RequirementCacheRow).values(
            description_hash=description_hash,
            requirements=requirements.model_dump(mode="json"),
            method=method,
            model=model,
            prompt_version=prompt_version,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            created_at=utcnow(),
        )
        await self.session.execute(
            statement.on_conflict_do_update(
                index_elements=["description_hash"],
                set_={
                    "requirements": statement.excluded.requirements,
                    "method": statement.excluded.method,
                    "model": statement.excluded.model,
                    "prompt_version": statement.excluded.prompt_version,
                },
            )
        )

    async def get_embedding(self, content_hash: str, model: str) -> list[float] | None:
        row = await self.session.get(EmbeddingCacheRow, (content_hash, model))
        return list(row.vector) if row is not None else None

    async def put_embedding(
        self, content_hash: str, model: str, method: str, vector: list[float]
    ) -> None:
        statement = pg_insert(EmbeddingCacheRow).values(
            content_hash=content_hash,
            model=model,
            method=method,
            dimensions=len(vector),
            vector=vector,
            created_at=utcnow(),
        )
        await self.session.execute(
            statement.on_conflict_do_nothing(index_elements=["content_hash", "model"])
        )


class RunRepository:
    """Ingestion run bookkeeping."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def start(self, trigger: str) -> IngestionRunRow:
        row = IngestionRunRow(status="running", trigger=trigger, started_at=utcnow())
        self.session.add(row)
        await self.session.flush()
        return row

    async def record_adapter(
        self,
        run_id: uuid.UUID,
        *,
        adapter: str,
        outcome: str,
        postings_returned: int,
        requests_made: int,
        duration_seconds: float,
        disabled_reason: str | None,
        errors: list[dict[str, Any]],
    ) -> None:
        statement = pg_insert(AdapterRunRow).values(
            run_id=run_id,
            adapter=adapter,
            outcome=outcome,
            postings_returned=postings_returned,
            requests_made=requests_made,
            duration_seconds=duration_seconds,
            disabled_reason=disabled_reason,
            errors=errors,
        )
        await self.session.execute(
            statement.on_conflict_do_update(
                constraint=UQ_ADAPTER_RUN,
                set_={
                    "outcome": statement.excluded.outcome,
                    "postings_returned": statement.excluded.postings_returned,
                    "errors": statement.excluded.errors,
                },
            )
        )

    async def finish(self, run: IngestionRunRow, status: str, **counters: Any) -> None:
        run.status = status
        run.finished_at = utcnow()
        for key, value in counters.items():
            setattr(run, key, value)
        self.session.add(run)


class AliasRepository:
    """Company name to domain mappings used to merge renamed employers."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def domain_for(self, alias_normalized: str) -> str | None:
        row = (
            await self.session.execute(
                select(CompanyAliasRow).where(
                    col(CompanyAliasRow.alias_normalized) == alias_normalized
                )
            )
        ).scalar_one_or_none()
        return row.company_domain if row else None

    async def domains_for(self, aliases: Iterable[str]) -> dict[str, str]:
        names = list({a for a in aliases if a})
        if not names:
            return {}
        rows = (
            (
                await self.session.execute(
                    select(CompanyAliasRow).where(col(CompanyAliasRow.alias_normalized).in_(names))
                )
            )
            .scalars()
            .all()
        )
        return {r.alias_normalized: r.company_domain for r in rows}

    async def record(
        self, *, alias_raw: str, alias_normalized: str, domain: str, evidence: str
    ) -> None:
        if not alias_normalized or not domain:
            return
        statement = pg_insert(CompanyAliasRow).values(
            alias_normalized=alias_normalized,
            alias_raw=alias_raw,
            company_domain=domain,
            evidence=evidence,
            created_at=utcnow(),
        )
        await self.session.execute(statement.on_conflict_do_nothing(constraint=UQ_COMPANY_ALIAS))
