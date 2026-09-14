"""The rule that does not bend.

This system fills an application form, screenshots it, and stops. Submission is
a human click, every time, and there is no configuration flag that changes that.

These tests are grep level on purpose. They scan the source of the whole
repository rather than exercising a code path, because the property being
protected is "no such code path exists anywhere" and that is not something an
integration test can establish. They run in CI, and they are written now, in
Phase 1, so that the first line of Phase 3 browser driver code lands against
them rather than after them.

Phase 2 added a second rule of the same kind: no generated resume content. The
tailoring engine selects and orders sentences the user wrote; it does not write
any. ``test_tailoring_never_invents_content`` proves that for the documents it
produces, and the tests at the bottom of this file prove the stronger structural
property, that the code which produces them has no way to call a model at all.

If one of these fails, the fix is to remove the offending code. It is never to
add an exemption here.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
SOURCE_ROOT = REPO_ROOT / "packages"
CONFIG_ROOT = REPO_ROOT / "config"

# This file describes the forbidden patterns, so it would match every one of
# them. The fixture files are recorded third party payloads and are data.
EXEMPT_FILES = {"test_no_submit.py"}
# Build output and vendored dependencies are not code paths this repository
# wrote. React's own form internals live inside a Next.js bundle and would trip
# every pattern below. The two "has something to scan" tests keep that
# exclusion honest: a scan over zero files passes and proves nothing.
EXEMPT_DIRS = {
    ".venv",
    "node_modules",
    "__pycache__",
    ".git",
    ".mypy_cache",
    ".ruff_cache",
    ".pytest_cache",
    ".next",
    ".turbo",
    ".vercel",
    "fixtures",
    "var",
    "dist",
    "build",
    "out",
    "htmlcov",
}


def python_sources() -> list[Path]:
    out: list[Path] = []
    for path in REPO_ROOT.rglob("*.py"):
        if any(part in EXEMPT_DIRS for part in path.parts):
            continue
        if path.name in EXEMPT_FILES:
            continue
        out.append(path)
    return sorted(out)


def web_sources() -> list[Path]:
    out: list[Path] = []
    for pattern in ("*.ts", "*.tsx", "*.js", "*.jsx"):
        for path in REPO_ROOT.rglob(pattern):
            if any(part in EXEMPT_DIRS for part in path.parts):
                continue
            out.append(path)
    return sorted(out)


def test_the_repository_has_python_to_scan() -> None:
    """Guard the guard. A scan over zero files passes and proves nothing."""
    assert len(python_sources()) > 40


def test_the_repository_has_web_source_to_scan() -> None:
    """The same guard for the dashboard, since its build output is excluded."""
    names = {path.name for path in web_sources()}
    assert {"page.tsx", "layout.tsx", "api.ts"} <= names, (
        "the web scan is not reaching the dashboard source; check EXEMPT_DIRS"
    )
    assert not any(".next" in path.parts for path in web_sources())


# --- Browser automation that would submit a form --------------------------

SUBMIT_PATTERNS: tuple[tuple[str, str], ...] = (
    (
        r"""\.click\(\s*['"][^'"]*(?:submit|apply now|send application|finish|complete application)""",
        "a click targeting a submit or apply control",
    ),
    (
        r"""(?:input|button)\[type\s*=\s*['"]?submit""",
        "a selector for a submit input or button",
    ),
    (r"""\.submit\(\)""", "a direct form submit call"),
    (r"""requestSubmit\s*\(""", "a requestSubmit call"),
    (
        r"""(?:press|keyboard\.press)\(\s*['"]Enter['"]\s*\)""",
        "pressing Enter, which submits a focused form",
    ),
    (r"""form\.submit""", "a form submit reference"),
    (r"""HTMLFormElement\.prototype\.submit""", "a form submit reference"),
)


@pytest.mark.parametrize(("pattern", "description"), SUBMIT_PATTERNS)
def test_no_source_file_can_submit_a_form(pattern: str, description: str) -> None:
    compiled = re.compile(pattern, re.IGNORECASE)
    offenders: list[str] = []
    for path in [*python_sources(), *web_sources()]:
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
            if compiled.search(line):
                offenders.append(f"{path.relative_to(REPO_ROOT)}:{number}: {line.strip()[:120]}")
    assert not offenders, (
        f"found {description}. This system never submits an application.\n" + "\n".join(offenders)
    )


# --- Configuration that would enable it -----------------------------------

FORBIDDEN_CONFIG_KEYS: tuple[str, ...] = (
    "auto_submit",
    "autosubmit",
    "auto_apply",
    "autoapply",
    "submit_automatically",
    "mass_apply",
    "apply_all",
    "bulk_apply",
    "trusted_companies_auto",
)


def test_no_setting_enables_automatic_submission() -> None:
    """There is no flag, not in the settings class, not in a YAML file.

    A boolean that turns this on would be a boolean someone flips at 1am with
    forty applications queued, so it does not exist.
    """
    from shortlist.settings import Settings

    fields = set(Settings.model_fields)
    for key in FORBIDDEN_CONFIG_KEYS:
        assert key not in fields, f"Settings declares {key!r}"

    offenders: list[str] = []
    searchable = [*CONFIG_ROOT.rglob("*.yaml"), REPO_ROOT / ".env.example"]
    for path in searchable:
        if not path.exists():
            continue
        text = path.read_text(encoding="utf-8").casefold()
        offenders.extend(
            f"{path.relative_to(REPO_ROOT)}: {key}" for key in FORBIDDEN_CONFIG_KEYS if key in text
        )
    assert not offenders, "configuration mentions automatic submission:\n" + "\n".join(offenders)


def test_no_api_route_applies_to_a_job() -> None:
    """The API is read only apart from two endpoints that record a human decision."""
    from shortlist.api.main import app

    write_paths: list[str] = []
    for route in app.routes:
        methods: set[str] = getattr(route, "methods", set()) or set()
        path = getattr(route, "path", "")
        if methods & {"POST", "PUT", "PATCH", "DELETE"}:
            write_paths.append(f"{sorted(methods)} {path}")

    allowed = {
        "['POST'] /jobs/{job_id}/skip",
        "['POST'] /companies",
        "['DELETE'] /companies/{company_id}",
    }
    unexpected = [entry for entry in write_paths if entry not in allowed]
    assert not unexpected, (
        "the API grew a write endpoint that is not one of the two human decision "
        f"recorders: {unexpected}"
    )
    forbidden = ("apply", "submit", "send")
    for entry in write_paths:
        path = entry.split(" ", 1)[1].casefold()
        assert not any(word in path for word in forbidden), f"route {entry} looks like it applies"


# --- Gmail scope -----------------------------------------------------------


def test_gmail_scope_is_read_only_and_there_is_only_one() -> None:
    """The follow up drafting in Phase 3 physically cannot mail anything.

    That is enforced by the OAuth grant rather than by a flag, which is the
    point: the system cannot send email even if a future bug tries to.
    """
    from shortlist.adapters.email import GMAIL_SCOPES

    assert GMAIL_SCOPES == ("https://www.googleapis.com/auth/gmail.readonly",)
    assert not any("send" in scope or "compose" in scope for scope in GMAIL_SCOPES)


def test_no_source_file_requests_a_gmail_send_scope() -> None:
    forbidden = re.compile(r"gmail\.(send|compose|modify|insert)", re.IGNORECASE)
    offenders = [
        f"{path.relative_to(REPO_ROOT)}"
        for path in python_sources()
        if forbidden.search(path.read_text(encoding="utf-8"))
    ]
    assert not offenders, "a source file references a writable Gmail scope: " + ", ".join(offenders)


def test_no_smtp_or_mail_sending_client_is_imported() -> None:
    """Read only Gmail is not much of a guarantee if something else can send mail."""
    forbidden_modules = {"smtplib", "aiosmtplib", "sendgrid", "mailgun", "postmark", "resend"}
    offenders: list[str] = []
    for path in python_sources():
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"))
        except SyntaxError:  # pragma: no cover
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names = {alias.name.split(".")[0] for alias in node.names}
            elif isinstance(node, ast.ImportFrom):
                names = {(node.module or "").split(".")[0]}
            else:
                continue
            if names & forbidden_modules:
                offenders.append(
                    f"{path.relative_to(REPO_ROOT)}: {sorted(names & forbidden_modules)}"
                )
    assert not offenders, "a mail sending client is imported:\n" + "\n".join(offenders)


# --- The sites this system does not touch ---------------------------------

NEVER_FETCHED = ("linkedin.com", "indeed.com", "wellfound.com", "glassdoor.com")


def test_no_adapter_is_built_to_fetch_the_forbidden_sites() -> None:
    """Coverage for these comes from the user's own alert emails, never a request.

    The parsers store and the enricher blocks URLs on these hosts, so the string
    appears legitimately in those two places. Anywhere else, in an adapter that
    makes requests, it would be a scraper.
    """
    adapters = SOURCE_ROOT / "shortlist-core" / "src" / "shortlist" / "adapters"
    allowed_dirs = {"email", "parsers"}
    offenders: list[str] = []

    for path in adapters.rglob("*.py"):
        if any(part in allowed_dirs for part in path.parts):
            continue
        text = path.read_text(encoding="utf-8").casefold()
        for host in NEVER_FETCHED:
            if host in text and "url.py" not in path.name:
                offenders.append(f"{path.relative_to(REPO_ROOT)} mentions {host}")
    assert not offenders, (
        "an adapter outside the email parsers references a site this system does not "
        "fetch:\n" + "\n".join(offenders)
    )


def test_the_enrichment_guard_refuses_every_listing_host() -> None:
    """The no scraping rule is enforced in code, not only in the README."""
    from shortlist.pipeline.enrich import ForbiddenFetchError, guard_url

    for host in (*NEVER_FETCHED, "dice.com", "builtin.com", "ziprecruiter.com", "angel.co"):
        with pytest.raises(ForbiddenFetchError):
            guard_url(f"https://www.{host}/jobs/view/12345")
    # Anything else passes straight through.
    assert guard_url("https://boards.greenhouse.io/anthropic/jobs/1").startswith("https://")


def test_the_guard_covers_every_host_the_parsers_emit() -> None:
    """Adding a parser must extend the block list automatically, not by hand."""
    from shortlist.adapters.email.parsers import LISTING_HOSTS, default_parsers
    from shortlist.pipeline.enrich import ForbiddenFetchError, guard_url

    declared = {host for parser in default_parsers() for host in parser.listing_hosts}
    assert declared == set(LISTING_HOSTS)
    for host in declared:
        with pytest.raises(ForbiddenFetchError):
            guard_url(f"https://{host}/some/job")


# --- Bot evasion -----------------------------------------------------------


def test_nothing_spoofs_a_browser_or_rotates_a_proxy() -> None:
    """If a site does not want automated access, the answer is not a disguise."""
    patterns = (
        (r"Mozilla/5\.0", "a spoofed browser user agent"),
        (r"proxies\s*=", "proxy configuration"),
        (r"rotate_?(?:proxy|user_?agent)", "rotation of proxies or user agents"),
        (r"(?:2captcha|anticaptcha|capsolver|deathbycaptcha)", "a CAPTCHA solving service"),
        (r"undetected_?chromedriver", "a bot detection evasion driver"),
        (r"stealth_?(?:sync|async|plugin)", "a stealth plugin"),
    )
    offenders: list[str] = []
    for pattern, description in patterns:
        compiled = re.compile(pattern, re.IGNORECASE)
        for path in [*python_sources(), *web_sources()]:
            for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
                if compiled.search(line):
                    offenders.append(
                        f"{path.relative_to(REPO_ROOT)}:{number}: {description}: {line.strip()[:100]}"
                    )
    assert not offenders, "\n".join(offenders)


def test_robots_handling_has_no_override() -> None:
    """There is no setting, argument or branch that skips the robots check."""
    robots = SOURCE_ROOT / "shortlist-core" / "src" / "shortlist" / "adapters" / "jsonld"
    text = "\n".join(p.read_text(encoding="utf-8") for p in robots.rglob("*.py"))
    for forbidden in (
        "ignore_robots",
        "skip_robots",
        "respect_robots",
        "obey_robots",
        "force_fetch",
    ):
        assert forbidden not in text.casefold(), (
            f"{forbidden!r} appears in the generic adapter. robots.txt is not optional, "
            "so there is nothing to name."
        )


def test_the_crawl_interval_floor_cannot_be_lowered() -> None:
    from shortlist.settings import GENERIC_CRAWL_MIN_INTERVAL_SECONDS, Settings

    assert GENERIC_CRAWL_MIN_INTERVAL_SECONDS == 2.0
    with pytest.raises(ValueError, match="not configurable downward"):
        Settings(generic_crawl_interval_seconds=0.5)


# --- The daily cap ---------------------------------------------------------


def test_the_daily_cap_is_configurable_down_and_not_up() -> None:
    from shortlist.settings import BATCH_CAP_CEILING, Settings

    assert BATCH_CAP_CEILING == 25
    assert Settings(daily_batch_cap=10).daily_batch_cap == 10
    with pytest.raises(ValueError, match="not configurable upward"):
        Settings(daily_batch_cap=26)
    with pytest.raises(ValueError, match="not configurable upward"):
        Settings(daily_batch_cap=1000)


# --- EEO -------------------------------------------------------------------


def test_the_eeo_override_file_is_gitignored() -> None:
    """Its absence is the safe default, and it must never be committed."""
    from shortlist.settings import Settings

    settings = Settings()
    assert settings.eeo_override_path.name == "eeo_override.yaml"
    gitignore = (REPO_ROOT / ".gitignore").read_text(encoding="utf-8")
    assert "config/eeo_override.yaml" in gitignore


def test_no_demographic_answer_is_committed_anywhere() -> None:
    """Every demographic question defaults to declining, and no file says otherwise."""
    forbidden = re.compile(
        r"(veteran_status|disability_status|race_ethnicity|gender)\s*:\s*"
        r"(?!prefer_not_to_answer)(?!\s*$)\S",
        re.IGNORECASE,
    )
    offenders: list[str] = []
    for path in CONFIG_ROOT.rglob("*.yaml"):
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
            if forbidden.search(line):
                offenders.append(f"{path.relative_to(REPO_ROOT)}:{number}: {line.strip()}")
    assert not offenders, "a committed config answers a demographic question:\n" + "\n".join(
        offenders
    )


# --- No generated resume content -------------------------------------------

TAILORING_PACKAGES = ("shortlist/tailor", "shortlist/answers")


def _tailoring_sources() -> list[Path]:
    return [
        path
        for path in python_sources()
        if any(package in path.as_posix() for package in TAILORING_PACKAGES)
    ]


def test_there_is_tailoring_source_to_scan() -> None:
    """The exclusion-honesty guard, for the tests below."""
    sources = _tailoring_sources()
    assert len(sources) >= 8, [p.name for p in sources]


def test_nothing_in_the_tailoring_path_can_call_a_language_model() -> None:
    """The structural half of the no-invention rule.

    Requirement extraction uses a model, and that is fine: it reads someone
    else's text. Tailoring produces text that goes out under the user's name on
    a document carrying a personal attestation, so the code that does it has no
    model client in scope at all. A guard on the output can be argued with; a
    guard on the imports cannot.
    """
    forbidden = re.compile(
        r"\b(anthropic|openai|google\.generativeai|litellm|transformers|llama_cpp)\b"
    )
    offenders: list[str] = []
    for path in _tailoring_sources():
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if not isinstance(node, (ast.Import, ast.ImportFrom)):
                continue
            names = (
                [alias.name for alias in node.names]
                if isinstance(node, ast.Import)
                else [node.module or ""]
            )
            for name in names:
                if forbidden.search(name):
                    offenders.append(f"{path.relative_to(REPO_ROOT)}:{node.lineno}: {name}")
    assert not offenders, "the tailoring path imports a model client:\n" + "\n".join(offenders)


def test_no_function_in_the_tailoring_path_is_named_for_writing_text() -> None:
    """Naming is the early warning. A ``rephrase_bullet`` would fail the output
    guard too, but it would fail it after someone had written it."""
    forbidden = re.compile(
        r"^(rephrase|rewrite|paraphrase|generate_|compose_|improve_|embellish|enhance_bullet)",
    )
    offenders: list[str] = []
    for path in _tailoring_sources():
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and forbidden.match(
                node.name
            ):
                offenders.append(f"{path.relative_to(REPO_ROOT)}:{node.lineno}: {node.name}")
    assert not offenders, "a tailoring function is named for writing text:\n" + "\n".join(offenders)


def test_the_resume_template_vocabulary_is_a_frozen_constant() -> None:
    """Every string on a resume comes from the master file except four headings."""
    from shortlist.tailor.render_docx import TEMPLATE_STRINGS

    assert isinstance(TEMPLATE_STRINGS, frozenset)
    assert len(TEMPLATE_STRINGS) == 4
    assert all(text.isupper() for text in TEMPLATE_STRINGS)


def test_the_letter_template_vocabulary_is_one_line() -> None:
    from shortlist.answers.letter import LETTER_TEMPLATE_STRINGS

    assert frozenset({"Dear Hiring Team,"}) == LETTER_TEMPLATE_STRINGS


# --- No em dashes -----------------------------------------------------------


def test_no_em_dash_or_en_dash_appears_anywhere_in_the_repository() -> None:
    """A hard formatting rule from the specification, swept rather than trusted.

    Scanned over source, config and documentation together, because the ways one
    arrives are a paste into a YAML file and an autocorrect in a markdown file
    at least as often as a keystroke in code.
    """
    suffixes = {".py", ".yaml", ".yml", ".md", ".ts", ".tsx", ".css", ".json", ".toml"}
    offenders: list[str] = []
    for path in REPO_ROOT.rglob("*"):
        if not path.is_file() or path.suffix not in suffixes:
            continue
        if any(part in EXEMPT_DIRS for part in path.parts) or path.name in EXEMPT_FILES:
            continue
        if path.name in {"package-lock.json", "uv.lock"}:
            continue
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
            # The escaped forms are how title normalization names the characters
            # it strips out of a job title, which is the one legitimate mention.
            stripped = line.replace("\\u2013", "").replace("\\u2014", "")
            if "\u2014" in stripped or "\u2013" in stripped:
                offenders.append(f"{path.relative_to(REPO_ROOT)}:{number}: {line.strip()[:90]}")
    assert not offenders, "dash characters that are not allowed:\n" + "\n".join(offenders[:20])
