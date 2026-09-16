"""The read API, against a live database."""

from __future__ import annotations

import re
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest
import pytest_asyncio
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col

from shortlist.adapters.email import GmailAlertAdapter
from shortlist.api.deps import get_session
from shortlist.api.main import create_app
from shortlist.pipeline.ingest import IngestionPipeline
from shortlist.pipeline.prepare import PreparationService
from shortlist.pipeline.targets import load_seed_companies, seed_watchlist
from shortlist.resolver import AtsResolver
from shortlist.settings import Settings, get_settings
from shortlist.tailor.pdf import find_soffice
from shortlist.testing import ReplayTransport, load_messages, load_routes
from tests.conftest import requires_db


@pytest_asyncio.fixture
async def populated(
    session: AsyncSession, settings: Settings, fixture_dir: Path
) -> AsyncIterator[AsyncSession]:
    """A database with one real ingestion run in it."""
    transport = ReplayTransport(load_routes(fixture_dir), strict=False)
    companies = load_seed_companies(Path(settings.config_dir) / "companies.yaml")
    await seed_watchlist(session, companies)
    resolver = AtsResolver(session, settings=settings, transport=transport)
    try:
        for company in companies:
            await resolver.resolve(
                company.name, domain=company.domain, careers_url=company.careers_url
            )
    finally:
        await resolver.aclose()

    pipeline = IngestionPipeline(session, settings=settings, transport=transport)
    adapters = [a for a in await pipeline.build_adapters() if a.name != "email_alerts"]
    adapters.append(
        GmailAlertAdapter(session, settings=settings, messages=load_messages(fixture_dir / "gmail"))
    )
    pipeline._adapters = adapters
    await pipeline.run(trigger="api-test")
    await session.commit()
    yield session


@pytest_asyncio.fixture
async def client(populated: AsyncSession, settings: Settings) -> AsyncIterator[httpx.AsyncClient]:
    app = create_app()
    app.dependency_overrides[get_session] = lambda: populated
    app.dependency_overrides[get_settings] = lambda: settings
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://api") as http:
        yield http


@requires_db
async def test_root_states_the_design_decision(client: httpx.AsyncClient) -> None:
    payload = (await client.get("/")).json()
    assert payload["auto_submit"] is False
    assert "human click" in payload["note"]


@requires_db
async def test_health_and_ready(client: httpx.AsyncClient) -> None:
    health = await client.get("/health")
    assert health.status_code == 200
    assert health.json()["auto_submit"] is False
    assert health.json()["extraction"] in {"llm", "vocabulary"}

    ready = await client.get("/ready")
    assert ready.status_code == 200
    assert ready.json()["database"] == "reachable"


@requires_db
async def test_listing_hides_filtered_closed_and_agency_rows_by_default(
    client: httpx.AsyncClient,
) -> None:
    default = (await client.get("/jobs", params={"limit": 200})).json()
    assert default["total"] > 0
    assert all(not item["is_agency_repost"] for item in default["items"])

    with_agency = (await client.get("/jobs", params={"limit": 200, "include_agency": True})).json()
    assert with_agency["total"] > default["total"], "the fixtures contain agency reposts"

    with_filtered = (
        await client.get("/jobs", params={"limit": 200, "include_filtered": True})
    ).json()
    assert with_filtered["total"] > default["total"]


@requires_db
async def test_listing_sorts_by_score_descending(client: httpx.AsyncClient) -> None:
    items = (await client.get("/jobs", params={"limit": 50})).json()["items"]
    scores = [i["score"] for i in items if i["score"] is not None]
    assert scores == sorted(scores, reverse=True)


@requires_db
async def test_listing_filters_by_band_and_source(client: httpx.AsyncClient) -> None:
    tier_a = (await client.get("/jobs", params={"band": ["tier_a"], "limit": 100})).json()
    assert all(i["band"] == "tier_a" for i in tier_a["items"])

    greenhouse = (await client.get("/jobs", params={"source": "greenhouse", "limit": 100})).json()
    assert greenhouse["total"] > 0
    assert all("greenhouse" in i["sources"] for i in greenhouse["items"])


@requires_db
async def test_today_respects_the_cap_and_excludes_agency_reposts(
    client: httpx.AsyncClient, settings: Settings
) -> None:
    payload = (await client.get("/jobs/today")).json()
    assert payload["cap"] == settings.daily_batch_cap
    assert len(payload["items"]) <= payload["cap"]
    assert all(i["band"] in {"tier_a", "tier_b"} for i in payload["items"])
    assert all(not i["is_agency_repost"] for i in payload["items"])
    assert all(i["explanation"] for i in payload["items"]), "every card explains its score"


@requires_db
async def test_job_detail_carries_the_full_score_breakdown(client: httpx.AsyncClient) -> None:
    listing = (await client.get("/jobs", params={"limit": 1})).json()
    job_id = listing["items"][0]["id"]

    detail = (await client.get(f"/jobs/{job_id}")).json()
    assert detail["description"]
    assert detail["band_reason"]
    names = {c["name"] for c in detail["components"]}
    assert names == {
        "title_match",
        "skill_coverage",
        "semantic_fit",
        "seniority_fit",
        "domain_bonus",
        "company_signal",
    }
    assert abs(sum(c["points"] for c in detail["components"]) - detail["score"]) < 0.05
    assert detail["sightings"], "the detail page shows which sources saw this"
    assert detail["requirements"] is not None


@requires_db
async def test_unknown_job_is_a_404(client: httpx.AsyncClient) -> None:
    response = await client.get("/jobs/00000000-0000-0000-0000-000000000000")
    assert response.status_code == 404


@requires_db
async def test_skip_records_the_reason(client: httpx.AsyncClient) -> None:
    """The reasons are the most useful qualitative signal this system collects."""
    listing = (await client.get("/jobs", params={"limit": 1})).json()
    job_id = listing["items"][0]["id"]

    response = await client.post(
        f"/jobs/{job_id}/skip", params={"reason": "asks for six years of Kubernetes"}
    )
    assert response.status_code == 200
    assert response.json()["status"] == "withdrawn"

    detail = (await client.get(f"/jobs/{job_id}")).json()
    reasons = [f["reason"] for f in detail["filter_flags"] if f["rule"] == "skipped_by_user"]
    assert reasons == ["asks for six years of Kubernetes"]


@requires_db
async def test_runs_endpoint_reports_every_adapter(client: httpx.AsyncClient) -> None:
    runs = (await client.get("/runs")).json()
    assert len(runs) == 1
    adapters = {a["adapter"]: a for a in runs[0]["adapters"]}
    assert "greenhouse" in adapters
    disabled = [a for a in adapters.values() if a["outcome"] == "disabled"]
    assert disabled and all(a["disabled_reason"] for a in disabled)


@requires_db
async def test_companies_endpoint_shows_resolved_boards(client: httpx.AsyncClient) -> None:
    companies = (await client.get("/companies")).json()
    assert len(companies) > 30
    resolved = [c for c in companies if c["ats_vendor"]]
    assert resolved, "the resolver found boards for the seed companies"
    assert any(c["open_roles"] > 0 for c in companies)


@requires_db
async def test_companies_can_be_added_and_deactivated(client: httpx.AsyncClient) -> None:
    created = await client.post(
        "/companies",
        json={"name": "Example Labs", "domain": "example-labs.com", "tags": ["ai_lab"]},
    )
    assert created.status_code == 201
    company_id = created.json()["id"]

    listed = (await client.get("/companies")).json()
    assert any(c["company"] == "Example Labs" for c in listed)

    assert (await client.delete(f"/companies/{company_id}")).status_code == 204
    after = (await client.get("/companies")).json()
    assert not any(c["company"] == "Example Labs" for c in after)
    # Deactivated, never deleted: the postings already ingested stay meaningful.
    all_rows = (await client.get("/companies", params={"active_only": False})).json()
    assert any(c["company"] == "Example Labs" for c in all_rows)


@requires_db
async def test_stats_summarises_the_run(client: httpx.AsyncClient) -> None:
    stats = (await client.get("/stats")).json()
    assert stats["open_postings"] > 0
    assert stats["filtered_postings"] > 0
    assert sum(stats["by_band"].values()) > 0
    assert "greenhouse" in stats["by_source"]
    assert sum(b["count"] for b in stats["score_histogram"]) > 0
    assert stats["last_run"] is not None
    assert stats["last_run"]["status"] in {"succeeded", "partial"}


@requires_db
async def test_skill_gaps_reports_both_kinds_of_gap(client: httpx.AsyncClient) -> None:
    """Two different findings: a skill you lack, and a word the vocabulary lacks."""
    gaps = (await client.get("/stats/skill-gaps", params={"min_score": 0})).json()
    kinds = {g["kind"] for g in gaps}
    assert kinds <= {"missing_from_profile", "unknown_to_vocabulary"}
    assert all(g["postings"] >= 1 for g in gaps)


@requires_db
async def test_openapi_documents_the_submission_policy(client: httpx.AsyncClient) -> None:
    schema = (await client.get("/openapi.json")).json()
    assert "never submits" in schema["info"]["summary"]


def test_cors_allows_only_localhost_and_vercel() -> None:
    app = create_app()
    middleware = [m for m in app.user_middleware if "CORS" in str(m.cls)]
    assert middleware
    options = middleware[0].kwargs
    assert options["allow_credentials"] is False
    pattern = str(options["allow_origin_regex"])
    assert re.search(r"http://localhost:3000", pattern) or re.match(
        pattern, "http://localhost:3000"
    )
    assert re.match(pattern, "https://shortlist.vercel.app")
    assert not re.match(pattern, "https://evil.example.com")
    assert options.get("allow_origins") in (None, [])


@pytest.mark.parametrize("method", ["PUT", "PATCH"])
def test_the_api_exposes_no_general_mutation_verbs(method: str) -> None:
    app = create_app()
    for route in app.routes:
        assert method not in (getattr(route, "methods", set()) or set())


# --- prepared artifacts ----------------------------------------------------


needs_libreoffice = pytest.mark.skipif(
    find_soffice() is None, reason="LibreOffice is required to produce a PDF"
)


@pytest_asyncio.fixture
async def with_prepared(populated: AsyncSession, settings: Settings) -> AsyncIterator[AsyncSession]:
    service = PreparationService(populated, settings=settings)
    await service.prepare_batch(limit=2)
    yield populated


@pytest_asyncio.fixture
async def prepared_client(
    with_prepared: AsyncSession, settings: Settings
) -> AsyncIterator[httpx.AsyncClient]:
    app = create_app()
    app.dependency_overrides[get_session] = lambda: with_prepared
    app.dependency_overrides[get_settings] = lambda: settings
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://api") as http:
        yield http


@requires_db
@needs_libreoffice
async def test_prepared_lists_what_was_built(prepared_client: httpx.AsyncClient) -> None:
    items = (await prepared_client.get("/prepared")).json()
    assert items
    first = items[0]
    assert first["resume_variant"]
    assert first["resume_page_count"] <= 2
    assert first["bullets_selected"]
    assert first["letter_needs_review"] is True
    scores = [item["score_total"] for item in items]
    assert scores == sorted(scores, reverse=True), "the batch is ranked by score"


@requires_db
@needs_libreoffice
async def test_prepared_detail_carries_the_diff_and_the_answer_sheet(
    prepared_client: httpx.AsyncClient,
) -> None:
    job_id = (await prepared_client.get("/prepared")).json()[0]["job_id"]
    detail = (await prepared_client.get(f"/prepared/{job_id}")).json()

    assert detail["tailoring_diff"]["roles"]
    assert detail["tailoring_diff"]["summary_reason"]
    assert detail["answer_sheet"]["answers"]
    assert detail["cover_letter"]["text"].startswith("Dear Hiring Team,")
    assert detail["open_questions"], "the answer library ships unanswered and must say so"


@requires_db
@needs_libreoffice
async def test_the_resume_is_served_as_a_readable_pdf(
    prepared_client: httpx.AsyncClient,
) -> None:
    job_id = (await prepared_client.get("/prepared")).json()[0]["job_id"]
    response = await prepared_client.get(f"/prepared/{job_id}/resume.pdf")
    assert response.status_code == 200
    assert response.headers["content-type"] == "application/pdf"
    assert response.content.startswith(b"%PDF")
    assert "inline" in response.headers.get("content-disposition", "")


@requires_db
@needs_libreoffice
async def test_the_answer_sheet_never_serves_an_answered_demographic_question(
    prepared_client: httpx.AsyncClient,
) -> None:
    """The lock has to hold through the API too, since this is what the browser reads."""
    job_id = (await prepared_client.get("/prepared")).json()[0]["job_id"]
    answers = (await prepared_client.get(f"/prepared/{job_id}")).json()["answer_sheet"]["answers"]
    demographic = [a for a in answers if a["key"].startswith("eeo_")]
    assert len(demographic) == 4
    for answer in demographic:
        assert answer["value"] == "I do not wish to answer"
        assert answer["source"] == "eeo_lock"


@requires_db
async def test_a_posting_with_nothing_prepared_says_so(client: httpx.AsyncClient) -> None:
    jobs = (await client.get("/jobs", params={"limit": 1})).json()["items"]
    response = await client.get(f"/prepared/{jobs[0]['id']}")
    assert response.status_code == 404
    assert "shortlist prepare" in response.json()["detail"]


@requires_db
async def test_an_artifact_outside_the_artifact_directory_is_refused(
    with_prepared: AsyncSession, settings: Settings
) -> None:
    """A row written by an older run must fail closed rather than read what it names.

    The path comes from the database rather than from the request, so this is
    not an injection. It is the weaker failure it protects against: an artifact
    directory that moved, and a route that would happily open /etc/passwd if a
    row ever said so.
    """
    from sqlalchemy import select as sa_select

    from shortlist.db.models import PreparedApplicationRow

    row = (await with_prepared.execute(sa_select(PreparedApplicationRow))).scalars().first()
    if row is None:
        pytest.skip("nothing prepared")
    row.resume_pdf_path = "/etc/passwd"
    with_prepared.add(row)
    await with_prepared.commit()

    app = create_app()
    app.dependency_overrides[get_session] = lambda: with_prepared
    app.dependency_overrides[get_settings] = lambda: settings
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://api"
    ) as http:
        response = await http.get(f"/prepared/{row.job_id}/resume.pdf")
    assert response.status_code == 410
    assert "artifact directory" in response.json()["detail"]


# --- tracking and analytics -------------------------------------------------


@pytest_asyncio.fixture
async def with_outcomes(with_prepared: AsyncSession) -> AsyncIterator[AsyncSession]:
    """A database with applications submitted and replies received.

    Built by driving the real watcher over fabricated mail rather than by
    writing rows directly, so the funnel these tests read is the one the
    production path produces.
    """
    from datetime import timedelta

    from shortlist.adapters.email.gmail_client import GmailMessage
    from shortlist.db.models import ApplicationEventRow, JobPostingRow
    from shortlist.schema.enums import ApplicationStatus
    from shortlist.tracking import GmailWatcher

    now = datetime(2026, 9, 14, 12, tzinfo=UTC)
    rows = (
        (
            await with_prepared.execute(
                select(JobPostingRow).where(
                    col(JobPostingRow.status) == ApplicationStatus.PREPARED.value
                )
            )
        )
        .scalars()
        .all()
    )
    messages = []
    for index, job in enumerate(rows):
        when = now - timedelta(days=4 + index)
        job.status = ApplicationStatus.SUBMITTED.value
        job.updated_at = when
        with_prepared.add(job)
        with_prepared.add(
            ApplicationEventRow(
                job_id=job.id,
                kind="submitted_by_user",
                from_status="prepared",
                to_status="submitted",
                summary="submitted by hand",
                detail={},
                source_ref=f"submitted:{job.id}",
                source="dashboard",
                occurred_at=when,
            )
        )
        body = (
            "After careful consideration we have decided to move forward with other candidates."
            if index % 2
            else "Please complete the coding assessment on HackerRank within 48 hours."
        )
        messages.append(
            GmailMessage(
                message_id=f"api-{index}",
                thread_id=f"t{index}",
                sender=f"careers@{job.company_domain or 'example.com'}",
                subject=f"Your application to {job.company_raw or job.company}",
                received_at=when + timedelta(days=2),
                text_body=body,
            )
        )
    await with_prepared.commit()
    await GmailWatcher(with_prepared).run(messages, now=now)
    yield with_prepared


@pytest_asyncio.fixture
async def outcome_client(
    with_outcomes: AsyncSession, settings: Settings
) -> AsyncIterator[httpx.AsyncClient]:
    app = create_app()
    app.dependency_overrides[get_session] = lambda: with_outcomes
    app.dependency_overrides[get_settings] = lambda: settings
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://api") as http:
        yield http


@requires_db
@needs_libreoffice
async def test_the_funnel_counts_how_far_each_application_got(
    outcome_client: httpx.AsyncClient,
) -> None:
    data = (await outcome_client.get("/analytics")).json()
    stages = {row["stage"]: row["count"] for row in data["funnel"]}

    assert stages["discovered"] >= stages["scored"] >= stages["prepared"]
    assert stages["submitted"] >= 1
    # Counted from the event log, so a rejected application still counts as
    # having reached submitted. The current status alone would lose that.
    assert stages["submitted"] >= stages["assessment"]


@requires_db
@needs_libreoffice
async def test_an_automated_acknowledgement_is_not_counted_as_a_response(
    outcome_client: httpx.AsyncClient,
) -> None:
    """The definition that makes the whole page worth reading.

    Every ATS sends an acknowledgement. Counting one would put the response rate
    near 90 percent and mean nothing.
    """
    from shortlist.api.routers.analytics import RESPONDED_STATUSES

    assert "acknowledged" not in RESPONDED_STATUSES
    data = (await outcome_client.get("/analytics")).json()
    overall = data["response_rate"]["overall"]
    assert overall["responses"] <= overall["applications"]


@requires_db
@needs_libreoffice
async def test_a_cohort_below_the_sample_floor_is_marked_unreliable(
    outcome_client: httpx.AsyncClient,
) -> None:
    """A rate from four applications is not a rate, and the payload says so."""
    data = (await outcome_client.get("/analytics")).json()
    small = [
        c
        for group in data["response_rate"].values()
        if isinstance(group, list)
        for c in group
        if c["applications"] < data["min_sample"]
    ]
    assert small, "the fixture should produce at least one small cohort"
    for cohort in small:
        assert cohort["reliable"] is False
        assert cohort["note"]


@requires_db
@needs_libreoffice
async def test_the_analytics_payload_states_what_it_cannot_tell_you(
    outcome_client: httpx.AsyncClient,
) -> None:
    data = (await outcome_client.get("/analytics")).json()
    joined = " ".join(data["caveats"])
    assert "Company size" in joined
    assert "person replied" in joined


@requires_db
@needs_libreoffice
async def test_the_fill_reliability_table_always_reports_zero_submissions(
    outcome_client: httpx.AsyncClient,
) -> None:
    data = (await outcome_client.get("/analytics")).json()
    for row in data["fill_reliability"]:
        assert row["submitted"] == 0


@requires_db
@needs_libreoffice
async def test_the_digest_leads_with_deadlines(outcome_client: httpx.AsyncClient) -> None:
    data = (await outcome_client.get("/digest", params={"window_hours": 24 * 14})).json()
    assert data["assessment_deadlines"], "the fixture includes an assessment with a deadline"
    assert "Assessments due" in data["markdown"]
    assert data["markdown"].index("Assessments due") < len(data["markdown"])


@requires_db
@needs_libreoffice
async def test_a_follow_up_can_be_recorded_as_sent_but_never_sent(
    outcome_client: httpx.AsyncClient, with_outcomes: AsyncSession
) -> None:
    from shortlist.db.models import FollowUpDraftRow, JobPostingRow

    job = (await with_outcomes.execute(select(JobPostingRow).limit(1))).scalars().one()
    with_outcomes.add(
        FollowUpDraftRow(
            job_id=job.id,
            subject="Following up",
            body="Hello,\n\nA note.\n",
            days_since_submitted=12,
        )
    )
    await with_outcomes.commit()

    listed = (await outcome_client.get("/follow-ups")).json()
    assert listed
    draft = listed[0]
    assert draft["can_be_sent_by_this_system"] is False

    response = await outcome_client.post(f"/follow-ups/{draft['id']}/sent")
    assert response.status_code == 200
    assert response.json()["sent_by_user"] is True

    events = (await outcome_client.get(f"/jobs/{draft['job_id']}/timeline")).json()
    assert any(e["kind"] == "follow_up_sent_by_user" for e in events)


@requires_db
async def test_marking_an_application_submitted_is_idempotent(
    client: httpx.AsyncClient,
) -> None:
    """A person will press it twice, and the second press must not skew the funnel."""
    jobs = (await client.get("/jobs", params={"limit": 20})).json()["items"]
    target = next(j for j in jobs if j["status"] == "scored")

    first = await client.post(f"/jobs/{target['id']}/submitted")
    second = await client.post(f"/jobs/{target['id']}/submitted")
    assert first.status_code == 200
    assert second.status_code == 200
    assert second.json()["status"] == "submitted"

    events = (await client.get(f"/jobs/{target['id']}/timeline")).json()
    submissions = [e for e in events if e["kind"] == "submitted_by_user"]
    assert len(submissions) == 1


@requires_db
async def test_pressing_sent_again_after_a_rewind_repairs_the_status(
    client: httpx.AsyncClient, populated: AsyncSession
) -> None:
    """The bug this handler was rewritten for.

    An ingestion run used to write ``scored`` over the status of a posting the
    user had already submitted. The event row survived, so the next press
    reached the insert, hit the unique constraint and returned a 500, and the
    status could never be repaired by hand.
    """
    from shortlist.db.models import JobPostingRow
    from shortlist.schema.enums import ApplicationStatus

    jobs = (await client.get("/jobs", params={"limit": 20})).json()["items"]
    target = next(j for j in jobs if j["status"] == "scored")
    assert (await client.post(f"/jobs/{target['id']}/submitted")).status_code == 200

    # Rewind it the way an ingestion run used to.
    job = await populated.get(JobPostingRow, uuid.UUID(target["id"]))
    assert job is not None
    job.status = ApplicationStatus.SCORED.value
    populated.add(job)
    await populated.commit()

    again = await client.post(f"/jobs/{target['id']}/submitted")
    assert again.status_code == 200
    assert again.json()["status"] == "submitted"

    events = (await client.get(f"/jobs/{target['id']}/timeline")).json()
    assert len([e for e in events if e["kind"] == "submitted_by_user"]) == 1


@requires_db
async def test_a_submission_event_does_not_drag_a_later_status_backwards(
    client: httpx.AsyncClient, populated: AsyncSession
) -> None:
    """Reconciling is forwards only. A screen is past submitted and stays there."""
    from shortlist.db.models import JobPostingRow
    from shortlist.schema.enums import ApplicationStatus

    jobs = (await client.get("/jobs", params={"limit": 20})).json()["items"]
    target = next(j for j in jobs if j["status"] == "scored")
    assert (await client.post(f"/jobs/{target['id']}/submitted")).status_code == 200

    job = await populated.get(JobPostingRow, uuid.UUID(target["id"]))
    assert job is not None
    job.status = ApplicationStatus.SCREEN.value
    populated.add(job)
    await populated.commit()

    again = await client.post(f"/jobs/{target['id']}/submitted")
    assert again.status_code == 200
    assert again.json()["status"] == "screen"


@requires_db
async def test_marking_a_rejected_application_submitted_is_refused(
    client: httpx.AsyncClient, populated: AsyncSession
) -> None:
    from shortlist.db.models import JobPostingRow
    from shortlist.schema.enums import ApplicationStatus

    job = (await populated.execute(select(JobPostingRow).limit(1))).scalars().one()
    job.status = ApplicationStatus.REJECTED.value
    populated.add(job)
    await populated.commit()

    response = await client.post(f"/jobs/{job.id}/submitted")
    assert response.status_code == 409
    assert "Nothing was changed" in response.json()["detail"]


@requires_db
async def test_the_api_still_exposes_nothing_that_submits_an_application() -> None:
    """Re-checked after Phase 3, against every route the app actually has."""
    app = create_app()
    schema = app.openapi()
    suspicious = [
        path for path in schema["paths"] if re.search(r"apply|send(?!er)", path, re.IGNORECASE)
    ]
    assert not suspicious, suspicious
    for path, operations in schema["paths"].items():
        for method in operations:
            assert method.upper() in {"GET", "POST", "DELETE", "OPTIONS", "HEAD"}, (path, method)
