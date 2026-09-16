"""The ingestion run.

Fetch, normalize, dedupe, extract, filter, score, persist, close. In that order,
once, with every failure recorded rather than raised.

The ordering matters in two places.

Extraction happens before filtering because most hard filters read the extracted
requirements. The cost is bounded by the extraction cache, so a posting seen
before costs nothing, and by the short-description skip, so an alert email
snippet is never sent to a model.

Closing happens after everything else and consults only adapters that actually
succeeded. An adapter that timed out has said nothing about whether its postings
still exist, and treating its silence as a closure would close every job on that
board at once.
"""

from __future__ import annotations

import asyncio
import uuid
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
from sqlalchemy.ext.asyncio import AsyncSession

from shortlist.adapters.aggregators import (
    AdzunaAdapter,
    ArbeitnowAdapter,
    HimalayasAdapter,
    HnHiringAdapter,
    JSearchAdapter,
    RemoteOkAdapter,
    RemotiveAdapter,
    UsaJobsAdapter,
)
from shortlist.adapters.ats import (
    AshbyAdapter,
    GreenhouseAdapter,
    LeverAdapter,
    RecruiteeAdapter,
    SmartRecruitersAdapter,
    WorkableAdapter,
)
from shortlist.adapters.base import Adapter
from shortlist.adapters.email import GmailAlertAdapter
from shortlist.adapters.jsonld import JsonLdCareersAdapter
from shortlist.db.repository import (
    AliasRepository,
    CacheRepository,
    PostingRepository,
    RunRepository,
)
from shortlist.dedupe.agency import AgencyList, classify_repost
from shortlist.dedupe.key import PostingIdentity, build_identity, identity_for_domain
from shortlist.dedupe.merge import is_repost, merge_postings
from shortlist.extract.service import ExtractionService
from shortlist.extract.vocabulary import load_vocabulary
from shortlist.logging_setup import get_logger
from shortlist.normalize.company import normalize_company
from shortlist.normalize.posting import normalize_posting
from shortlist.pipeline.enrich import PartialEnricher
from shortlist.pipeline.targets import (
    ats_targets,
    careers_targets,
    load_seed_companies,
    target_company_names,
)
from shortlist.schema.canonical import SHORTLIST_UUID_NAMESPACE, JobPosting
from shortlist.schema.enums import AdapterOutcome, ApplicationStatus, AtsVendor, RunStatus
from shortlist.schema.raw import AdapterResult, RawPosting
from shortlist.score.candidate import load_candidate
from shortlist.score.config import load_filter_config, load_scoring_config
from shortlist.score.embeddings import Calibration, EmbeddingService
from shortlist.score.filters import apply_filters, flag_counts, rejection_counts
from shortlist.score.scorer import ScoringInputs, score_posting
from shortlist.settings import Settings, get_settings
from shortlist.tracking.state import machine_status

log = get_logger(__name__)


@dataclass(slots=True)
class RunReport:
    """Everything a human needs to know about one run."""

    run_id: str
    started_at: datetime
    finished_at: datetime | None = None
    status: RunStatus = RunStatus.RUNNING

    raw_postings: int = 0
    collapsed_in_batch: int = 0
    unique_postings: int = 0
    new_postings: int = 0
    merged_postings: int = 0
    reposts_detected: int = 0
    agency_flagged: int = 0
    closed_postings: int = 0

    filtered: int = 0
    scored: int = 0
    rejections_by_rule: dict[str, int] = field(default_factory=dict)
    flags_by_rule: dict[str, int] = field(default_factory=dict)
    band_counts: dict[str, int] = field(default_factory=dict)
    score_values: list[float] = field(default_factory=list)

    enrichment: dict[str, Any] = field(default_factory=dict)
    adapters: list[dict[str, Any]] = field(default_factory=list)
    source_refusals: list[dict[str, Any]] = field(default_factory=list)
    extraction: dict[str, Any] = field(default_factory=dict)
    embedding_model: str = ""
    notes: dict[str, Any] = field(default_factory=dict)

    @property
    def duration_seconds(self) -> float:
        if self.finished_at is None:
            return 0.0
        return (self.finished_at - self.started_at).total_seconds()


class IngestionPipeline:
    """One run, end to end."""

    def __init__(
        self,
        session: AsyncSession,
        *,
        settings: Settings | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
        adapters: list[Adapter] | None = None,
        extraction: ExtractionService | None = None,
        embeddings: EmbeddingService | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.session = session
        self.transport = transport

        self.postings = PostingRepository(session)
        self.caches = CacheRepository(session)
        self.runs = RunRepository(session)
        self.aliases = AliasRepository(session)

        config_dir = Path(self.settings.config_dir)
        self.vocabulary = load_vocabulary(config_dir / "skills.yaml")
        self.scoring_config = load_scoring_config(config_dir / "scoring.yaml")
        self.filter_config = load_filter_config(config_dir / "filters.yaml")
        self.candidate = load_candidate(config_dir / "candidate.yaml")
        self.agencies = AgencyList.from_file(config_dir / "agencies.yaml")
        self.seeds = load_seed_companies(config_dir / "companies.yaml")

        self.extraction = extraction or ExtractionService(
            self.caches, settings=self.settings, vocabulary=self.vocabulary
        )
        self.embeddings = embeddings or EmbeddingService(
            self.caches, session, settings=self.settings
        )
        self._adapters = adapters

    # --- Adapter assembly -------------------------------------------------

    async def build_adapters(self) -> list[Adapter]:
        if self._adapters is not None:
            return self._adapters

        kwargs: dict[str, Any] = {"settings": self.settings, "transport": self.transport}
        adapters: list[Adapter] = []

        ats_classes = (
            (GreenhouseAdapter, AtsVendor.GREENHOUSE),
            (LeverAdapter, AtsVendor.LEVER),
            (AshbyAdapter, AtsVendor.ASHBY),
            (WorkableAdapter, AtsVendor.WORKABLE),
            (SmartRecruitersAdapter, AtsVendor.SMARTRECRUITERS),
            (RecruiteeAdapter, AtsVendor.RECRUITEE),
        )
        for adapter_class, vendor in ats_classes:
            targets = await ats_targets(self.session, vendor)
            adapters.append(adapter_class(targets, **kwargs))

        adapters.extend(
            [
                AdzunaAdapter(**kwargs),
                JSearchAdapter(**kwargs),
                RemotiveAdapter(**kwargs),
                RemoteOkAdapter(**kwargs),
                ArbeitnowAdapter(**kwargs),
                HimalayasAdapter(**kwargs),
                UsaJobsAdapter(**kwargs),
                HnHiringAdapter(**kwargs),
            ]
        )

        adapters.append(
            JsonLdCareersAdapter(
                await careers_targets(self.session, self.seeds), self.session, **kwargs
            )
        )
        adapters.append(GmailAlertAdapter(self.session, settings=self.settings))
        return adapters

    # --- The run ----------------------------------------------------------

    async def run(self, *, trigger: str = "manual") -> RunReport:
        run_row = await self.runs.start(trigger)
        started = (
            run_row.started_at.replace(tzinfo=UTC)
            if run_row.started_at.tzinfo is None
            else run_row.started_at
        )
        report = RunReport(run_id=str(run_row.id), started_at=started)
        report.embedding_model = self.embeddings.encoder.model_name

        adapters = await self.build_adapters()
        enumerating = {a.name for a in adapters if a.enumerates_full_listing}
        results = await self._fetch_all(adapters)
        # Only adapters that both succeeded and enumerate a full listing can
        # close anything. See Adapter.enumerates_full_listing.
        closers: list[str] = []

        for result in results:
            outcome = _outcome_for(result)
            if (
                outcome is AdapterOutcome.SUCCEEDED
                and result.adapter in enumerating
                and result.enumerated_fully
            ):
                closers.append(result.adapter)
            report.adapters.append(
                {
                    "adapter": result.adapter,
                    "outcome": outcome.value,
                    "postings": len(result.postings),
                    "requests": result.requests_made,
                    "seconds": round(result.duration_seconds, 2),
                    "disabled_reason": result.disabled_reason,
                    "errors": [e.model_dump(mode="json") for e in result.errors[:20]],
                    "error_count": len(result.errors),
                }
            )
            for error in result.errors:
                if error.kind in {
                    "absent",
                    "robots_disallowed",
                    "rate_limited",
                    "unexpected_content_type",
                    "adapter_failed",
                    "no_jsonld",
                    "gmail_not_configured",
                    "unknown_sender",
                }:
                    report.source_refusals.append(
                        {
                            "adapter": result.adapter,
                            "target": error.target,
                            "kind": error.kind,
                            "status": error.status_code,
                            "message": error.message[:300],
                        }
                    )
            await self.runs.record_adapter(
                run_row.id,
                adapter=result.adapter,
                outcome=outcome.value,
                postings_returned=len(result.postings),
                requests_made=result.requests_made,
                duration_seconds=result.duration_seconds,
                disabled_reason=result.disabled_reason,
                errors=[e.model_dump(mode="json") for e in result.errors[:50]],
            )

        raw: list[RawPosting] = [p for result in results for p in result.postings]
        report.raw_postings = len(raw)
        log.info("ingest.fetched", raw=len(raw), adapters=len(results))

        collapsed = await self._normalize_and_dedupe(raw, report)
        report.unique_postings = len(collapsed)

        # Partial postings are enriched before scoring, so that a snippet from
        # an alert email is either replaced by the employer's own description or
        # is scored, and banded, as the partial thing it is.
        enricher = PartialEnricher(self.session, settings=self.settings, transport=self.transport)
        collapsed = await enricher.enrich(collapsed)
        report.enrichment = {
            "considered": enricher.stats.considered,
            "via_ats": enricher.stats.enriched_via_ats,
            "via_careers": enricher.stats.enriched_via_careers,
            "via_subset_title": enricher.stats.enriched_via_subset_title,
            "unresolvable": enricher.stats.unresolvable,
            "no_match_on_board": enricher.stats.no_match_on_board,
            "ambiguous_title": enricher.stats.ambiguous_title,
        }

        await self._enrich_and_score(collapsed, report)

        report.closed_postings = await self._close_missing(closers, started)
        await self.embeddings.flush_calibration()

        report.finished_at = datetime.now(UTC)
        report.status = _run_status(report)
        await self.runs.finish(
            run_row,
            report.status.value,
            raw_postings=report.raw_postings,
            new_postings=report.new_postings,
            merged_postings=report.merged_postings,
            reposts_detected=report.reposts_detected,
            closed_postings=report.closed_postings,
            filtered_postings=report.filtered,
            scored_postings=report.scored,
            extractions_performed=self.extraction.stats.performed,
            extractions_cached=self.extraction.stats.cached,
            notes={
                "rejections_by_rule": report.rejections_by_rule,
                "flags_by_rule": report.flags_by_rule,
                "band_counts": report.band_counts,
                "embedding_model": report.embedding_model,
                "source_refusals": report.source_refusals[:100],
            },
        )
        report.extraction = {
            "performed": self.extraction.stats.performed,
            "cached": self.extraction.stats.cached,
            "skipped_short": self.extraction.stats.skipped_short,
            "failed": self.extraction.stats.failed,
            "by_method": dict(self.extraction.stats.by_method),
            "provider": type(self.extraction.provider).__name__,
        }
        log.info(
            "ingest.finished",
            run_id=report.run_id,
            status=report.status.value,
            unique=report.unique_postings,
            scored=report.scored,
            filtered=report.filtered,
            seconds=round(report.duration_seconds, 1),
        )
        return report

    async def _fetch_all(self, adapters: list[Adapter]) -> list[AdapterResult]:
        """Run every adapter concurrently. Pacing is per source inside each one."""
        return list(await asyncio.gather(*(adapter.fetch() for adapter in adapters)))

    # --- Normalize and dedupe --------------------------------------------

    async def _normalize_and_dedupe(
        self, raw: list[RawPosting], report: RunReport
    ) -> list[JobPosting]:
        """Collapse the batch, then fold it into what is already stored.

        Aliasing happens before the in-batch collapse, not after, and it uses
        the batch's own knowledge as well as the stored alias table. That
        ordering is what makes the common case work: one requisition arriving
        from Greenhouse with a resolved domain and from an aggregator without
        one is two different keys until the name is mapped onto the domain, and
        the mapping is usually learned in the same run that needs it.
        """
        normalized: list[JobPosting] = []
        for item in raw:
            try:
                normalized.append(normalize_posting(item))
            # One malformed record must not cost the other four hundred.
            except Exception as exc:  # noqa: BLE001
                log.warning(
                    "ingest.normalize_failed",
                    adapter=item.adapter,
                    company=item.company,
                    error=f"{type(exc).__name__}: {exc}",
                )

        domains = await self._domain_map(normalized)
        in_batch: dict[str, JobPosting] = {}
        for posting in normalized:
            keyed = self._rekey(posting, domains)
            existing = in_batch.get(keyed.dedupe_key)
            if existing is not None:
                report.collapsed_in_batch += 1
            in_batch[keyed.dedupe_key] = merge_postings(existing, keyed) if existing else keyed

        await self._record_aliases(in_batch.values())

        stored = await self.postings.get_many_by_dedupe_keys(in_batch)
        out: list[JobPosting] = []

        for key, incoming in in_batch.items():
            existing = stored.get(key)
            if existing is None:
                report.new_postings += 1
                out.append(incoming)
                continue
            if is_repost(existing, incoming, gap_days=self.settings.repost_gap_days):
                # A role that closed and came back weeks later is a new hiring
                # cycle. Merging it would hide that the first application went
                # nowhere, so it is kept as its own posting under a suffixed key.
                report.reposts_detected += 1
                report.new_postings += 1
                out.append(_as_repost(incoming, existing))
                continue
            report.merged_postings += 1
            out.append(merge_postings(existing, incoming))

        return out

    async def _domain_map(self, postings: list[JobPosting]) -> dict[str, str]:
        """Normalized company name to domain, from this batch and from storage.

        The batch half matters more than it looks. A domain resolved by the ATS
        resolver reaches the pipeline on the Greenhouse sighting; the same
        employer arrives from three aggregators with no domain at all. Without
        the batch half, those do not collapse until the next run.
        """
        from_batch: dict[str, str] = {}
        for posting in postings:
            if posting.company_domain:
                from_batch.setdefault(posting.company, posting.company_domain)

        missing = {p.company for p in postings if not p.company_domain}
        stored = await self.aliases.domains_for(missing - set(from_batch))
        return {**from_batch, **stored}

    def _rekey(self, posting: JobPosting, domains: dict[str, str]) -> JobPosting:
        """Move a name-keyed posting onto its employer's domain key."""
        if posting.company_domain:
            return posting
        domain = domains.get(posting.company)
        if not domain:
            return posting
        identity = identity_for_domain(_identity_of(posting), domain)
        return posting.model_copy(
            update={
                "id": identity.posting_id,
                "dedupe_key": identity.dedupe_key,
                "company_domain": domain,
            }
        )

    async def _record_aliases(self, postings: Iterable[JobPosting]) -> None:
        """Learn name to domain mappings from sightings that carry both."""
        for posting in postings:
            if posting.company_domain:
                await self.aliases.record(
                    alias_raw=posting.company_raw,
                    alias_normalized=posting.company,
                    domain=posting.company_domain,
                    evidence=posting.source,
                )

    # --- Extract, filter, score ------------------------------------------

    async def _enrich_and_score(self, postings: list[JobPosting], report: RunReport) -> None:
        """Extract, filter and score, in that order.

        Extraction runs before filtering because most hard filters read the
        extracted requirements. Similarities are computed for the whole batch
        before any scoring, because the semantic component ranks a posting
        within a distribution and on a cold start that distribution is this
        run.
        """
        watchlist = await target_company_names(self.session)
        reference = await self.embeddings.embed(self.candidate.semantic_profile)

        # Pass one: extract, flag agencies, filter.
        survivors: list[tuple[JobPosting, Any]] = []
        outcomes = []

        for posting in postings:
            if posting.requirements is None:
                extracted = await self.extraction.requirements_for(posting)
                if extracted is not None:
                    requirements, method = extracted
                    posting.requirements = requirements
                    await self.postings.upsert(posting)
                    await self.postings.set_extraction_method(posting.id, method.value)

            await self._flag_agency(posting, report)

            outcome = apply_filters(posting, self.filter_config)
            outcomes.append(outcome)

            if outcome.rejected:
                report.filtered += 1
                posting.status = machine_status(posting.status, ApplicationStatus.DISCOVERED)
                await self.postings.upsert(posting)
                await self.postings.set_filter_verdict(
                    posting.id,
                    rule=outcome.rejected_by.rule if outcome.rejected_by else None,
                    reason=outcome.rejected_by.reason if outcome.rejected_by else None,
                    flags=[f.model_dump(mode="json") for f in outcome.flags],
                )
                continue

            survivors.append((posting, outcome))

        # Pass two: similarities for everything that survived, then the
        # calibration those similarities are ranked against.
        similarities: dict[uuid.UUID, float] = {}
        for posting, _outcome in survivors:
            if posting.description_raw:
                similarities[posting.id] = await self.embeddings.similarity(
                    posting.description_raw,
                    reference,
                    digest=posting.description_hash or None,
                )

        calibration = await self._calibration_for(list(similarities.values()))
        report.notes["calibration"] = {
            "model": calibration.model,
            "samples": calibration.count,
            "source": "stored" if calibration.count > len(similarities) else "this run",
        }

        # Pass three: score.
        bands: Counter[str] = Counter()
        for posting, outcome in survivors:
            inputs = ScoringInputs(
                candidate=self.candidate,
                config=self.scoring_config,
                vocabulary=self.vocabulary,
                calibration=calibration,
                semantic_similarity=similarities.get(posting.id, 0.0),
                is_target_company=normalize_company(posting.company_raw) in watchlist,
            )
            posting.score = score_posting(posting, inputs, flags=outcome.flags)
            # The score is a fact about the posting and always updates. The
            # status is a record of what the user did with it, so a re-run may
            # only advance it: see machine_status.
            posting.status = machine_status(posting.status, ApplicationStatus.SCORED)
            report.scored += 1
            report.score_values.append(posting.score.total)
            bands[posting.score.band.value] += 1

            await self.postings.upsert(posting)
            await self.postings.set_filter_verdict(
                posting.id,
                rule=None,
                reason=None,
                flags=[f.model_dump(mode="json") for f in outcome.flags],
            )

        report.rejections_by_rule = rejection_counts(outcomes)
        report.flags_by_rule = flag_counts(outcomes)
        report.band_counts = dict(bands)

    async def _calibration_for(self, batch_values: list[float]) -> Calibration:
        """The stored distribution when it is deep enough, this run's otherwise."""
        stored = await self.embeddings.load_calibration()
        threshold = int(self.scoring_config.semantic.get("min_samples_for_percentile", 60))
        if stored.ready and stored.count >= threshold:
            return stored
        if batch_values:
            return Calibration.from_batch(self.embeddings.encoder.model_name, batch_values)
        return stored

    async def _flag_agency(self, posting: JobPosting, report: RunReport) -> None:
        if posting.is_agency_repost or not self.agencies.matches(posting.company_raw):
            return
        peers = await self.postings.peers_for_agency_check(
            posting.title_key, posting.location.key, posting.id
        )
        verdict = classify_repost(posting, peers, self.agencies)
        if not verdict.is_repost:
            return
        posting.is_agency_repost = True
        if verdict.matched_original_id:
            posting.agency_repost_of = uuid.UUID(verdict.matched_original_id)
        report.agency_flagged += 1
        await self.postings.upsert(posting)
        await self.postings.set_agency_flag(
            posting.id, original=posting.agency_repost_of, similarity=verdict.similarity
        )

    # --- Closing ----------------------------------------------------------

    async def _close_missing(self, closers: list[str], run_started: datetime) -> int:
        """Close postings that a listing source stopped returning.

        Two conditions, both necessary. The adapter has to have succeeded, since
        one that failed has said nothing about its postings and treating that
        silence as a closure would wipe a whole board. And it has to enumerate a
        full listing, since an alert email that does not mention a job again
        tomorrow is not evidence the job is gone.
        """
        if not closers:
            log.warning(
                "ingest.no_closing_adapters",
                detail="no listing source succeeded, so nothing is closed this run",
            )
            return 0
        await self.postings.mark_missing_sightings(closers, run_started)
        return await self.postings.close_exhausted_postings(self.settings.closed_after_missed_runs)


def _identity_of(posting: JobPosting) -> PostingIdentity:
    return build_identity(
        company=posting.company_raw,
        company_domain=posting.company_domain,
        title=posting.title,
        location=posting.location,
    )


def _as_repost(incoming: JobPosting, previous: JobPosting) -> JobPosting:
    """Give a genuine repost its own identity so it does not overwrite the closed row."""
    cycle = (previous.closed_at or previous.last_seen_at).strftime("%Y%m%d")
    key = f"{incoming.dedupe_key}:repost:{cycle}"
    return incoming.model_copy(
        update={"dedupe_key": key, "id": uuid.uuid5(SHORTLIST_UUID_NAMESPACE, key)}
    )


def _outcome_for(result: AdapterResult) -> AdapterOutcome:
    if result.disabled_reason:
        return AdapterOutcome.DISABLED
    if not result.succeeded:
        return AdapterOutcome.FAILED
    return AdapterOutcome.SUCCEEDED


def _run_status(report: RunReport) -> RunStatus:
    outcomes = [a["outcome"] for a in report.adapters]
    if not outcomes:
        return RunStatus.FAILED
    failed = sum(1 for o in outcomes if o == AdapterOutcome.FAILED.value)
    ran = sum(1 for o in outcomes if o != AdapterOutcome.DISABLED.value)
    if ran == 0:
        return RunStatus.FAILED
    if failed == 0:
        return RunStatus.SUCCEEDED
    if failed == ran:
        return RunStatus.FAILED
    return RunStatus.PARTIAL
