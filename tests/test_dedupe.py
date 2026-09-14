"""Deduplication, with the cases that actually occur.

Every one of these is a real pattern from a real job search, and every one of
them is a way a naive implementation produces either four rows for one job or
one row for four jobs.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from shortlist.dedupe.agency import AgencyList, classify_repost, description_similarity
from shortlist.dedupe.key import build_identity, identity_for_domain
from shortlist.dedupe.merge import is_repost, merge_postings
from shortlist.normalize.posting import normalize_posting
from shortlist.schema.canonical import JobPosting
from shortlist.schema.enums import SourceConfidence, SourceTier
from shortlist.schema.raw import RawPosting

NOW = datetime(2026, 9, 14, 12, tzinfo=UTC)

DESCRIPTION = (
    "Build demand elasticity and forecasting models that drive markdown decisions "
    "across regions. Ship models into the merchandising API and measure their revenue "
    "impact with an A/B testing harness. Work in Python, SQL and PySpark on Databricks, "
    "with MLflow for tracking and the model registry. Requirements: 3 to 6 years of "
    "applied machine learning experience in retail or marketplace pricing."
)


def raw(
    *,
    adapter: str,
    tier: SourceTier,
    company: str = "Scale AI",
    title: str = "Machine Learning Engineer, Pricing",
    url: str = "https://jobs.lever.co/scale/abc/apply",
    domain: str | None = None,
    location: str | None = "Remote - US",
    description: str = DESCRIPTION,
    confidence: SourceConfidence = SourceConfidence.FULL,
    posted_at: datetime | None = None,
) -> RawPosting:
    return RawPosting(
        adapter=adapter,
        source_tier=tier,
        source_confidence=confidence,
        fetched_at=NOW,
        company=company,
        company_domain=domain,
        title=title,
        apply_url=url,
        location_raw=location,
        description_raw=description,
        posted_at=posted_at or NOW - timedelta(days=3),
    )


def test_one_requisition_from_four_sources_collapses_to_one_row() -> None:
    sightings = [
        raw(adapter="lever", tier=SourceTier.ATS, domain="scale.com"),
        raw(
            adapter="adzuna",
            tier=SourceTier.AGGREGATOR,
            domain="scale.com",
            url="https://www.adzuna.com/land/ad/9911?utm_source=x",
            title="Machine Learning Engineer, Pricing (Remote)",
        ),
        raw(
            adapter="jsearch",
            tier=SourceTier.AGGREGATOR,
            domain="scale.com",
            url="https://www.google.com/search?q=jobs#htivrt=jobs",
            location="Remote, United States",
        ),
        raw(
            adapter="email_alerts",
            tier=SourceTier.EMAIL_ALERT,
            domain="scale.com",
            url="https://www.linkedin.com/comm/jobs/view/4123456789",
            description="Machine Learning Engineer, Pricing at Scale AI",
            confidence=SourceConfidence.PARTIAL,
        ),
    ]

    merged: JobPosting | None = None
    for item in sightings:
        posting = normalize_posting(item, now=NOW)
        merged = posting if merged is None else merge_postings(merged, posting)

    assert merged is not None
    assert len({normalize_posting(s, now=NOW).dedupe_key for s in sightings}) == 1
    assert len(merged.sightings) == 4
    assert merged.source_confidence is SourceConfidence.FULL
    assert "elasticity" in merged.description_raw, "the full description must survive"
    # The direct ATS link wins over both aggregator redirects and the alert link.
    assert "lever.co" in merged.source_url


def test_the_apply_url_is_never_an_aggregator_redirect_when_an_ats_link_exists() -> None:
    ats = normalize_posting(raw(adapter="lever", tier=SourceTier.ATS, domain="scale.com"), now=NOW)
    aggregator = normalize_posting(
        raw(
            adapter="adzuna",
            tier=SourceTier.AGGREGATOR,
            domain="scale.com",
            url="https://www.adzuna.com/land/ad/9911",
        ),
        now=NOW,
    )
    # Merge in both orders: the rule must not depend on arrival order.
    assert "lever.co" in merge_postings(ats, aggregator).source_url
    assert "lever.co" in merge_postings(aggregator, ats).source_url


def test_a_partial_description_never_overwrites_a_full_one() -> None:
    full = normalize_posting(raw(adapter="lever", tier=SourceTier.ATS, domain="scale.com"), now=NOW)
    partial = normalize_posting(
        raw(
            adapter="email_alerts",
            tier=SourceTier.EMAIL_ALERT,
            domain="scale.com",
            description="Two line snippet",
            confidence=SourceConfidence.PARTIAL,
        ),
        now=NOW,
    )
    assert "elasticity" in merge_postings(full, partial).description_raw
    assert "elasticity" in merge_postings(partial, full).description_raw


def test_two_levels_of_the_same_role_are_two_requisitions() -> None:
    mid = normalize_posting(raw(adapter="lever", tier=SourceTier.ATS, title="ML Engineer"), now=NOW)
    senior = normalize_posting(
        raw(adapter="lever", tier=SourceTier.ATS, title="Senior ML Engineer"), now=NOW
    )
    assert mid.dedupe_key != senior.dedupe_key


def test_a_company_that_renamed_itself_merges_once_the_domain_is_known() -> None:
    """Two names, one domain. The alias layer is the only place this is allowed."""
    old_name = normalize_posting(
        raw(adapter="remotive", tier=SourceTier.AGGREGATOR, company="Weights & Biases"), now=NOW
    )
    new_name = normalize_posting(
        raw(
            adapter="greenhouse",
            tier=SourceTier.ATS,
            company="WandB",
            domain="wandb.ai",
            url="https://boards.greenhouse.io/wandb/jobs/1",
        ),
        now=NOW,
    )
    assert old_name.dedupe_key != new_name.dedupe_key

    rekeyed = identity_for_domain(
        build_identity(
            company=old_name.company_raw,
            company_domain=None,
            title=old_name.title,
            location=old_name.location,
        ),
        "wandb.ai",
    )
    assert rekeyed.dedupe_key == new_name.dedupe_key


def test_a_role_reposted_after_it_closed_is_a_new_requisition() -> None:
    """Merging a repost into the closed row hides that the first application died."""
    original = normalize_posting(
        raw(adapter="lever", tier=SourceTier.ATS), now=NOW - timedelta(days=60)
    )
    original.closed_at = NOW - timedelta(days=40)
    fresh = normalize_posting(raw(adapter="lever", tier=SourceTier.ATS), now=NOW)

    assert is_repost(original, fresh, gap_days=21) is True
    # The same role reappearing after a short gap is the same requisition, not
    # a new one: boards go quiet for a few days all the time.
    recent = normalize_posting(raw(adapter="lever", tier=SourceTier.ATS), now=NOW)
    original.closed_at = NOW - timedelta(days=3)
    assert is_repost(original, recent, gap_days=21) is False


def test_an_open_posting_seen_again_is_never_a_repost() -> None:
    original = normalize_posting(
        raw(adapter="lever", tier=SourceTier.ATS), now=NOW - timedelta(days=5)
    )
    fresh = normalize_posting(raw(adapter="lever", tier=SourceTier.ATS), now=NOW)
    assert is_repost(original, fresh, gap_days=21) is False


def test_seeing_a_posting_again_reopens_it() -> None:
    original = normalize_posting(
        raw(adapter="lever", tier=SourceTier.ATS), now=NOW - timedelta(days=5)
    )
    original.closed_at = NOW - timedelta(days=1)
    fresh = normalize_posting(raw(adapter="lever", tier=SourceTier.ATS), now=NOW)
    assert merge_postings(original, fresh).closed_at is None


@pytest.fixture
def agencies() -> AgencyList:
    return AgencyList.from_file(Path("config/agencies.yaml"))


def test_agency_repost_is_flagged_against_the_employer_original(agencies: AgencyList) -> None:
    employer = normalize_posting(raw(adapter="lever", tier=SourceTier.ATS), now=NOW)
    agency = normalize_posting(
        raw(
            adapter="remoteok",
            tier=SourceTier.AGGREGATOR,
            company="Get It Recruit - Information Technology",
            url="https://remoteok.com/l/2210442",
            description="Our client, a leading retail technology company, is seeking. "
            + DESCRIPTION,
        ),
        now=NOW,
    )

    verdict = classify_repost(agency, [employer], agencies)
    assert verdict.is_repost is True
    assert verdict.matched_original_id == str(employer.id)
    assert verdict.similarity > 0.5
    assert description_similarity(agency, employer) > 0.5


def test_a_real_employer_with_a_similar_description_is_not_an_agency_repost(
    agencies: AgencyList,
) -> None:
    """Two employers using the same job family template is normal and not a repost."""
    one = normalize_posting(raw(adapter="lever", tier=SourceTier.ATS, company="Scale AI"), now=NOW)
    two = normalize_posting(
        raw(
            adapter="greenhouse",
            tier=SourceTier.ATS,
            company="Instacart",
            url="https://boards.greenhouse.io/instacart/jobs/1",
        ),
        now=NOW,
    )
    assert classify_repost(two, [one], agencies).is_repost is False


def test_an_agency_with_no_matching_original_is_still_flagged(agencies: AgencyList) -> None:
    """Applying through a staffing firm is a different decision from applying direct."""
    agency = normalize_posting(
        raw(
            adapter="dice",
            tier=SourceTier.AGGREGATOR,
            company="TEKsystems",
            url="https://www.dice.com/job-detail/abc",
        ),
        now=NOW,
    )
    verdict = classify_repost(agency, [], agencies)
    assert verdict.is_repost is True
    assert verdict.matched_original_id is None


def test_agency_patterns_match_firms_not_on_the_name_list(agencies: AgencyList) -> None:
    assert agencies.matches("Bright Path Staffing Solutions")
    assert agencies.matches("Northstar Technical Recruiting")
    assert not agencies.matches("Anthropic")
    assert not agencies.matches("Databricks")


def test_posting_identity_cannot_drift_from_its_key() -> None:
    posting = normalize_posting(raw(adapter="lever", tier=SourceTier.ATS), now=NOW)
    with pytest.raises(ValueError, match="does not derive from dedupe_key"):
        posting.model_copy(update={"dedupe_key": "0" * 64}).model_validate(
            posting.model_copy(update={"dedupe_key": "0" * 64}).model_dump()
        )
