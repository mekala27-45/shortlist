"""Requirement extraction providers.

Two implementations behind one protocol.

``AnthropicExtractor`` is the real one. It uses a tool definition generated from
the ``Requirements`` Pydantic model so the response is schema constrained rather
than parsed out of prose, and it validates the result through the same model
before returning it.

``VocabularyExtractor`` runs when no API key is configured. It is not a stub and
it does not return mock data: it matches the maintained skill vocabulary against
the description and reads the small number of statements that are genuinely
deterministic in job postings, such as a stated years range or an explicit "we
do not sponsor". It is meaningfully worse than the model at everything else and
it says so: every row it produces is stamped ``vocabulary``, the dashboard
shows which extractor produced each posting, and an analytics query that mixes
the two without splitting on that column is measuring the extractor rather than
the market.
"""

from __future__ import annotations

import abc
import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, cast

from shortlist.extract.prompt import PROMPT_VERSION, SYSTEM_PROMPT, build_user_prompt
from shortlist.extract.vocabulary import SkillVocabulary
from shortlist.logging_setup import get_logger
from shortlist.normalize.title import extract_seniority
from shortlist.schema.enums import ExtractionMethod, RemoteType, Seniority, SponsorshipStatement
from shortlist.schema.requirements import KNOWN_DOMAIN_TAGS, KNOWN_RED_FLAGS, Requirements
from shortlist.settings import Settings

log = get_logger(__name__)


@dataclass(slots=True)
class ExtractionOutput:
    requirements: Requirements
    method: ExtractionMethod
    model: str | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None


class ExtractionProvider(abc.ABC):
    prompt_version: str = PROMPT_VERSION

    @abc.abstractmethod
    async def extract(
        self, *, title: str, company: str, location: str, description: str
    ) -> ExtractionOutput: ...


if TYPE_CHECKING:  # pragma: no cover - typing only
    from anthropic.types import ToolUseBlock


class AnthropicExtractor(ExtractionProvider):
    """Structured extraction through a language model with a schema constrained response."""

    TOOL_NAME = "record_requirements"

    def __init__(self, settings: Settings) -> None:
        if settings.anthropic_api_key is None:
            msg = "AnthropicExtractor requires SHORTLIST_ANTHROPIC_API_KEY"
            raise ValueError(msg)
        # Deferred: the SDK is only needed when a key is configured, and the
        # vocabulary path must work without it installed.
        from anthropic import AsyncAnthropic  # noqa: PLC0415

        self.settings = settings
        self.model = settings.extraction_model
        kwargs: dict[str, Any] = {
            "api_key": settings.anthropic_api_key.get_secret_value(),
            "timeout": settings.extraction_timeout_seconds,
            "max_retries": 2,
        }
        if settings.anthropic_base_url:
            kwargs["base_url"] = settings.anthropic_base_url
        self._client = AsyncAnthropic(**kwargs)

    @staticmethod
    def tool_schema() -> dict[str, Any]:
        """The response schema, generated from the Pydantic model.

        Generated rather than hand written so the tool definition and the
        validation model cannot drift. A hand written copy would fall out of
        date the first time a field is added.
        """
        schema = Requirements.model_json_schema()
        schema.pop("title", None)
        return {
            "name": AnthropicExtractor.TOOL_NAME,
            "description": "Record the structured requirements stated in this job posting.",
            "input_schema": _inline_defs(schema),
        }

    async def extract(
        self, *, title: str, company: str, location: str, description: str
    ) -> ExtractionOutput:
        message = await self._client.messages.create(
            model=self.model,
            max_tokens=2000,
            system=SYSTEM_PROMPT,
            # The SDK types these as its own TypedDicts. The schema is
            # generated from the Pydantic model and validated by the API, so the
            # cast marks the boundary rather than hiding a shape mismatch.
            tools=cast("Any", [self.tool_schema()]),
            tool_choice=cast("Any", {"type": "tool", "name": self.TOOL_NAME}),
            messages=[
                {
                    "role": "user",
                    "content": build_user_prompt(
                        title=title, company=company, location=location, description=description
                    ),
                }
            ],
        )
        payload: dict[str, Any] | None = None
        for block in message.content:
            # A response can carry thinking and text blocks alongside the tool
            # call, so narrow by type rather than assuming a position.
            if isinstance(block, ToolUseBlock) and block.name == self.TOOL_NAME:
                payload = dict(cast("dict[str, Any]", block.input))
                break
        if payload is None:
            msg = "the model returned no tool_use block"
            raise ValueError(msg)

        usage = getattr(message, "usage", None)
        return ExtractionOutput(
            requirements=Requirements.model_validate(payload),
            method=ExtractionMethod.LLM,
            model=self.model,
            input_tokens=getattr(usage, "input_tokens", None),
            output_tokens=getattr(usage, "output_tokens", None),
        )


def _inline_defs(schema: dict[str, Any]) -> dict[str, Any]:
    """Resolve $defs into the schema body.

    Pydantic emits enums as $ref entries into $defs. The tool API accepts that,
    but inlining keeps the definition readable when it is logged and avoids
    depending on a particular reference resolution behaviour.
    """
    defs = schema.pop("$defs", {})
    if not defs:
        return schema

    def resolve(node: Any, depth: int = 0) -> Any:
        if depth > 8:
            return node
        if isinstance(node, dict):
            if "$ref" in node and isinstance(node["$ref"], str):
                name = node["$ref"].rsplit("/", 1)[-1]
                target = defs.get(name)
                if isinstance(target, dict):
                    merged = {k: v for k, v in node.items() if k != "$ref"}
                    return {**resolve(target, depth + 1), **merged}
            return {k: resolve(v, depth + 1) for k, v in node.items()}
        if isinstance(node, list):
            return [resolve(v, depth + 1) for v in node]
        return node

    resolved: dict[str, Any] = resolve(schema)
    return resolved


# --- The no-key path ------------------------------------------------------

# Every "N years" in a posting, range or single figure, with the range arm
# optional so one pass finds both shapes in the order they were written.
_YEARS_ANY = re.compile(
    r"(?P<lo>\d{1,2})\s*(?:\+|plus)?\s*"
    r"(?:(?:-|to|\u2013)\s*(?P<hi>\d{1,2})\s*\+?\s*)?"
    r"(?:years?|yrs?)\b",
    re.IGNORECASE,
)
# A figure is a requirement only when the sentence around it is about
# experience. Postings say "five years of double digit growth" and "a two year
# roadmap", and reading either as a requirement throws away a reachable job.
_EXPERIENCE_NEARBY = re.compile(
    r"\b(experience|experienced|background|track record|hands[- ]on|"
    r"professional|industry|practical|working|worked|expertise|"
    r"proficiency|building|developing)\b",
    re.IGNORECASE,
)
# "a 4 year degree" is a credential, not a length of career.
_YEARS_OF_SCHOOL = re.compile(
    r"^\W{0,3}(degree|program|programme|university|college|diploma|course)\b",
    re.IGNORECASE,
)
_YEARS_WINDOW = 56
_CLEARANCE = re.compile(
    r"\b(security clearance|ts/sci|top secret|secret clearance|public trust|"
    r"polygraph|dod clearance)\b",
    re.IGNORECASE,
)
_CITIZENSHIP = re.compile(
    r"\b(u\.?s\.? citizen(ship)?( is)? required|must be a (u\.?s\.?|united states) citizen|"
    r"itar|export control|green card holder|permanent resident.{0,20}required)\b",
    re.IGNORECASE,
)
_NO_SPONSOR = re.compile(
    r"(?:not|unable to|cannot|will not|do not|does not)\s+(?:be able to\s+)?"
    r"(?:provide|offer|consider)?\s*(?:visa\s+)?sponsor(ship)?"
    r"|no (?:visa )?sponsorship|without (?:the need for )?sponsorship|"
    r"sponsorship is not available",
    re.IGNORECASE,
)
_WILL_SPONSOR = re.compile(
    r"(?:we|will|can|happy to|able to)\s+(?:will\s+)?sponsor|sponsorship (?:is )?available|"
    r"visa sponsorship (?:is )?(?:offered|provided|available)",
    re.IGNORECASE,
)
_REMOTE = re.compile(r"\b(fully remote|100% remote|remote[- ]first|work from anywhere)\b", re.I)
_HYBRID = re.compile(
    r"\b(hybrid|(\d)\s*days?\s*(?:per week|a week|in (?:the )?office|onsite|in office))\b", re.I
)
_ONSITE = re.compile(r"\b(on[- ]?site|in[- ]office|in[- ]person)\b", re.I)
_DAYS_IN_OFFICE = re.compile(r"(\d)\s*days?\s*(?:per week|a week|in (?:the )?office|onsite)", re.I)
_DEGREE = re.compile(
    r"\b(ph\.?d|doctorate|master'?s?(?: degree)?|bachelor'?s?(?: degree)?|b\.?s\.?|m\.?s\.?)\b",
    re.IGNORECASE,
)
_UNPAID = re.compile(r"\b(unpaid|no compensation|equity only|commission[- ]only)\b", re.I)

_PREFERRED_MARKERS = (
    "nice to have",
    "nice-to-have",
    "preferred qualifications",
    "preferred skills",
    "bonus points",
    "a plus",
    "pluses",
    "desirable",
    "good to have",
    "what will set you apart",
)

_DOMAIN_HINTS: dict[str, tuple[str, ...]] = {
    "pricing": ("pricing", "markdown", "price optimization", "elasticity", "revenue management"),
    "forecasting": ("forecast", "demand planning", "time series", "inventory planning"),
    "recsys": ("recommendation", "recommender", "personalization", "ranking", "relevance"),
    "nlp": ("natural language", "nlp", "text classification", "entity recognition"),
    "llm_eval": ("llm evaluation", "model evaluation", "benchmark", "eval harness", "rlhf"),
    "agent_eval": ("agent", "agentic", "tool use", "trajectory"),
    "platform": ("ml platform", "platform team", "internal platform", "developer platform"),
    "mlops": ("mlops", "model deployment", "model registry", "ml lifecycle", "ml infrastructure"),
    "infra": ("infrastructure", "kubernetes", "terraform", "reliability", "distributed systems"),
    "vision": (
        "computer vision",
        "image classification",
        "image segmentation",
        "object detection",
        "video understanding",
    ),
    "fraud": ("fraud", "abuse", "risk scoring", "anti-money laundering"),
    "healthcare": ("healthcare", "clinical", "patient", "hipaa", "ehr"),
    "retail": ("retail", "e-commerce", "ecommerce", "merchandising", "catalog"),
    "search": ("search relevance", "information retrieval", "query understanding"),
    "ads": ("advertising", "ad ranking", "bidding", "auction"),
    "finance": ("trading", "portfolio", "credit risk", "underwriting", "capital markets"),
    "supply_chain": ("supply chain", "logistics", "fulfillment", "warehouse"),
    "robotics": ("robot", "autonomy", "motion planning"),
    "speech": ("speech", "asr", "text to speech", "audio"),
    "security": ("threat detection", "malware", "intrusion", "security operations"),
}


# Technology-shaped terms the vocabulary does not know yet. Without this, the
# vocabulary extractor can only ever name skills the vocabulary already has,
# which means the skill gap analytics reads empty forever: the candidate covers
# most of the vocabulary, so nothing is ever missing. These terms feed the
# vocabulary growth queue rather than the score.
_TECH_TERM = re.compile(
    r"\b("
    r"[A-Z][a-zA-Z0-9]*(?:\.[a-z]{2,4})?"
    r"|[A-Z]{2,6}\d?"
    r"|[a-z]+[A-Z][a-zA-Z]+"
    r")\b"
)
# Words that pass the shape test and carry no technology meaning.
_TECH_STOPWORDS: frozenset[str] = frozenset(
    {
        "the",
        "we",
        "you",
        "our",
        "your",
        "this",
        "that",
        "and",
        "or",
        "in",
        "on",
        "at",
        "to",
        "of",
        "for",
        "with",
        "as",
        "is",
        "are",
        "be",
        "will",
        "a",
        "an",
        "experience",
        "years",
        "team",
        "teams",
        "work",
        "working",
        "role",
        "roles",
        "job",
        "position",
        "company",
        "candidate",
        "candidates",
        "requirements",
        "responsibilities",
        "qualifications",
        "preferred",
        "required",
        "plus",
        "bonus",
        "nice",
        "have",
        "strong",
        "ability",
        "skills",
        "knowledge",
        "understanding",
        "familiarity",
        "proficiency",
        "expertise",
        "degree",
        "bachelor",
        "bachelors",
        "master",
        "masters",
        "phd",
        "science",
        "computer",
        "engineering",
        "engineer",
        "engineers",
        "senior",
        "staff",
        "principal",
        "manager",
        "director",
        "us",
        "usa",
        "united",
        "states",
        "remote",
        "hybrid",
        "onsite",
        "full",
        "time",
        "part",
        "new",
        "york",
        "san",
        "francisco",
        "development",
        "production",
        "systems",
        "system",
        "data",
        "software",
        "machine",
        "learning",
        "models",
        "model",
        "what",
        "who",
        "how",
        "please",
        "apply",
        "equal",
        "opportunity",
        "employer",
        "benefits",
        "health",
        "salary",
        "range",
        "base",
        "compensation",
        "equity",
        "about",
        "hiring",
        "looking",
        "join",
        "build",
        "building",
        "design",
        "designing",
        "own",
        "owns",
        "drive",
        "partner",
        "cross",
        "functional",
        "stakeholders",
        "week",
        "weeks",
        "day",
        "days",
        "month",
        "months",
        "year",
        "annual",
        "inference",
        "server",
        "service",
        "services",
        "platform",
        "pipelines",
    }
)
MAX_UNKNOWN_TERMS = 12


def unknown_requirement_terms(text: str, vocabulary: SkillVocabulary) -> list[str]:
    """Technology-shaped terms a description names that the vocabulary lacks.

    Bounded, deduplicated and deliberately conservative. These are not scored.
    They populate the vocabulary growth queue on the dashboard, which is how
    config/skills.yaml is meant to grow, and they are the only way the gap
    analytics says anything at all while the vocabulary extractor is running:
    that extractor can name nothing the vocabulary does not already contain.
    """
    seen: set[str] = set()
    out: list[str] = []
    for match in _TECH_TERM.finditer(text):
        term = match.group(0)
        lowered = term.casefold()
        if lowered in _TECH_STOPWORDS or len(term) < 2 or len(term) > 24:
            continue
        if term.isdigit() or lowered in seen:
            continue
        if vocabulary.canonical(term) is not None:
            continue
        seen.add(lowered)
        out.append(term)
        if len(out) >= MAX_UNKNOWN_TERMS:
            break
    return out


class VocabularyExtractor(ExtractionProvider):
    """Deterministic extraction from the maintained vocabulary.

    Runs only when no model is configured. Everything it produces is stamped
    ``vocabulary`` so it is never mistaken for model output.
    """

    def __init__(self, vocabulary: SkillVocabulary) -> None:
        self.vocabulary = vocabulary

    async def extract(
        self, *, title: str, company: str, location: str, description: str
    ) -> ExtractionOutput:
        del company
        text = description or ""
        required_text, preferred_text = _split_preferred(text)

        required = self.vocabulary.mentioned_in(required_text)
        preferred = [s for s in self.vocabulary.mentioned_in(preferred_text) if s not in required]

        lo, hi = _years(text)
        remote_policy, days = _remote_policy(f"{location} {text}")

        return ExtractionOutput(
            requirements=Requirements(
                min_years_experience=lo,
                max_years_experience=hi,
                required_skills=[self.vocabulary.label(s) for s in required],
                preferred_skills=[self.vocabulary.label(s) for s in preferred],
                required_degree=_degree(text),
                requires_clearance=bool(_CLEARANCE.search(text)),
                requires_citizenship=bool(_CITIZENSHIP.search(text)),
                sponsorship_statement=_sponsorship(text),
                seniority=_seniority(title, text),
                remote_policy=remote_policy,
                onsite_days_per_week=days,
                domain_tags=_domains(f"{title} {text}"),
                tech_stack=[
                    *(self.vocabulary.label(s) for s in required),
                    *unknown_requirement_terms(required_text, self.vocabulary),
                ],
                red_flags=_red_flags(text, required),
            ),
            method=ExtractionMethod.VOCABULARY,
            model=None,
        )


def _split_preferred(text: str) -> tuple[str, str]:
    """Split a description at the first preferred-qualifications marker."""
    lowered = text.casefold()
    positions = [lowered.find(marker) for marker in _PREFERRED_MARKERS]
    valid = [p for p in positions if p > 0]
    if not valid:
        return text, ""
    cut = min(valid)
    return text[:cut], text[cut:]


def _years(text: str) -> tuple[int | None, int | None]:
    """How much experience the posting asks for, and the top of its range.

    The first figure that is actually about experience, not the first figure in
    the text. Postings are full of numbers of years that are not requirements:
    a four year degree, five years of double digit growth, a two year roadmap.
    Reading one of those as the requirement was survivable while the ceiling sat
    at eight years and almost nothing hit it. At four it decides whether a job
    reaches him, so it has to read the right number.

    First rather than lowest, because a posting states its overall requirement
    before it starts listing per-skill ones, and "five years of experience,
    including two with Kubernetes" is a five year job.
    """
    for match in _YEARS_ANY.finditer(text):
        tail = text[match.end() : match.end() + 28]
        if _YEARS_OF_SCHOOL.match(tail):
            continue
        window = text[max(0, match.start() - _YEARS_WINDOW) : match.end() + _YEARS_WINDOW]
        if not _EXPERIENCE_NEARBY.search(window):
            continue
        lo = int(match.group("lo"))
        raw_hi = match.group("hi")
        hi = int(raw_hi) if raw_hi is not None else None
        if hi is not None and hi < lo:
            lo, hi = hi, lo
        if not 0 < lo <= 40:
            continue
        return lo, (hi if hi is not None and hi <= 40 else None)
    return None, None


def _sponsorship(text: str) -> SponsorshipStatement:
    if _NO_SPONSOR.search(text):
        return SponsorshipStatement.WILL_NOT_SPONSOR
    if _WILL_SPONSOR.search(text):
        return SponsorshipStatement.WILL_SPONSOR
    return SponsorshipStatement.UNSPECIFIED


def _seniority(title: str, text: str) -> Seniority:
    from_title = extract_seniority(title)
    if from_title is not Seniority.UNSPECIFIED:
        return from_title
    head = text[:1200].casefold()
    for word, level in (
        ("principal engineer", Seniority.PRINCIPAL),
        ("staff engineer", Seniority.STAFF),
        ("senior engineer", Seniority.SENIOR),
        ("entry level", Seniority.JUNIOR),
        ("new graduate", Seniority.JUNIOR),
    ):
        if word in head:
            return level
    return Seniority.UNSPECIFIED


def _remote_policy(text: str) -> tuple[RemoteType, int | None]:
    days_match = _DAYS_IN_OFFICE.search(text)
    days = int(days_match.group(1)) if days_match else None
    if _HYBRID.search(text):
        return RemoteType.HYBRID, days
    if _REMOTE.search(text):
        return RemoteType.REMOTE, None
    if _ONSITE.search(text):
        return RemoteType.ONSITE, days
    return RemoteType.UNSPECIFIED, days


def _degree(text: str) -> str | None:
    match = _DEGREE.search(text)
    return match.group(0) if match else None


def _domains(text: str) -> list[str]:
    """Domain tags whose cue phrases appear as whole words.

    Matched on word boundaries, not as substrings. "Docker images" is not
    computer vision, and a substring match tags it as such on every posting
    that mentions a container.
    """
    lowered = text.casefold()
    found = [
        tag
        for tag, hints in _DOMAIN_HINTS.items()
        if tag in KNOWN_DOMAIN_TAGS
        and any(re.search(rf"(?<![a-z]){re.escape(h)}(?![a-z])", lowered) for h in hints)
    ]
    return found[:8]


def _red_flags(text: str, required: list[str]) -> list[str]:
    flags: list[str] = []
    if _UNPAID.search(text):
        flags.append("unpaid" if "unpaid" in text.casefold() else "commission_only")
    if len(required) >= 18:
        flags.append("excessive_requirements")
    if len(text.split()) < 80:
        flags.append("ghost_posting_signals")
    return [f for f in flags if f in KNOWN_RED_FLAGS]
