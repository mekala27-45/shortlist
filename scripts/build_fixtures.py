"""Generate the recorded-shape fixtures the adapter tests and the offline run use.

PROVENANCE, stated plainly because it matters for how much these prove:

These payloads are synthesized to the published schema of each API, not captured
from a live call. The environment this repository was first built in denies
outbound access to every job API host at the egress proxy, so recording real
responses was not possible there. What the fixtures do prove is that each
adapter parses its documented contract, handles the absent and malformed cases,
and produces the canonical shape. What they cannot prove is that a vendor's live
response still matches its documentation.

Re-record them for real the first time the system runs with network access:

    shortlist record-fixtures --adapter greenhouse --target anthropic

That command writes the live body to the same paths, at which point these files
become recorded responses and the tests become a real shape check.

The content is deliberately arranged to exercise the hard cases:

  the same requisition on Greenhouse, Remotive and a LinkedIn alert email
  a staffing agency reposting another employer's description
  a company that renamed itself between sources
  a posting past the age cutoff
  a clearance role, a citizenship role, a principal role, an internship
  an onsite role outside the commute set
  an ATS board that 404s
  a source that answers 200 with an HTML sign-in page
  a career page whose robots.txt disallows the path
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1] / "tests" / "fixtures"
NOW = datetime(2026, 9, 14, 12, 0, tzinfo=UTC)


def iso(days_ago: float) -> str:
    return (NOW - timedelta(days=days_ago)).isoformat().replace("+00:00", "Z")


def epoch(days_ago: float) -> int:
    return int((NOW - timedelta(days=days_ago)).timestamp())


def write(path: str, payload: Any) -> None:
    target = ROOT / path
    target.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(payload, str):
        target.write_text(payload, encoding="utf-8")
    else:
        target.write_text(
            json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )
    print(f"wrote {path}")


# --------------------------------------------------------------------------
# Shared description bodies. Long enough to clear the extraction threshold and
# to make the skill vocabulary do real work.
# --------------------------------------------------------------------------

ML_PLATFORM_DESC = """<p>We are looking for a Machine Learning Platform Engineer to build the
systems our research and production teams run models on.</p>
<h3>What you will do</h3>
<ul>
<li>Own the model training and serving platform end to end, from feature pipelines through the
model registry to production inference.</li>
<li>Build and operate data pipelines in Python and PySpark over Delta Lake, orchestrated with
Airflow.</li>
<li>Run the deployment path: Docker images, Kubernetes, Terraform, CI through GitHub Actions,
blue-green releases and rollback.</li>
<li>Instrument model monitoring and drift detection, and carry the on call pager for the
platform.</li>
<li>Write the design docs and postmortems that keep the team honest about latency, throughput
and p99 on production traffic.</li>
</ul>
<h3>What we are looking for</h3>
<ul>
<li>4+ years building production machine learning or data platform systems.</li>
<li>Strong Python and SQL. Experience with PyTorch or TensorFlow.</li>
<li>MLflow or an equivalent model registry, and real experience with MLOps practice.</li>
<li>Comfort with AWS or Azure, Kubernetes and Terraform.</li>
</ul>
<h3>Nice to have</h3>
<ul><li>Ray, Kafka, or experience with a feature store.</li>
<li>Experience with large language model evaluation.</li></ul>
<p>The base salary range for this role is $180,000 to $240,000.</p>"""

PRICING_DESC = """<p>Our Pricing Science team builds the models that set promotional and clearance
prices across the catalog. We are hiring a Machine Learning Engineer to own models in production.</p>
<h3>Responsibilities</h3>
<ul>
<li>Build demand elasticity and forecasting models that drive markdown decisions across
regions.</li>
<li>Ship models into the merchandising API and measure their revenue impact with an A/B testing
harness.</li>
<li>Work in Python, SQL and PySpark on Databricks, with MLflow for tracking and the model
registry.</li>
<li>Partner with merchandising and finance on what the model should optimize for.</li>
</ul>
<h3>Requirements</h3>
<ul>
<li>3 to 6 years of applied machine learning experience in retail, e-commerce or marketplace
pricing.</li>
<li>Python, SQL, scikit-learn, XGBoost. Time series forecasting experience.</li>
<li>Experience deploying models to production and monitoring them afterwards.</li>
</ul>
<p>We use Databricks, Delta Lake, Airflow and dbt. You will work on our pricing codebase from
week one.</p>"""

LLM_EVAL_DESC = """<p>We are building the evaluation infrastructure for our frontier models. This
role sits between research and engineering.</p>
<ul>
<li>Design and run evaluations for large language models and agentic systems, including
trajectory evaluation and tool use grading.</li>
<li>Build the harness: Python, async services, FastAPI, containerized environments with
automated verification.</li>
<li>Analyze RLHF and preference data, and build the dashboards the research team reads.</li>
<li>Red team models for jailbreaks and policy violations, and turn findings into benchmarks.</li>
</ul>
<h3>You might be a fit if</h3>
<ul>
<li>You have 3+ years in machine learning engineering, model evaluation or a closely related
area.</li>
<li>You are strong in Python and comfortable with PyTorch and Hugging Face Transformers.</li>
<li>You have built or maintained an eval harness, or worked on benchmarking at scale.</li>
</ul>
<p>Compensation for this role is $190,000 to $260,000 plus equity.</p>"""

MLOPS_DESC = """<p>MLOps Engineer, Platform. You will own the infrastructure that machine learning
runs on at our company.</p>
<ul>
<li>Terraform everything. Our stack is AWS, Kubernetes, Docker, Airflow and MLflow.</li>
<li>Build CI/CD for models: automated testing with pytest, staged rollout, model monitoring,
drift detection and rollback.</li>
<li>Own the feature store and the data quality checks that guard it.</li>
<li>Reduce the time from a data scientist having an idea to that idea running on production
traffic.</li>
</ul>
<h3>Required</h3>
<ul><li>4+ years in MLOps, platform engineering or data engineering.</li>
<li>Python, SQL, Bash, Docker, Kubernetes, Terraform.</li>
<li>Experience with Databricks or an equivalent lakehouse.</li></ul>
<h3>Preferred</h3>
<ul><li>Go, Kafka, dbt, Snowflake.</li></ul>"""

CLEARANCE_DESC = """<p>Machine Learning Engineer supporting a federal customer.</p>
<p>This position requires an active TS/SCI security clearance with polygraph. US citizenship is
required. Applicants must be able to obtain and maintain the clearance for the duration of the
engagement.</p>
<ul><li>Build machine learning models in Python and PyTorch on classified data.</li>
<li>Work with Kubernetes and Docker in an air gapped environment.</li>
<li>5+ years of experience required.</li></ul>"""

PRINCIPAL_DESC = """<p>Principal Machine Learning Engineer. You will set technical direction for
the machine learning organization and mentor staff engineers.</p>
<ul><li>10+ years of experience building production machine learning systems.</li>
<li>Deep expertise in Python, PyTorch, distributed systems and system design.</li>
<li>Track record of leading multi team technical initiatives.</li></ul>
<p>This role reports to the VP of Engineering.</p>"""

INTERN_DESC = """<p>Summer 2027 Machine Learning Intern.</p>
<p>You will spend twelve weeks working with our ML team on a scoped project. Open to students
currently enrolled in a Bachelor's or Master's program graduating in 2028.</p>
<ul><li>Coursework in machine learning, Python, and statistics.</li>
<li>Experience with scikit-learn or PyTorch from coursework or personal projects.</li></ul>"""

ONSITE_AUSTIN_DESC = """<p>Machine Learning Engineer, onsite in our Austin office five days a
week. This is not a remote role and we are not able to consider remote candidates.</p>
<ul><li>Build recommendation and ranking models in Python and PyTorch.</li>
<li>3+ years of experience with production machine learning.</li>
<li>Experience with Spark, Airflow and AWS.</li></ul>
<p>We are unable to provide visa sponsorship for this position.</p>"""

AGENCY_DESC = """<p>Our client, a leading retail technology company, is seeking a Machine Learning
Engineer for a full time direct hire opportunity.</p>
<h3>Responsibilities</h3>
<ul>
<li>Build demand elasticity and forecasting models that drive markdown decisions across
regions.</li>
<li>Ship models into the merchandising API and measure their revenue impact with an A/B testing
harness.</li>
<li>Work in Python, SQL and PySpark on Databricks, with MLflow for tracking and the model
registry.</li>
<li>Partner with merchandising and finance on what the model should optimize for.</li>
</ul>
<h3>Requirements</h3>
<ul>
<li>3 to 6 years of applied machine learning experience in retail, e-commerce or marketplace
pricing.</li>
<li>Python, SQL, scikit-learn, XGBoost. Time series forecasting experience.</li>
<li>Experience deploying models to production and monitoring them afterwards.</li>
</ul>
<p>Please submit your resume for immediate consideration.</p>"""

DATA_ENG_DESC = """<p>Senior Data Engineer. Build and own the pipelines that move every event we
generate into the warehouse.</p>
<ul><li>Python, SQL, Spark, Airflow, dbt, Kafka.</li>
<li>Snowflake and Delta Lake. Data modeling and data quality testing.</li>
<li>5+ years of data engineering experience.</li></ul>
<p>We use Terraform and Docker. You will be on call for the pipelines you own.</p>"""

ANALYST_DESC = """<p>Data Analyst supporting the marketing organization.</p>
<ul><li>Build dashboards in Power BI and Tableau.</li>
<li>Write SQL against our warehouse and answer questions from stakeholders.</li>
<li>2+ years of analytics experience.</li></ul>"""

SALES_DESC = """<p>Enterprise Account Executive, AI Platform. Own a territory and close six figure
deals with data science leaders. 5+ years of quota carrying SaaS sales experience required.</p>"""

STALE_DESC = """<p>Applied Machine Learning Engineer, Search Relevance.</p>
<ul><li>Improve ranking and query understanding with Python, PyTorch and embeddings.</li>
<li>4+ years of experience with information retrieval or search relevance.</li>
<li>Experience with vector search and semantic search.</li></ul>
<p>We use Kubernetes, Airflow and Snowflake.</p>"""


# --------------------------------------------------------------------------
# Tier 1: direct ATS boards
# --------------------------------------------------------------------------


def greenhouse() -> None:
    write(
        "greenhouse/anthropic.json",
        {
            "jobs": [
                {
                    "id": 4512001,
                    "internal_job_id": 3011,
                    "title": "Machine Learning Platform Engineer",
                    "updated_at": iso(2),
                    "first_published": iso(3),
                    "requisition_id": "R-3011",
                    "absolute_url": "https://boards.greenhouse.io/anthropic/jobs/4512001?gh_src=newsletter",
                    "location": {"name": "San Francisco, CA or Remote (US)"},
                    "metadata": [
                        {
                            "id": 1,
                            "name": "Employment Type",
                            "type": "single_select",
                            "value": "Full-time",
                        },
                        {"id": 2, "name": "Remote", "type": "single_select", "value": "Yes"},
                    ],
                    "offices": [{"id": 1, "name": "San Francisco"}, {"id": 2, "name": "Remote"}],
                    "departments": [{"id": 11, "name": "Infrastructure"}],
                    "content": ML_PLATFORM_DESC,
                },
                {
                    "id": 4512002,
                    "internal_job_id": 3012,
                    "title": "Research Engineer, Model Evaluation",
                    "updated_at": iso(1),
                    "first_published": iso(1),
                    "requisition_id": "R-3012",
                    "absolute_url": "https://boards.greenhouse.io/anthropic/jobs/4512002",
                    "location": {"name": "Remote - United States"},
                    "metadata": [{"id": 2, "name": "Remote", "type": "boolean", "value": True}],
                    "offices": [{"id": 2, "name": "Remote"}],
                    "departments": [{"id": 12, "name": "Alignment"}],
                    "content": LLM_EVAL_DESC,
                },
                {
                    "id": 4512003,
                    "internal_job_id": 3013,
                    "title": "Principal Machine Learning Engineer",
                    "updated_at": iso(5),
                    "first_published": iso(6),
                    "requisition_id": "R-3013",
                    "absolute_url": "https://boards.greenhouse.io/anthropic/jobs/4512003",
                    "location": {"name": "San Francisco, CA"},
                    "metadata": [],
                    "offices": [{"id": 1, "name": "San Francisco"}],
                    "departments": [{"id": 11, "name": "Infrastructure"}],
                    "content": PRINCIPAL_DESC,
                },
                {
                    "id": 4512004,
                    "internal_job_id": 3014,
                    "title": "Machine Learning Intern, Summer 2027",
                    "updated_at": iso(4),
                    "first_published": iso(4),
                    "requisition_id": "R-3014",
                    "absolute_url": "https://boards.greenhouse.io/anthropic/jobs/4512004",
                    "location": {"name": "New York, NY"},
                    "metadata": [
                        {
                            "id": 1,
                            "name": "Employment Type",
                            "type": "single_select",
                            "value": "Internship",
                        }
                    ],
                    "offices": [{"id": 3, "name": "New York"}],
                    "departments": [{"id": 12, "name": "Alignment"}],
                    "content": INTERN_DESC,
                },
                {
                    # No absolute_url. The adapter records this and keeps going.
                    "id": 4512005,
                    "title": "Broken Record With No URL",
                    "updated_at": iso(1),
                    "location": {"name": "Remote"},
                    "metadata": [],
                    "offices": [],
                    "departments": [],
                    "content": "<p>Short.</p>",
                },
            ],
            "meta": {"total": 5},
        },
    )
    write(
        "greenhouse/databricks.json",
        {
            "jobs": [
                {
                    "id": 6120441,
                    "internal_job_id": 8801,
                    "title": "Senior MLOps Engineer",
                    "updated_at": iso(6),
                    "first_published": iso(8),
                    "requisition_id": "JR-8801",
                    "absolute_url": "https://boards.greenhouse.io/databricks/jobs/6120441?utm_source=linkedin&gh_jid=6120441",
                    "location": {"name": "Jersey City, NJ"},
                    "metadata": [
                        {
                            "id": 5,
                            "name": "Workplace Type",
                            "type": "single_select",
                            "value": "Hybrid",
                        },
                        {
                            "id": 6,
                            "name": "Pay Range",
                            "type": "short_text",
                            "value": "$175,000 - $215,000",
                        },
                    ],
                    "offices": [{"id": 9, "name": "Jersey City"}],
                    "departments": [{"id": 3, "name": "Platform"}],
                    "content": MLOPS_DESC,
                },
                {
                    "id": 6120442,
                    "internal_job_id": 8802,
                    "title": "Senior Data Engineer",
                    "updated_at": iso(9),
                    "first_published": iso(12),
                    "requisition_id": "JR-8802",
                    "absolute_url": "https://boards.greenhouse.io/databricks/jobs/6120442",
                    "location": {"name": "Remote, US"},
                    "metadata": [],
                    "offices": [{"id": 2, "name": "Remote"}],
                    "departments": [{"id": 4, "name": "Data"}],
                    "content": DATA_ENG_DESC,
                },
                {
                    "id": 6120443,
                    "internal_job_id": 8803,
                    "title": "Enterprise Account Executive, AI Platform",
                    "updated_at": iso(3),
                    "first_published": iso(3),
                    "absolute_url": "https://boards.greenhouse.io/databricks/jobs/6120443",
                    "location": {"name": "New York, NY"},
                    "metadata": [],
                    "offices": [{"id": 3, "name": "New York"}],
                    "departments": [{"id": 20, "name": "Sales"}],
                    "content": SALES_DESC,
                },
            ],
            "meta": {"total": 3},
        },
    )


def lever() -> None:
    write(
        "lever/scale.json",
        [
            {
                "id": "b6a1f0c2-3d4e-4f10-9a7b-22c1d0e5f900",
                "text": "Machine Learning Engineer, Pricing (Remote)",
                "hostedUrl": "https://jobs.lever.co/scale/b6a1f0c2-3d4e-4f10-9a7b-22c1d0e5f900",
                "applyUrl": "https://jobs.lever.co/scale/b6a1f0c2-3d4e-4f10-9a7b-22c1d0e5f900/apply?lever-source=Twitter",
                "createdAt": epoch(4) * 1000,
                "workplaceType": "remote",
                "country": "US",
                "categories": {
                    "commitment": "Full-time",
                    "department": "Machine Learning",
                    "location": "Remote - US",
                    "team": "Pricing Science",
                    "allLocations": ["Remote - US", "San Francisco"],
                },
                "descriptionBody": PRICING_DESC,
                "description": PRICING_DESC,
                "lists": [
                    {
                        "text": "What you will need",
                        "content": "<ul><li>Python, SQL, PySpark</li><li>MLflow and Databricks</li><li>Airflow</li></ul>",
                    }
                ],
                "additional": "<p>Scale AI is an equal opportunity employer.</p>",
                "openingPlain": "Pricing Science",
            },
            {
                "id": "c7b2e1d3-4e5f-4021-8b6c-33d2e1f6a011",
                "text": "Applied Scientist, Forecasting - New York, NY",
                "hostedUrl": "https://jobs.lever.co/scale/c7b2e1d3-4e5f-4021-8b6c-33d2e1f6a011",
                "applyUrl": "https://jobs.lever.co/scale/c7b2e1d3-4e5f-4021-8b6c-33d2e1f6a011/apply",
                "createdAt": epoch(11) * 1000,
                "workplaceType": "hybrid",
                "country": "US",
                "categories": {
                    "commitment": "Full-time",
                    "department": "Research",
                    "location": "New York, NY",
                    "team": "Forecasting",
                    "allLocations": ["New York, NY"],
                },
                "descriptionBody": (
                    "<p>We are hiring an Applied Scientist to work on demand forecasting.</p>"
                    "<ul><li>Build time series forecasting models with Prophet, ARIMA and gradient "
                    "boosting.</li><li>Python, SQL, Pandas, NumPy, scikit-learn.</li>"
                    "<li>3+ years of experience.</li><li>Hybrid, 3 days per week in our New York "
                    "office.</li></ul>"
                    "<p>We use Airflow, Snowflake and dbt. You will work on our forecasting "
                    "codebase and own models on production traffic.</p>"
                ),
                "lists": [],
                "additional": "",
            },
            {
                "id": "d8c3f2e4-5f60-4132-9c7d-44e3f2a7b122",
                "text": "Machine Learning Engineer, Search Relevance",
                "hostedUrl": "https://jobs.lever.co/scale/d8c3f2e4-5f60-4132-9c7d-44e3f2a7b122",
                "applyUrl": "https://jobs.lever.co/scale/d8c3f2e4-5f60-4132-9c7d-44e3f2a7b122/apply",
                "createdAt": epoch(62) * 1000,
                "workplaceType": "remote",
                "country": "US",
                "categories": {
                    "commitment": "Full-time",
                    "department": "Search",
                    "location": "Remote - US",
                    "allLocations": ["Remote - US"],
                },
                "descriptionBody": STALE_DESC,
                "lists": [],
                "additional": "",
            },
        ],
    )


def ashby() -> None:
    write(
        "ashby/ramp.json",
        {
            "apiVersion": "1",
            "jobs": [
                {
                    "id": "9f3c1a20-77b1-4c2e-9f18-5ad0c3e71b44",
                    "title": "Senior Machine Learning Engineer, Fraud",
                    "department": "Engineering",
                    "team": "Risk",
                    "employmentType": "FullTime",
                    "location": "New York, NY",
                    "secondaryLocations": [{"location": "Remote - US"}],
                    "publishedAt": iso(7),
                    "isListed": True,
                    "isRemote": False,
                    "descriptionHtml": (
                        "<p>Build the models that catch fraud and abuse on our card platform.</p>"
                        "<ul><li>Python, SQL, XGBoost, LightGBM and scikit-learn in production.</li>"
                        "<li>Feature engineering against streaming data with Kafka.</li>"
                        "<li>Deploy with Docker and Kubernetes, monitor for drift.</li>"
                        "<li>4+ years of applied machine learning experience.</li></ul>"
                        "<p>Preferred: experience with a feature store, Go, or real time inference "
                        "at low latency. We care about p99 and we run postmortems.</p>"
                        "<p>Hybrid, 3 days per week in our New York office.</p>"
                    ),
                    "jobUrl": "https://jobs.ashbyhq.com/ramp/9f3c1a20-77b1-4c2e-9f18-5ad0c3e71b44",
                    "applyUrl": "https://jobs.ashbyhq.com/ramp/9f3c1a20-77b1-4c2e-9f18-5ad0c3e71b44/application",
                    "compensation": {
                        "compensationTiers": [
                            {
                                "id": "tier-1",
                                "title": "New York",
                                "components": [
                                    {
                                        "summary": "$200K - $250K",
                                        "componentType": "Salary",
                                        "compensationType": "Salary",
                                        "interval": "1 YEAR",
                                        "currencyCode": "USD",
                                        "minValue": 200000,
                                        "maxValue": 250000,
                                    },
                                    {
                                        "summary": "0.05% - 0.12%",
                                        "compensationType": "EquityPercentage",
                                        "interval": "NONE",
                                        "minValue": 0.05,
                                        "maxValue": 0.12,
                                    },
                                ],
                            }
                        ]
                    },
                },
                {
                    "id": "a0d4b2e1-88c2-4d3f-a029-6be1d4f82c55",
                    "title": "Machine Learning Engineer (Unlisted Draft)",
                    "department": "Engineering",
                    "employmentType": "FullTime",
                    "location": "Remote",
                    "publishedAt": iso(1),
                    "isListed": False,
                    "isRemote": True,
                    "descriptionHtml": "<p>Draft that should never be ingested.</p>",
                    "jobUrl": "https://jobs.ashbyhq.com/ramp/a0d4b2e1-88c2-4d3f-a029-6be1d4f82c55",
                    "applyUrl": "https://jobs.ashbyhq.com/ramp/a0d4b2e1-88c2-4d3f-a029-6be1d4f82c55/application",
                },
            ],
        },
    )


def workable() -> None:
    write(
        "workable/tecton.json",
        {
            "name": "Tecton",
            "description": "The feature platform for machine learning.",
            "socials": [],
            "jobs": [
                {
                    "id": 771201,
                    "title": "MLOps Engineer, Feature Platform",
                    "shortcode": "A1B2C3D4E5",
                    "code": "",
                    "employment_type": "Full-time",
                    "telecommuting": True,
                    "department": ["Engineering"],
                    "url": "https://apply.workable.com/tecton/j/A1B2C3D4E5/",
                    "shortlink": "https://apply.workable.com/j/A1B2C3D4E5",
                    "application_url": "https://apply.workable.com/tecton/j/A1B2C3D4E5/apply/",
                    "published_on": iso(5)[:10],
                    "created_at": iso(6)[:10],
                    "country": "United States",
                    "city": "Remote",
                    "state": "",
                    "education": "",
                    "experience": "Mid-Senior level",
                    "function": "Engineering",
                    "industry": "Computer Software",
                    "description": (
                        "<p>Own the platform that serves features to models in production.</p>"
                        "<ul><li>Python, Go, Kubernetes, Terraform, AWS.</li>"
                        "<li>Build and operate low latency feature serving.</li></ul>"
                    ),
                    "requirements": (
                        "<ul><li>4+ years of platform, MLOps or backend engineering.</li>"
                        "<li>Strong Python. Experience with Spark and Airflow.</li>"
                        "<li>Docker, Kubernetes, Terraform and CI/CD.</li>"
                        "<li>Experience with a lakehouse such as Delta Lake or Iceberg.</li></ul>"
                    ),
                    "benefits": "<p>Health, dental, 401k. Fully remote within the US.</p>",
                }
            ],
        },
    )


def smartrecruiters() -> None:
    write(
        "smartrecruiters/verizon_list.json",
        {
            "offset": 0,
            "limit": 100,
            "totalFound": 2,
            "content": [
                {
                    "id": "744000012345678",
                    "uuid": "aaa11111-2222-3333-4444-555566667777",
                    "name": "AI/ML Engineer, Network Intelligence",
                    "refNumber": "REF12345M",
                    "company": {"identifier": "Verizon", "name": "Verizon"},
                    "releasedDate": iso(10),
                    "location": {
                        "city": "Basking Ridge",
                        "region": "NJ",
                        "country": "us",
                        "remote": False,
                    },
                    "typeOfEmployment": {"label": "Full-time"},
                    "experienceLevel": {"id": "mid_senior_level", "label": "Mid-Senior Level"},
                    "department": {"label": "Technology"},
                    "function": {"label": "Engineering"},
                    "industry": {"label": "Telecommunications"},
                },
                {
                    "id": "744000012345679",
                    "uuid": "bbb11111-2222-3333-4444-555566667778",
                    "name": "Machine Learning Engineer, Federal Programs",
                    "refNumber": "REF12346M",
                    "company": {"identifier": "Verizon", "name": "Verizon"},
                    "releasedDate": iso(14),
                    "location": {
                        "city": "Ashburn",
                        "region": "VA",
                        "country": "us",
                        "remote": False,
                    },
                    "typeOfEmployment": {"label": "Full-time"},
                    "department": {"label": "Public Sector"},
                },
            ],
        },
    )
    write(
        "smartrecruiters/verizon_detail_1.json",
        {
            "id": "744000012345678",
            "uuid": "aaa11111-2222-3333-4444-555566667777",
            "name": "AI/ML Engineer, Network Intelligence",
            "company": {"identifier": "Verizon", "name": "Verizon"},
            "releasedDate": iso(10),
            "location": {"city": "Basking Ridge", "region": "NJ", "country": "us", "remote": False},
            "typeOfEmployment": {"label": "Full-time"},
            "experienceLevel": {"label": "Mid-Senior Level"},
            "department": {"label": "Technology"},
            "jobAd": {
                "sections": {
                    "companyDescription": {
                        "title": "When you join Verizon",
                        "text": "<p>We are building the networks that move the world forward.</p>",
                    },
                    "jobDescription": {
                        "title": "What you will be doing",
                        "text": (
                            "<p>Build machine learning models that predict network faults before "
                            "customers notice them.</p><ul>"
                            "<li>Python, SQL, PySpark and Airflow over a large telemetry lake.</li>"
                            "<li>Deploy models with Docker and monitor them in production.</li>"
                            "<li>Work with Azure and Databricks.</li></ul>"
                        ),
                    },
                    "qualifications": {
                        "title": "What we are looking for",
                        "text": (
                            "<ul><li>Bachelor's degree and 4+ years of relevant experience.</li>"
                            "<li>Experience with PyTorch or TensorFlow.</li>"
                            "<li>Strong SQL and data modeling.</li>"
                            "<li>Hybrid schedule, 3 days per week in the office.</li></ul>"
                        ),
                    },
                    "additionalInformation": {
                        "title": "Where you will be working",
                        "text": "<p>Hybrid in Basking Ridge, NJ.</p>",
                    },
                }
            },
        },
    )
    write(
        "smartrecruiters/verizon_detail_2.json",
        {
            "id": "744000012345679",
            "uuid": "bbb11111-2222-3333-4444-555566667778",
            "name": "Machine Learning Engineer, Federal Programs",
            "company": {"identifier": "Verizon", "name": "Verizon"},
            "releasedDate": iso(14),
            "location": {"city": "Ashburn", "region": "VA", "country": "us", "remote": False},
            "typeOfEmployment": {"label": "Full-time"},
            "jobAd": {
                "sections": {
                    "jobDescription": {"title": "The role", "text": CLEARANCE_DESC},
                    "qualifications": {
                        "title": "Qualifications",
                        "text": "<ul><li>Active TS/SCI clearance required.</li></ul>",
                    },
                }
            },
        },
    )


def recruitee() -> None:
    write(
        "recruitee/chalk.json",
        {
            "offers": [
                {
                    "id": 918273,
                    "slug": "machine-learning-engineer-platform",
                    "title": "Machine Learning Engineer, Platform",
                    "status": "published",
                    "description": (
                        "<p>Chalk builds the data platform for machine learning teams.</p>"
                        "<ul><li>Python and Go. We run on Kubernetes with Terraform.</li>"
                        "<li>Build feature pipelines and the serving path behind them.</li></ul>"
                    ),
                    "requirements": (
                        "<ul><li>3+ years building production systems.</li>"
                        "<li>Strong Python, SQL, Docker and Kubernetes.</li>"
                        "<li>Experience with Spark, Airflow or dbt is a plus.</li></ul>"
                    ),
                    "location": "Remote",
                    "city": "",
                    "country_code": "US",
                    "department": "Engineering",
                    "careers_url": "https://chalk.recruitee.com/o/machine-learning-engineer-platform",
                    "careers_apply_url": "https://chalk.recruitee.com/o/machine-learning-engineer-platform/c/new",
                    "created_at": iso(15)[:19],
                    "published_at": iso(13)[:19],
                    "employment_type_code": "fulltime",
                    "remote": True,
                    "company_name": "Chalk",
                }
            ]
        },
    )


# --------------------------------------------------------------------------
# Tier 2: aggregators
# --------------------------------------------------------------------------


def remotive() -> None:
    write(
        "remotive/software-dev.json",
        {
            "0-legal-notice": "Remotive API. Attribution required.",
            "job-count": 4,
            "jobs": [
                {
                    # The same requisition as greenhouse/anthropic 4512001.
                    "id": 1900001,
                    "url": "https://remotive.com/remote-jobs/software-dev/machine-learning-platform-engineer-1900001",
                    "title": "Machine Learning Platform Engineer",
                    "company_name": "Anthropic",
                    "category": "Software Development",
                    "tags": ["python", "kubernetes", "mlops"],
                    "job_type": "full_time",
                    "publication_date": iso(3)[:19],
                    "candidate_required_location": "USA",
                    "salary": "$180,000 - $240,000",
                    "description": ML_PLATFORM_DESC,
                },
                {
                    "id": 1900002,
                    "url": "https://remotive.com/remote-jobs/software-dev/senior-mlops-engineer-1900002",
                    "title": "Senior MLOps Engineer",
                    "company_name": "Weights & Biases",
                    "category": "Software Development",
                    "tags": ["mlops", "python", "terraform"],
                    "job_type": "full_time",
                    "publication_date": iso(8)[:19],
                    "candidate_required_location": "USA",
                    "salary": "",
                    "description": MLOPS_DESC,
                },
                {
                    "id": 1900003,
                    "url": "https://remotive.com/remote-jobs/software-dev/machine-learning-engineer-1900003",
                    "title": "Machine Learning Engineer",
                    "company_name": "Cribl",
                    "category": "Software Development",
                    "tags": ["python", "ml"],
                    "job_type": "full_time",
                    "publication_date": iso(6)[:19],
                    "candidate_required_location": "USA",
                    "salary": "$165,000 - $205,000",
                    "description": (
                        "<p>Build the models behind our observability pipeline product.</p>"
                        "<ul><li>Python, Go, Kubernetes and AWS.</li>"
                        "<li>Anomaly detection on telemetry at scale.</li>"
                        "<li>4+ years of machine learning engineering.</li>"
                        "<li>Experience with Kafka and streaming data.</li></ul>"
                        "<p>Our stack is Go and Python. We use Terraform and we run postmortems "
                        "on every incident. You will care about throughput and p99 latency.</p>"
                    ),
                },
                {
                    "id": 1900004,
                    "url": "https://remotive.com/remote-jobs/software-dev/data-analyst-1900004",
                    "title": "Data Analyst, Marketing",
                    "company_name": "Notion",
                    "category": "Software Development",
                    "tags": ["sql", "analytics"],
                    "job_type": "full_time",
                    "publication_date": iso(9)[:19],
                    "candidate_required_location": "USA",
                    "salary": "",
                    "description": ANALYST_DESC,
                },
            ],
        },
    )
    write("remotive/data.json", {"0-legal-notice": "Remotive API.", "job-count": 0, "jobs": []})


def remoteok() -> None:
    write(
        "remoteok/index.json",
        [
            {"legal": "Remote OK API. See remoteok.com/api for terms."},
            {
                "slug": "sierra-machine-learning-engineer-agents",
                "id": "2210441",
                "epoch": epoch(2),
                "date": iso(2),
                "company": "Sierra",
                "company_logo": "https://remoteok.com/assets/sierra.png",
                "position": "Machine Learning Engineer, Agents",
                "tags": ["python", "llm", "agents"],
                "description": (
                    "<p>We build customer facing AI agents.</p><ul>"
                    "<li>Design and run agent evaluations, including trajectory evaluation and "
                    "tool use grading.</li>"
                    "<li>Python, PyTorch, Hugging Face Transformers, FastAPI.</li>"
                    "<li>Build eval harnesses and benchmarks for large language models.</li>"
                    "<li>3+ years of machine learning engineering experience.</li></ul>"
                    "<p>Our stack is Python and TypeScript. We use Kubernetes and we care about "
                    "latency on production traffic.</p>"
                ),
                "location": "Remote, US",
                "salary_min": 185000,
                "salary_max": 245000,
                "url": "https://remoteok.com/remote-jobs/2210441",
                "apply_url": "https://jobs.ashbyhq.com/sierra/2210441/application",
            },
            {
                "slug": "getitrecruit-machine-learning-engineer-pricing",
                "id": "2210442",
                "epoch": epoch(5),
                "date": iso(5),
                "company": "Get It Recruit - Information Technology",
                "position": "Machine Learning Engineer, Pricing",
                "tags": ["python", "ml"],
                "description": AGENCY_DESC,
                "location": "Remote",
                "url": "https://remoteok.com/remote-jobs/2210442",
                "apply_url": "https://remoteok.com/l/2210442",
            },
            {
                "slug": "arcturus-labs-ml-engineer",
                "id": "2210443",
                "epoch": epoch(1),
                "date": iso(1),
                "company": "Arcturus Labs",
                "position": "ML Engineer (Remote)",
                "tags": ["python", "pytorch"],
                "description": (
                    "<p>Small team, big models. You will own training and inference.</p><ul>"
                    "<li>Python, PyTorch, CUDA. Distributed training.</li>"
                    "<li>2+ years of experience.</li>"
                    "<li>We use Docker, Kubernetes and Terraform.</li></ul>"
                    "<p>We cannot provide visa sponsorship at this time.</p>"
                ),
                "location": "Remote, US",
                "salary_min": 45,
                "salary_max": 75,
                "url": "https://remoteok.com/remote-jobs/2210443",
                "apply_url": "https://arcturuslabs.com/careers/ml-engineer",
            },
        ],
    )


def arbeitnow() -> None:
    write(
        "arbeitnow/page1.json",
        {
            "data": [
                {
                    "slug": "machine-learning-engineer-berlin-113344",
                    "company_name": "Zalando",
                    "title": "Machine Learning Engineer, Recommendations",
                    "description": (
                        "<p>Build the recommendation models behind our fashion catalog.</p>"
                        "<ul><li>Python, PyTorch, Spark.</li><li>4+ years of experience.</li></ul>"
                    ),
                    "remote": False,
                    "url": "https://arbeitnow.com/view/machine-learning-engineer-berlin-113344",
                    "tags": ["machine-learning"],
                    "job_types": ["full_time"],
                    "location": "Berlin, Germany",
                    "created_at": epoch(4),
                },
                {
                    "slug": "ml-platform-engineer-remote-us-113345",
                    "company_name": "Astronomer",
                    "title": "ML Platform Engineer",
                    "description": (
                        "<p>Own the platform Airflow users run machine learning on.</p>"
                        "<ul><li>Python, Kubernetes, Terraform, Airflow.</li>"
                        "<li>Docker and CI/CD. 4+ years of platform experience.</li>"
                        "<li>Experience with MLflow or a model registry.</li></ul>"
                        "<p>We are remote first in the US. Our stack is Python and Go, we run "
                        "postmortems and we watch p99 latency on production traffic.</p>"
                    ),
                    "remote": True,
                    "url": "https://arbeitnow.com/view/ml-platform-engineer-remote-us-113345",
                    "tags": ["mlops", "platform"],
                    "job_types": ["full_time"],
                    "location": "Remote, United States",
                    "created_at": epoch(7),
                },
            ],
            "links": {"first": "https://arbeitnow.com/api/job-board-api?page=1", "next": None},
            "meta": {"current_page": 1, "last_page": 1, "total": 2},
        },
    )


def himalayas() -> None:
    write(
        "himalayas/page1.json",
        {
            "jobs": [
                {
                    "guid": "https://himalayas.app/jobs/monte-carlo-machine-learning-engineer",
                    "title": "Machine Learning Engineer, Data Quality",
                    "companyName": "Monte Carlo",
                    "excerpt": "Build anomaly detection for data observability.",
                    "description": (
                        "<p>Build the anomaly detection models behind our data observability "
                        "platform.</p><ul>"
                        "<li>Python, SQL, Snowflake, dbt.</li>"
                        "<li>Time series anomaly detection and forecasting.</li>"
                        "<li>3+ years of machine learning engineering experience.</li>"
                        "<li>Experience with Airflow and data quality testing.</li></ul>"
                        "<p>We use Docker, Kubernetes and Terraform. You will own models on "
                        "production traffic and write the design docs for them.</p>"
                    ),
                    "pubDate": epoch(9),
                    "applicationLink": "https://boards.greenhouse.io/montecarlodata/jobs/4998812",
                    "locationRestrictions": ["United States"],
                    "seniority": ["Mid-level", "Senior"],
                    "categories": ["Machine Learning"],
                    "minSalary": 170000,
                    "maxSalary": 210000,
                },
                {
                    "guid": "https://himalayas.app/jobs/fivetran-senior-ml-engineer",
                    "title": "Senior Machine Learning Engineer",
                    "companyName": "Fivetran",
                    "excerpt": "Own models in the connector platform.",
                    "description": (
                        "<p>Own machine learning in our connector platform.</p><ul>"
                        "<li>Python, Java, SQL.</li><li>5+ years of experience.</li>"
                        "<li>Experience with Kafka, Spark and Snowflake.</li></ul>"
                    ),
                    "pubDate": epoch(20),
                    "applicationLink": "https://www.fivetran.com/careers/job/senior-ml-engineer",
                    "locationRestrictions": ["United States", "Canada"],
                    "seniority": ["Senior"],
                    "categories": ["Machine Learning"],
                    "minSalary": 180000,
                    "maxSalary": 230000,
                },
            ]
        },
    )


def hn_hiring() -> None:
    write(
        "hn_hiring/search.json",
        {
            "hits": [
                {
                    "objectID": "41900001",
                    "title": "Ask HN: Who is hiring? (September 2026)",
                    "author": "whoishiring",
                    "created_at": iso(13),
                    "num_comments": 612,
                }
            ],
            "nbHits": 1,
        },
    )
    write(
        "hn_hiring/item_41900001.json",
        {
            "id": 41900001,
            "title": "Ask HN: Who is hiring? (September 2026)",
            "author": "whoishiring",
            "created_at": iso(13),
            "children": [
                {
                    "id": 41900101,
                    "author": "founder_a",
                    "created_at": iso(12),
                    "text": (
                        "Tecton | MLOps Engineer | Remote (US) | Full-time | "
                        "https://tecton.ai/careers<p>We build the feature platform for machine "
                        "learning. Looking for engineers comfortable with Python, Kubernetes and "
                        "Terraform. 4+ years. Salary $180,000 - $220,000.</p>"
                    ),
                },
                {
                    "id": 41900102,
                    "author": "cto_b",
                    "created_at": iso(12),
                    "text": (
                        "Harbor Analytics | Machine Learning Engineer | New York, NY (hybrid) | "
                        "$175k-$215k | https://harboranalytics.example.com/jobs/mle"
                        "<p>We do demand forecasting for shipping. Python, PyTorch, Airflow, "
                        "Snowflake. 3+ years.</p>"
                    ),
                },
                {
                    "id": 41900103,
                    "author": "random_commenter",
                    "created_at": iso(11),
                    "text": (
                        "<p>Does anyone else find these threads less useful than they used to "
                        "be? I have been reading them for years and the signal has dropped.</p>"
                    ),
                },
            ],
        },
    )


def ycombinator() -> None:
    write(
        "ycombinator/page1.json",
        {
            "companies": [
                {
                    "id": 30011,
                    "name": "Chalk",
                    "slug": "chalk",
                    "website": "https://chalk.ai",
                    "oneLiner": "The data platform for machine learning.",
                    "teamSize": 28,
                    "batch": "W22",
                    "status": "Active",
                    "tags": ["Machine Learning", "Developer Tools", "Data Engineering"],
                    "industries": ["B2B"],
                    "locations": ["San Francisco"],
                },
                {
                    "id": 30012,
                    "name": "Arcturus Labs",
                    "slug": "arcturus-labs",
                    "website": "https://arcturuslabs.com",
                    "oneLiner": "Open weight model infrastructure.",
                    "teamSize": 12,
                    "batch": "S24",
                    "status": "Active",
                    "tags": ["Artificial Intelligence", "Infrastructure"],
                    "industries": ["B2B"],
                    "locations": ["Remote"],
                },
                {
                    "id": 30013,
                    "name": "Tiny Consumer App",
                    "slug": "tiny-consumer-app",
                    "website": "https://tinyconsumer.example.com",
                    "oneLiner": "Photos for dogs.",
                    "teamSize": 3,
                    "batch": "S25",
                    "status": "Active",
                    "tags": ["Consumer"],
                    "industries": ["Consumer"],
                    "locations": ["San Francisco"],
                },
                {
                    "id": 30014,
                    "name": "Defunct AI",
                    "slug": "defunct-ai",
                    "website": "https://defunct.example.com",
                    "oneLiner": "Was an AI company.",
                    "teamSize": 40,
                    "batch": "W21",
                    "status": "Inactive",
                    "tags": ["Artificial Intelligence"],
                    "industries": ["B2B"],
                    "locations": ["New York"],
                },
            ],
            "page": 1,
            "totalPages": 1,
            "nextPage": None,
            "prevPage": None,
        },
    )


# --------------------------------------------------------------------------
# Tier 5: JSON-LD career pages
# --------------------------------------------------------------------------


def jsonld() -> None:
    blocks = [
        {
            "@context": "https://schema.org",
            "@type": "JobPosting",
            "title": "Machine Learning Engineer, Personalization",
            "datePosted": iso(5)[:10],
            "validThrough": iso(-40)[:10],
            "employmentType": "FULL_TIME",
            "identifier": {"@type": "PropertyValue", "name": "Oscar", "value": "OSC-2291"},
            "hiringOrganization": {
                "@type": "Organization",
                "name": "Oscar Health",
                "sameAs": "https://www.hioscar.com",
            },
            "jobLocation": {
                "@type": "Place",
                "address": {
                    "@type": "PostalAddress",
                    "addressLocality": "New York",
                    "addressRegion": "NY",
                    "addressCountry": "US",
                },
            },
            "baseSalary": {
                "@type": "MonetaryAmount",
                "currency": "USD",
                "value": {
                    "@type": "QuantitativeValue",
                    "minValue": 168000,
                    "maxValue": 205000,
                    "unitText": "YEAR",
                },
            },
            "url": "https://www.hioscar.com/careers/OSC-2291",
            "description": (
                "<p>Build the models that personalize care recommendations for our members.</p>"
                "<ul><li>Python, SQL, scikit-learn and PyTorch.</li>"
                "<li>Deploy with Docker on Kubernetes, monitor with MLflow.</li>"
                "<li>4+ years of applied machine learning experience.</li>"
                "<li>Hybrid, 2 days per week in our New York office.</li></ul>"
                "<p>Our stack is Python and Go. We write design docs, we run postmortems, and "
                "we watch p99 latency on production traffic.</p>"
            ),
        },
        {
            "@context": "https://schema.org",
            "@type": "JobPosting",
            "title": "Staff Machine Learning Engineer, Claims",
            "datePosted": iso(18)[:10],
            "employmentType": "FULL_TIME",
            "hiringOrganization": {"@type": "Organization", "name": "Oscar Health"},
            "jobLocationType": "TELECOMMUTE",
            "applicantLocationRequirements": {"@type": "Country", "name": "USA"},
            "url": "https://www.hioscar.com/careers/OSC-2318",
            "description": (
                "<p>Own the claims models end to end.</p><ul>"
                "<li>Python, SQL, XGBoost, LightGBM.</li>"
                "<li>7+ years of experience building production machine learning.</li>"
                "<li>Experience with Spark and Airflow.</li></ul>"
            ),
        },
    ]
    page = (
        "<!doctype html><html><head><title>Careers at Oscar Health</title>\n"
        + "\n".join(f'<script type="application/ld+json">{json.dumps(b)}</script>' for b in blocks)
        + '\n<script type="application/ld+json">{ this is not json }</script>\n'
        + "</head><body><h1>Open roles</h1></body></html>"
    )
    write("jsonld/hioscar_careers.html", page)
    write(
        "jsonld/hioscar_robots.txt",
        "User-agent: *\nDisallow: /admin/\nCrawl-delay: 3\n\nUser-agent: shortlist\nAllow: /careers\n",
    )
    write(
        "jsonld/blocked_robots.txt",
        "User-agent: *\nDisallow: /\n",
    )
    write(
        "jsonld/blocked_careers.html",
        "<!doctype html><html><body>This page must never be fetched.</body></html>",
    )


# --------------------------------------------------------------------------
# Tier 4: alert emails
# --------------------------------------------------------------------------


def _stacked_email(rows: list[tuple[str, str, str, str, str]], wrapper: str) -> str:
    """Build the table layout every one of these senders uses."""
    cells = []
    for title, company, location, extra, href in rows:
        tracked = wrapper.format(url=href.replace(":", "%3A").replace("/", "%2F"))
        cells.append(
            f"""<tr><td style="padding:12px">
  <a href="{tracked}" style="font-weight:bold">{title}</a><br>
  <span>{company}</span><br>
  <span>{location}</span><br>
  <span>{extra}</span><br>
  <a href="{tracked}">View job</a>
</td></tr>"""
        )
    return (
        "<html><body><table><tr><td><h2>Your job alert</h2></td></tr>"
        + "".join(cells)
        + '<tr><td><a href="https://example.com/unsubscribe">Unsubscribe</a></td></tr>'
        "</table></body></html>"
    )


def emails() -> None:
    write(
        "gmail/linkedin_alert.html",
        _stacked_email(
            [
                (
                    "Machine Learning Platform Engineer",
                    "Anthropic",
                    "San Francisco, CA (Remote)",
                    "$180,000 - $240,000",
                    "https://www.linkedin.com/comm/jobs/view/4123456789/",
                ),
                (
                    "Senior Machine Learning Engineer, Ranking",
                    "Etsy",
                    "Brooklyn, NY (Hybrid)",
                    "3 days per week onsite",
                    "https://www.linkedin.com/comm/jobs/view/4123456790/",
                ),
                (
                    "MLOps Engineer",
                    "Capital One",
                    "McLean, VA",
                    "$160,000 - $190,000",
                    "https://www.linkedin.com/comm/jobs/view/4123456791/",
                ),
            ],
            "https://www.linkedin.com/comm/l/?url={url}&trackingId=abc123&midToken=xyz",
        ),
    )
    write(
        "gmail/indeed_alert.html",
        _stacked_email(
            [
                (
                    "Machine Learning Engineer",
                    "Chewy",
                    "Plantation, FL",
                    "$150,000 - $185,000 a year",
                    "https://www.indeed.com/rc/clk?jk=a1b2c3d4e5f60718",
                ),
                (
                    "AI/ML Engineer",
                    "Prudential Financial",
                    "Newark, NJ",
                    "Full-time",
                    "https://www.indeed.com/rc/clk?jk=b2c3d4e5f6071829",
                ),
            ],
            "https://cts.indeed.com/v3?hl=en&url={url}&tk=1abcdef",
        ),
    )
    write(
        "gmail/dice_alert.html",
        _stacked_email(
            [
                (
                    "Machine Learning Engineer - W2 Only",
                    "TEKsystems",
                    "Jersey City, NJ",
                    "Contract",
                    "https://www.dice.com/job-detail/9f8e7d6c-1234-5678-9abc-def012345678",
                ),
                (
                    "Senior ML Engineer",
                    "Insight Global",
                    "Remote",
                    "Contract to hire",
                    "https://www.dice.com/job-detail/8e7d6c5b-2345-6789-abcd-ef0123456789",
                ),
            ],
            "https://click.dice.com/r?url={url}&eid=12345",
        ),
    )
    write(
        "gmail/builtin_alert.html",
        _stacked_email(
            [
                (
                    "Machine Learning Engineer, Pricing",
                    "Instacart",
                    "New York, NY",
                    "Hybrid",
                    "https://builtin.com/job/machine-learning-engineer-pricing/2991144",
                ),
            ],
            "https://email.builtin.com/c/{url}",
        ),
    )
    write(
        "gmail/wellfound_alert.html",
        _stacked_email(
            [
                (
                    "Founding ML Engineer",
                    "Harbor Analytics",
                    "New York, NY",
                    "$160k - $200k · 0.5% - 1.5%",
                    "https://wellfound.com/jobs/3388211-founding-ml-engineer",
                ),
            ],
            "https://wellfound.com/l/{url}",
        ),
    )
    write(
        "gmail/ziprecruiter_alert.html",
        _stacked_email(
            [
                (
                    "Machine Learning Engineer",
                    "Diverse Lynx",
                    "Teaneck, NJ",
                    "Contract",
                    "https://www.ziprecruiter.com/c/Diverse-Lynx/Job/Machine-Learning-Engineer?lvk=ABCdef123",
                ),
            ],
            "https://click.ziprecruiter.com/k/{url}",
        ),
    )
    write(
        "gmail/glassdoor_alert.html",
        _stacked_email(
            [
                (
                    "Machine Learning Engineer II",
                    "American Express",
                    "New York, NY",
                    "$145,000 - $175,000",
                    "https://www.glassdoor.com/job-listing/?jobListingId=1009887766",
                ),
            ],
            "https://www.glassdoor.com/partner/jobListing.htm?url={url}",
        ),
    )
    write(
        "gmail/unknown_sender.html",
        "<html><body><p>Weekly newsletter from a sender with no parser.</p></body></html>",
    )


def main() -> None:
    greenhouse()
    lever()
    ashby()
    workable()
    smartrecruiters()
    recruitee()
    remotive()
    remoteok()
    arbeitnow()
    himalayas()
    hn_hiring()
    ycombinator()
    jsonld()
    emails()
    print("\nfixtures written to", ROOT)


if __name__ == "__main__":
    main()
