"""The read API, against a live database."""

from __future__ import annotations

import re
from collections.abc import AsyncIterator
from pathlib import Path

import httpx
import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncSession

from shortlist.adapters.email import GmailAlertAdapter
from shortlist.api.deps import get_session
from shortlist.api.main import create_app
from shortlist.pipeline.ingest import IngestionPipeline
from shortlist.pipeline.targets import load_seed_companies, seed_watchlist
from shortlist.resolver import AtsResolver
from shortlist.settings import Settings, get_settings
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
