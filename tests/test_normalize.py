"""Normalization, which every source depends on and every bug here is systemic."""

from __future__ import annotations

import pytest

from shortlist.normalize.company import candidate_slugs, normalize_company, normalize_domain
from shortlist.normalize.location import parse_location
from shortlist.normalize.posting import map_employment_type, map_salary
from shortlist.normalize.text import html_to_text, jaccard, word_shingles
from shortlist.normalize.title import canonical_role, clean_title, extract_seniority, title_key
from shortlist.normalize.url import apply_url_rank, canonicalize_url, detect_ats, is_aggregator_url
from shortlist.schema.enums import AtsVendor, EmploymentType, RemoteType, Seniority, SourceTier


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("Stripe, Inc.", "stripe"),
        ("STRIPE INC", "stripe"),
        ("Stripe", "stripe"),
        ("The Home Depot", "home depot"),
        ("Weights & Biases", "weights and biases"),
        ("Acme Holdings LLC", "acme"),
        ("Café Corp", "cafe"),
        ("Co", "co"),
    ],
)
def test_company_normalization(raw: str, expected: str) -> None:
    assert normalize_company(raw) == expected


def test_company_normalization_never_strips_a_name_to_nothing() -> None:
    """"Co" and "Ltd" are legal forms and are also company names."""
    for raw in ("Co", "Ltd", "Inc", "Corp"):
        assert normalize_company(raw) != ""


def test_ats_and_webmail_domains_never_identify_an_employer() -> None:
    """Keying a posting on an ATS domain merges every company on that ATS."""
    for domain in ("boards.greenhouse.io", "jobs.lever.co", "gmail.com", "www.linkedin.com"):
        assert normalize_domain(domain) is None
    assert normalize_domain("https://www.Anthropic.com/careers") == "anthropic.com"


def test_candidate_slugs_are_ordered_and_deduplicated() -> None:
    slugs = candidate_slugs("Scale AI")
    assert slugs[0] == "scaleai"
    assert "scale-ai" in slugs
    assert len(slugs) == len(set(slugs))


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("Senior ML Engineer (Remote)", "senior ml engineer"),
        ("ML Engineer - New York, NY", "ml engineer"),
        ("Machine Learning Engineer [R-12345]", "machine learning engineer"),
        ("Data Engineer, Platform - Remote", "data engineer platform"),
        ("ML Engineer II", "ml engineer 2"),
        ("ML Engineer (Remote) - US", "ml engineer"),
    ],
)
def test_title_key_strips_source_noise(raw: str, expected: str) -> None:
    assert title_key(raw) == expected


def test_title_key_keeps_seniority_because_levels_are_different_requisitions() -> None:
    assert title_key("ML Engineer") != title_key("Senior ML Engineer")


@pytest.mark.parametrize(
    ("title", "role"),
    [
        ("Machine Learning Engineer", "ml_engineer"),
        ("MLOps Engineer", "mlops_engineer"),
        ("ML Platform Engineer", "ml_platform_engineer"),
        ("Applied Machine Learning Engineer", "applied_ml_engineer"),
        ("Applied Scientist", "applied_scientist"),
        ("Senior Data Scientist", "data_scientist"),
        ("Data Analyst", "data_analyst"),
        ("Enterprise Account Executive, AI Platform", "non_target"),
        ("Technical Recruiter, Machine Learning", "non_target"),
        ("Machine Learning Engineer, Marketing Science", "ml_engineer"),
        ("Data Analyst, Marketing", "data_analyst"),
    ],
)
def test_canonical_role(title: str, role: str) -> None:
    assert canonical_role(title) == role


def test_seniority_from_title() -> None:
    assert extract_seniority("Principal ML Engineer") is Seniority.PRINCIPAL
    assert extract_seniority("Staff Machine Learning Engineer") is Seniority.STAFF
    assert extract_seniority("Sr. ML Engineer") is Seniority.SENIOR
    assert extract_seniority("Machine Learning Intern") is Seniority.INTERN
    assert extract_seniority("Machine Learning Engineer") is Seniority.UNSPECIFIED


def test_clean_title_is_idempotent() -> None:
    once = clean_title("Senior ML Engineer (Remote) - US")
    assert clean_title(once) == once


def test_location_parsing() -> None:
    nyc = parse_location("New York, NY")
    assert (nyc.city, nyc.state, nyc.country) == ("New York", "NY", "US")

    remote = parse_location("Remote - United States")
    assert remote.remote_type is RemoteType.REMOTE
    assert remote.key == "remote", "every remote spelling must key the same way"

    hybrid = parse_location("Hybrid, 3 days in our Jersey City office")
    assert hybrid.remote_type is RemoteType.HYBRID

    unparsed = parse_location("Somewhere fun")
    assert unparsed.remote_type is RemoteType.UNSPECIFIED


def test_remote_keys_collapse_across_spellings() -> None:
    keys = {
        parse_location(text).key
        for text in ("Remote", "Remote, US", "Remote - United States", "Anywhere (Remote)")
    }
    assert keys == {"remote"}


def test_canonicalize_url_strips_tracking_and_keeps_identity() -> None:
    url = canonicalize_url(
        "https://boards.greenhouse.io/anthropic/jobs/4512001?gh_jid=4512001&gh_src=x&utm_source=li"
    )
    assert "gh_jid=4512001" in url
    assert "gh_src" not in url and "utm_source" not in url


def test_ats_detection_and_apply_url_ranking() -> None:
    ats = "https://boards.greenhouse.io/anthropic/jobs/4512001"
    aggregator = "https://www.adzuna.com/land/ad/123456"
    assert detect_ats(ats) is AtsVendor.GREENHOUSE
    assert detect_ats(aggregator) is AtsVendor.UNKNOWN
    assert is_aggregator_url(aggregator)
    # A direct ATS URL outranks an aggregator redirect whatever carried it.
    assert apply_url_rank(ats, SourceTier.EMAIL_ALERT) < apply_url_rank(
        aggregator, SourceTier.ATS
    )


def test_html_to_text_handles_double_escaped_markup() -> None:
    """Greenhouse and several aggregators send HTML escaped inside a JSON string."""
    escaped = "&lt;p&gt;We use &lt;strong&gt;PyTorch&lt;/strong&gt;&lt;/p&gt;"
    assert html_to_text(escaped) == "We use PyTorch"


def test_html_to_text_keeps_list_items_readable() -> None:
    text = html_to_text("<ul><li>Python</li><li>SQL</li></ul>")
    assert "- Python" in text
    assert "- SQL" in text


def test_employment_type_mapping() -> None:
    assert map_employment_type("Full-time") is EmploymentType.FULL_TIME
    assert map_employment_type("fulltime") is EmploymentType.FULL_TIME
    assert map_employment_type("Internship") is EmploymentType.INTERN
    assert map_employment_type(None, "Machine Learning Intern") is EmploymentType.INTERN
    assert map_employment_type(None, "ML Engineer") is EmploymentType.UNSPECIFIED


def test_shingle_similarity_is_high_for_a_copied_description() -> None:
    original = "Build demand elasticity models that drive markdown decisions across regions"
    copied = "Our client needs you to build demand elasticity models that drive markdown decisions across regions"
    assert jaccard(word_shingles(original), word_shingles(copied)) > 0.4
    unrelated = "Sell our platform to enterprise data science leaders and carry a quota"
    assert jaccard(word_shingles(original), word_shingles(unrelated)) < 0.05


def test_map_salary_rejects_implausible_figures() -> None:
    from datetime import UTC, datetime

    from shortlist.schema.enums import SourceTier as Tier
    from shortlist.schema.raw import RawPosting

    def build(**kwargs: object) -> RawPosting:
        return RawPosting(
            adapter="test",
            source_tier=Tier.AGGREGATOR,
            fetched_at=datetime.now(UTC),
            company="X",
            title="ML Engineer",
            apply_url="https://example.com/jobs/1",
            **kwargs,  # type: ignore[arg-type]
        )

    assert map_salary(build(salary_min=180000, salary_max=240000)).is_posted
    assert not map_salary(build(salary_min=45, salary_max=75, salary_period_raw="year")).is_posted
    assert not map_salary(build(salary_min=9_000_000)).is_posted
