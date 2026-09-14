"""Title normalization and the canonical role taxonomy.

Two different jobs here, deliberately kept apart.

``title_key`` is what the dedupe hash uses. It removes the noise sources add
(requisition numbers, appended locations, "(Remote)", employment type suffixes)
and keeps everything that distinguishes one requisition from another, seniority
included.

``canonical_role`` maps a title onto the taxonomy the scorer compares against.
It is lossy on purpose: "Machine Learning Engineer II" and "Senior ML Engineer"
are both ``ml_engineer`` for scoring, and are two different rows for dedupe.
"""

from __future__ import annotations

import re

from shortlist.normalize.company import strip_accents
from shortlist.schema.enums import Seniority

_WS = re.compile(r"\s+")

# Requisition identifiers sources append: "(R-12345)", "[JR0098]", "#4471",
# "- 2024-1187". Removed before the key is built.
_REQ_ID = re.compile(
    r"""
    (?:
        [\(\[\{]\s*(?:req(?:uisition)?\s*)?(?:id\s*)?[#:]?\s*[a-z]{0,4}[-_]?\d{3,}[a-z0-9\-_]*\s*[\)\]\}]
      | \s[-\u2013]\s*(?:req(?:uisition)?\s*)?(?:id\s*)?[#:]?\s*[a-z]{0,4}[-_]?\d{4,}[a-z0-9\-_]*\s*$
      | \s\#\s*\d{3,}\s*$
    )
    """,
    re.IGNORECASE | re.VERBOSE,
)

# Trailing parentheticals that describe arrangement or place, not the job.
_TRAILING_PARENS = re.compile(
    r"\s*[\(\[]\s*(remote|hybrid|on[\s\-]?site|onsite|contract|full[\s\-]?time|part[\s\-]?time|"
    r"w2|c2c|usa?|united states|u\.s\.?|us[\s\-]?based|anywhere|multiple locations|new grad|"
    r"\d+\s*(?:days?|dpw)[^)\]]*)\s*[\)\]]\s*",
    re.IGNORECASE,
)

# Location or arrangement appended after a separator at the end of a title.
_TRAILING_SUFFIX = re.compile(
    r"\s*[\-\u2013\u2014,|/]+\s*"  # separators a title may use, escaped
    r"(remote(?:\s*[-,]?\s*(?:us|usa|united states|anywhere|global|emea|amer))?"
    r"|hybrid|on[\s\-]?site|onsite"
    r"|full[\s\-]?time|part[\s\-]?time|contract(?:or)?|temp(?:orary)?|intern(?:ship)?"
    r"|w2(?:\s*only)?|c2c(?:\s*only)?|corp[\s\-]?to[\s\-]?corp"
    r"|[a-z .]+,\s*[a-z]{2}"
    r"|united states|usa|us)\s*$",
    re.IGNORECASE,
)

_PUNCT = re.compile(r"[^\w\s+#/]+")

_SENIORITY_PATTERNS: tuple[tuple[Seniority, re.Pattern[str]], ...] = (
    (Seniority.VP, re.compile(r"\b(vp|vice president|svp|evp)\b", re.I)),
    (Seniority.DIRECTOR, re.compile(r"\b(director|head of)\b", re.I)),
    (
        Seniority.MANAGER,
        re.compile(r"\b(manager|mgr|people manager|engineering manager|em)\b", re.I),
    ),
    (Seniority.PRINCIPAL, re.compile(r"\b(principal|distinguished|fellow|architect)\b", re.I)),
    (Seniority.STAFF, re.compile(r"\b(staff|lead|l6|l7|e6|e7)\b", re.I)),
    (
        Seniority.SENIOR,
        re.compile(r"\b(senior|sr\.?|snr|iii|iv|l5|e5|level\s*[345])\b", re.I),
    ),
    (Seniority.INTERN, re.compile(r"\b(intern|internship|co[\s\-]?op|apprentice)\b", re.I)),
    (
        Seniority.JUNIOR,
        re.compile(
            r"\b(junior|jr\.?|entry[\s\-]level|new grad(?:uate)?|associate|i{1,2}|l3)\b", re.I
        ),
    ),
)

# Canonical roles, matched in order. First hit wins, so the specific patterns
# come before the general ones.
_ROLE_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "mlops_engineer",
        re.compile(r"\b(mlops|ml ?ops|model ops|modelops)\b", re.I),
    ),
    (
        "ml_platform_engineer",
        re.compile(
            r"\b(ml|machine learning|ai)\b[\w\s/]{0,20}\b(platform|infrastructure|infra|systems)\b"
            r"|\b(platform|infrastructure|infra)\b[\w\s/]{0,20}\b(ml|machine learning|ai)\b",
            re.I,
        ),
    ),
    (
        # Ordered before applied_ml_engineer: "Applied Scientist" is a research
        # track and "Applied Machine Learning Engineer" is not. A single loose
        # pattern swallows both and scores them the same.
        "applied_scientist",
        re.compile(r"\bapplied\b[\w\s/]{0,24}\bscientist\b|\bresearch applied scientist\b", re.I),
    ),
    (
        "applied_ml_engineer",
        re.compile(
            r"\bapplied\b[\w\s/]{0,20}\b(ml|machine learning|ai)\b[\w\s/]{0,16}\bengineer\b",
            re.I,
        ),
    ),
    (
        "ml_engineer",
        re.compile(
            r"\b(machine learning engineer|ml engineer|mle|ai engineer|artificial intelligence engineer"
            r"|deep learning engineer|nlp engineer|llm engineer|genai engineer"
            r"|generative ai engineer|ai/ml engineer|ai ml engineer)\b",
            re.I,
        ),
    ),
    (
        "research_scientist",
        re.compile(r"\b(research scientist|research engineer|member of technical staff)\b", re.I),
    ),
    (
        "data_scientist",
        re.compile(r"\b(data scientist|decision scientist|quantitative analyst)\b", re.I),
    ),
    (
        "data_engineer",
        re.compile(r"\b(data engineer|analytics engineer|big data engineer|etl developer)\b", re.I),
    ),
    (
        "data_analyst",
        re.compile(
            r"\b(data analyst|business analyst|bi analyst|reporting analyst|insights analyst)\b",
            re.I,
        ),
    ),
    (
        "software_engineer",
        re.compile(
            r"\b(software engineer|sde|backend engineer|full[\s\-]?stack engineer|developer)\b",
            re.I,
        ),
    ),
    (
        "ai_evaluation",
        re.compile(
            r"\b(ai trainer|ai training|model evaluat\w+|llm evaluat\w+|red team\w*|annotat\w+|rlhf)\b",
            re.I,
        ),
    ),
)

# Titles that are not engineering roles whatever vocabulary they borrow.
#
# Matched against the ROLE HEAD, meaning the part of the title before the first
# comma, parenthesis or dash, never the whole string. "Enterprise Account
# Executive, AI Platform" is a sales job and its head says so. "Machine Learning
# Engineer, Marketing Science" is an engineering job whose domain happens to be
# marketing, and matching the whole title would throw it away.
_HARD_NEGATIVE = re.compile(
    r"\b(sales|account executive|account manager|recruiter|recruiting|talent|"
    r"customer success|solutions consultant|solutions architect|pre[\s\-]?sales|"
    r"business development|bdr|sdr|marketer|"
    r"technical writer|program manager|product manager|product owner|scrum master|"
    r"professor|lecturer|teaching assistant|nurse|driver|technician|"
    r"paralegal|accountant|controller|bookkeeper)\b",
    re.I,
)
_ROLE_HEAD_SPLIT = re.compile(r"[,(\[\u2013\u2014|]|\s[-]\s")


def role_head(title: str) -> str:
    """The part of a title that names the job, before any qualifier."""
    return _ROLE_HEAD_SPLIT.split(clean_title(title), maxsplit=1)[0].strip()


def clean_title(raw: str) -> str:
    """Title with source noise removed and original casing preserved."""
    value = strip_accents(raw)
    value = _REQ_ID.sub(" ", value)
    # Trailing parentheticals and suffixes can stack: "ML Engineer (Remote) - US".
    for _ in range(3):
        before = value
        value = _TRAILING_PARENS.sub(" ", value)
        value = _TRAILING_SUFFIX.sub("", value)
        if value == before:
            break
    return _WS.sub(" ", value).strip(" -,|/\u2013\u2014")


def title_key(raw: str) -> str:
    """The dedupe component. Cleaned, casefolded, punctuation collapsed.

    Seniority is kept. Two requisitions that differ only by level are two
    requisitions.
    """
    cleaned = clean_title(raw).casefold()
    cleaned = cleaned.replace("&", " and ")
    cleaned = _PUNCT.sub(" ", cleaned)
    cleaned = _WS.sub(" ", cleaned).strip()
    # Roman and arabic level markers say the same thing. Fold them so
    # "Engineer II" and "Engineer 2" do not become two rows.
    levels = {" ii": " 2", " iii": " 3", " iv": " 4", " i": " 1", " v": " 5"}
    for roman, arabic in levels.items():
        if cleaned.endswith(roman):
            cleaned = cleaned[: -len(roman)] + arabic
            break
    return cleaned


def extract_seniority(raw: str) -> Seniority:
    """Seniority as the title states it. UNSPECIFIED when the title is silent."""
    cleaned = clean_title(raw)
    for level, pattern in _SENIORITY_PATTERNS:
        if pattern.search(cleaned):
            return level
    return Seniority.UNSPECIFIED


def canonical_role(raw: str) -> str:
    """Map a title onto the scoring taxonomy.

    Returns ``other`` when nothing matches, which is a real answer and is scored
    as such rather than being treated as a parsing failure.
    """
    cleaned = clean_title(raw)
    if _HARD_NEGATIVE.search(role_head(cleaned)):
        return "non_target"
    for role, pattern in _ROLE_PATTERNS:
        if pattern.search(cleaned):
            return role
    if _HARD_NEGATIVE.search(cleaned):
        return "non_target"
    return "other"


def mentions_phd_requirement(title: str) -> bool:
    """Whether the title itself gates on a doctorate."""
    return bool(re.search(r"\b(ph\.?\s?d|doctoral|postdoc)\b", title, re.I))
