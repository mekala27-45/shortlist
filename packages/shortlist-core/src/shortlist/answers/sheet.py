"""The per job answer sheet, and the matcher that maps a form question to it.

The rule this module is built around: never guess at a field. A blank the user
fills in himself costs thirty seconds. A wrong answer to "how many years of
Kubernetes do you have" sits on a document carrying a personal attestation, and
it is the kind of error nobody catches until it matters. So every answer carries
a confidence and a source, anything below the threshold comes back as needing
attention instead of a value, and the fill driver in Phase 3 leaves those fields
alone and outlines them.

Demographic questions are handled before anything else and never by the fuzzy
matcher. They are detected by an explicit keyword list, answered with the
refusal, and the only way to change that is the gitignored override file. Over
detection here is the safe direction: a question wrongly treated as demographic
gets left for the user, which is the same outcome as any other unmatched field.
"""

from __future__ import annotations

import datetime as dt
import re
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

from rapidfuzz import fuzz

from shortlist.answers.profile import REFUSAL_TEXT, Compensation, Profile, today_utc
from shortlist.extract.vocabulary import SkillVocabulary
from shortlist.schema.canonical import JobPosting
from shortlist.tailor.master import MasterResume

# Below this the matcher refuses rather than picks. Tuned so that a question it
# has a pattern for matches, and a question it does not have a pattern for is
# left alone. When in doubt this number should go up, not down.
MATCH_THRESHOLD = 82.0
YEARS_MATCH_THRESHOLD = 70.0
# A pattern shorter than this is a form label rather than a question, and it is
# matched against the whole question instead of against any substring of it.
# Without that split, "state" scores a perfect partial match inside "are you
# legally authorized to work in the United States", and the answer sheet fills
# a work authorization box with "NJ". Substring similarity on short strings is
# the single most dangerous thing in a matcher like this.
SHORT_PATTERN_CHARS = 14
# A form label of one or two words is matched whole against whole, whatever the
# pattern's length. Token overlap scores a perfect 100 for a one word question
# against any pattern containing that word, which is how the bare label "State"
# came to match "are you legally authorized to work in the United States".
SHORT_QUESTION_TOKENS = 2
# Two different fields scoring within this of each other is an ambiguous
# question, and an ambiguous question is left for the user. "What is your email
# address" reads as both an email field and an address field; a matcher that
# picks one of those confidently is a matcher that will eventually put a street
# address in a work authorization box.
AMBIGUITY_MARGIN = 3.0


class AnswerKind(StrEnum):
    TEXT = "text"
    LONG_TEXT = "long_text"
    EMAIL = "email"
    PHONE = "phone"
    URL = "url"
    BOOLEAN = "boolean"
    NUMBER = "number"
    CHOICE = "choice"
    DATE = "date"
    REFUSAL = "refusal"


class AnswerSource(StrEnum):
    PROFILE = "profile"
    MASTER_RESUME = "master_resume"
    DERIVED = "derived"
    POSTING = "posting"
    EEO_LOCK = "eeo_lock"
    EEO_OVERRIDE = "eeo_override"
    APPROVED_LIBRARY = "approved_library"


@dataclass(frozen=True, slots=True)
class Answer:
    key: str
    label: str
    value: str | None
    kind: AnswerKind
    source: AnswerSource
    confidence: float = 1.0
    note: str = ""

    @property
    def needs_attention(self) -> bool:
        return self.value is None

    def as_dict(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "label": self.label,
            "value": self.value,
            "kind": self.kind.value,
            "source": self.source.value,
            "confidence": round(self.confidence, 3),
            "note": self.note,
            "needs_attention": self.needs_attention,
        }


# Canonical field key to the phrasings a form uses for it. Written out rather
# than inferred: a form question is short, ambiguous and written by someone in a
# hurry, and a matcher that generalizes is a matcher that fills the wrong box.
FIELD_PATTERNS: dict[str, tuple[str, ...]] = {
    "legal_name": (
        "full name",
        "legal name",
        "full legal name",
        "your full legal name",
        "candidate name",
    ),
    "first_name": ("first name", "given name", "forename", "what is your first name"),
    "last_name": ("last name", "family name", "surname", "what is your last name"),
    "preferred_name": ("preferred name", "what should we call you", "nickname"),
    "email": ("email", "e-mail", "email address", "what is your email address", "contact email"),
    "phone": ("phone", "phone number", "mobile", "telephone", "contact number"),
    "address_line1": ("address", "street address", "address line 1", "mailing address"),
    "city": ("city", "city of residence", "what city do you live in", "current city"),
    "state": ("state", "province", "state or province", "state of residence"),
    "postal_code": ("zip", "zip code", "postal code", "postcode", "what is your zip code"),
    "country": ("country", "country of residence", "what country do you live in"),
    "linkedin": ("linkedin", "linkedin profile", "linkedin url", "linkedin profile url"),
    "github": ("github", "github profile", "github url", "github profile url"),
    "portfolio": (
        "portfolio",
        "personal website",
        "website",
        "portfolio url",
        "personal website or portfolio",
    ),
    "authorized_to_work_us": (
        "are you legally authorized to work in the united states",
        "are you authorized to work in the us",
        "work authorization",
        "legally authorized to work",
        "eligible to work in the united states",
    ),
    "requires_sponsorship_now": (
        "do you require sponsorship",
        "will you require visa sponsorship",
        "do you need sponsorship to work",
        "require immigration sponsorship",
    ),
    "requires_sponsorship_future": (
        "will you now or in the future require sponsorship",
        "now or in the future require visa sponsorship",
        "future sponsorship",
    ),
    "visa_status_disclosure": ("visa status", "immigration status", "work status"),
    "willing_to_relocate": (
        "are you willing to relocate",
        "relocation",
        "open to relocating",
        "would you be willing to relocate",
    ),
    "preferred_locations": ("preferred location", "location preference", "where would you work"),
    "remote_preference": ("remote preference", "work preference", "onsite hybrid or remote"),
    "earliest_start_date": (
        "earliest start date",
        "when can you start",
        "available start date",
        "start date",
        "availability",
    ),
    "notice_period_weeks": (
        "notice period",
        "how much notice",
        "notice required",
        "what is your notice period",
        "how much notice do you need to give",
    ),
    "salary_expectation": (
        "salary expectation",
        "expected salary",
        "desired salary",
        "compensation expectation",
        "desired compensation",
        "base salary expectation",
        "what are your salary requirements",
    ),
    "highest_degree": ("highest degree", "level of education", "education level", "degree"),
    "field_of_study": ("field of study", "major", "area of study", "discipline"),
    "institution": ("school", "university", "institution", "college attended"),
    "graduation_date": ("graduation date", "when did you graduate", "expected graduation"),
    "referral_source": (
        "how did you hear about",
        "where did you hear about us",
        "referral source",
        "how did you find this role",
    ),
    "years_total_experience": (
        "years of professional experience",
        "total years of experience",
        "how many years of experience do you have",
        "years of relevant experience",
    ),
}

# Matched before anything else, and never by similarity. Any question carrying
# one of these is a demographic question.
EEO_MARKERS: dict[str, tuple[str, ...]] = {
    "gender": ("gender", "sex", "gender identity", "pronouns"),
    "race_ethnicity": (
        "race",
        "ethnicity",
        "ethnic",
        "hispanic",
        "latino",
        "racial",
        "two or more races",
    ),
    "veteran_status": ("veteran", "protected veteran", "military service", "armed forces"),
    "disability_status": ("disability", "disabled", "voluntary self-identification of disability"),
}
_EEO_CONTEXT = ("self-identif", "self identif", "voluntary", "eeo", "equal employment", "ofccp")

_YEARS_QUESTION = re.compile(
    r"(how many years|\byears?\b.*\bexperience\b|\bexperience\b.*\byears?\b"
    r"|year[s]? do you have)",
    re.I,
)
_WORD = re.compile(r"[a-z0-9+#.]+")
_PLURAL = re.compile(r"(?<=[a-z]{3})s\b")

# Questions that two fields both describe well, resolved by an explicit rule
# rather than by similarity. Each of these is a real form question whose meaning
# turns on one phrase, and a fuzzy matcher has no way to know which phrase.
DISAMBIGUATION: tuple[tuple[re.Pattern[str], str], ...] = (
    (
        re.compile(
            r"(now or in the (?:foreseeable )?future|in the future).*sponsor|sponsor.*in the future"
        ),
        "requires_sponsorship_future",
    ),
    (re.compile(r"\bcurrent(ly)?\b.*\bemployer\b"), ""),
)


def _normalize(question: str) -> str:
    return " ".join(str(question or "").casefold().split()).strip(" ?:*")


def _stem(text: str) -> str:
    """Fold a trailing plural so "salary expectations" matches "salary expectation".

    Crude on purpose. A real stemmer would also fold "requires" to "require",
    which is the difference between two of the sponsorship questions, and those
    two need to stay apart more than they need to match loosely.
    """
    return _PLURAL.sub("", text)


@dataclass(frozen=True, slots=True)
class MatchResult:
    answer: Answer | None
    score: float
    reason: str


@dataclass(slots=True)
class AnswerSheet:
    """Everything known for one application, plus the questions it cannot answer."""

    posting_id: str
    company: str
    title: str
    answers: dict[str, Answer] = field(default_factory=dict)
    vocabulary: SkillVocabulary | None = None
    profile: Profile | None = None
    master: MasterResume | None = None
    today: dt.date = field(default_factory=today_utc)

    def get(self, key: str) -> Answer | None:
        return self.answers.get(key)

    @property
    def needs_attention(self) -> tuple[Answer, ...]:
        return tuple(a for a in self.answers.values() if a.needs_attention)

    @property
    def complete(self) -> bool:
        return not self.needs_attention

    def as_dict(self) -> dict[str, Any]:
        return {
            "posting_id": self.posting_id,
            "company": self.company,
            "title": self.title,
            "answers": [a.as_dict() for a in self.answers.values()],
            "needs_attention": [a.key for a in self.needs_attention],
        }

    # --- matching ---------------------------------------------------------

    def match(self, question: str) -> MatchResult:
        """Map one form question to an answer, or refuse.

        Order matters. Demographic questions are caught first so no amount of
        similarity to another field can route one to a real answer. Years of
        experience questions are next, because they are generated per skill and
        cannot be enumerated. Everything else goes through the pattern table.
        """
        text = _normalize(question)
        if not text:
            return MatchResult(None, 0.0, "empty question")

        eeo = self._match_eeo(text)
        if eeo is not None:
            return eeo

        years = self._match_years(text)
        if years is not None:
            return years

        explicit = self._match_explicit_rule(text)
        if explicit is not None:
            return explicit

        return self._match_patterns(text)

    def _match_explicit_rule(self, text: str) -> MatchResult | None:
        for pattern, key in DISAMBIGUATION:
            if not pattern.search(text):
                continue
            if not key:
                return MatchResult(
                    None, 100.0, "recognised as a question this system does not answer"
                )
            answer = self.answers.get(key)
            reason = f"resolved to {key} by an explicit rule rather than by similarity"
            return MatchResult(answer, 100.0, reason)
        return None

    def _match_patterns(self, text: str) -> MatchResult:
        """The general case: closest field in the pattern table, or a refusal."""
        stemmed = _stem(text)
        scored: dict[str, tuple[float, int]] = {}
        for key, patterns in FIELD_PATTERNS.items():
            best = max(
                ((_pattern_score(stemmed, _stem(p)), len(p)) for p in patterns), default=(0.0, 0)
            )
            scored[key] = best

        ranked = sorted(scored.items(), key=lambda kv: (-kv[1][0], -kv[1][1], kv[0]))
        best_key, (best_score, _) = ranked[0]

        if best_score < MATCH_THRESHOLD:
            return MatchResult(
                None,
                best_score,
                f"no field matched above {MATCH_THRESHOLD:.0f} (best was {best_key or 'nothing'} "
                f"at {best_score:.0f}); leaving it for you rather than guessing",
            )

        runner_up = ranked[1] if len(ranked) > 1 else None
        if runner_up is not None and best_score - runner_up[1][0] < AMBIGUITY_MARGIN:
            return MatchResult(
                None,
                best_score,
                f"ambiguous: {best_key} at {best_score:.0f} and {runner_up[0]} at "
                f"{runner_up[1][0]:.0f} are too close to call, so it is left for you",
            )

        answer = self.answers.get(best_key)
        if answer is None:
            return MatchResult(None, best_score, f"matched {best_key} but the profile has no value")
        return MatchResult(answer, best_score, f"matched {best_key} at {best_score:.0f}")

    def _match_eeo(self, text: str) -> MatchResult | None:
        for key, markers in EEO_MARKERS.items():
            if not any(_contains_word(text, marker) for marker in markers):
                continue
            answer = self.answers.get(f"eeo_{key}")
            if answer is not None:
                return MatchResult(
                    answer, 100.0, f"demographic question, answered {answer.value!r}"
                )
            return MatchResult(None, 100.0, "demographic question with no configured answer")
        if any(marker in text for marker in _EEO_CONTEXT):
            return MatchResult(
                None,
                100.0,
                "reads as a voluntary self identification question; left unanswered",
            )
        return None

    def _match_total_years(self, text: str) -> MatchResult:
        """A years question that names no skill is asking about the career."""
        total = self.answers.get("years_total_experience")
        close_enough = fuzz.partial_ratio(text, "years of experience") >= YEARS_MATCH_THRESHOLD
        if total is not None and close_enough:
            return MatchResult(total, 90.0, "years of experience overall")
        return MatchResult(None, 50.0, "a years question naming no skill this system knows")

    def _match_years(self, text: str) -> MatchResult | None:
        if not _YEARS_QUESTION.search(text):
            return None
        if self.vocabulary is None or self.profile is None or self.master is None:
            return None

        mentioned = self.vocabulary.mentioned_in(text)
        if not mentioned:
            return self._match_total_years(text)
        if len(mentioned) > 1:
            return MatchResult(
                None,
                60.0,
                f"the question names several skills ({', '.join(mentioned)}), so which number it "
                f"wants is ambiguous",
            )

        skill = mentioned[0]
        years = self.profile.years_for(skill, self.master, self.today)
        if years is None:
            return MatchResult(
                None,
                80.0,
                f"no experience_years entry for {skill!r} in config/profile.yaml, so there is no "
                f"number this system is entitled to put in that box",
            )
        label = self.vocabulary.label(skill)
        return MatchResult(
            Answer(
                key=f"years_{skill}",
                label=f"Years of {label}",
                value=str(years),
                kind=AnswerKind.NUMBER,
                source=AnswerSource.DERIVED,
                note=f"computed from the role dates in the master resume for {skill}",
            ),
            95.0,
            f"years of {skill}",
        )


def _pattern_score(text: str, pattern: str) -> float:
    """How well one question matches one pattern.

    Deliberately no substring similarity. ``partial_ratio`` scores a perfect 100
    whenever the pattern appears anywhere inside the question, which made
    "address" match "what is your email address" and "state" match "authorized
    to work in the United States". Token overlap for phrases and whole string
    similarity for short labels both degrade the way a person would expect.
    """
    whole_against_whole = (
        len(pattern) < SHORT_PATTERN_CHARS or len(text.split()) <= SHORT_QUESTION_TOKENS
    )
    if whole_against_whole:
        return float(max(fuzz.ratio(text, pattern), fuzz.token_sort_ratio(text, pattern)))
    return float(fuzz.token_set_ratio(text, pattern))


def _contains_word(text: str, marker: str) -> bool:
    if " " in marker:
        return marker in text
    return bool(re.search(rf"(?<![a-z]){re.escape(marker)}", text))


def _yes_no(value: bool | None) -> str | None:
    if value is None:
        return None
    return "Yes" if value else "No"


def build_answer_sheet(
    posting: JobPosting,
    profile: Profile,
    master: MasterResume,
    vocabulary: SkillVocabulary,
    *,
    eeo_overrides: dict[str, str] | None = None,
    today: dt.date | None = None,
) -> AnswerSheet:
    """Every answer for one application, including the ones that are missing."""
    when = today or today_utc()
    overrides = eeo_overrides or {}
    sheet = AnswerSheet(
        posting_id=str(posting.id),
        company=posting.company_raw or posting.company,
        title=posting.title,
        vocabulary=vocabulary,
        profile=profile,
        master=master,
        today=when,
    )

    def add(
        key: str,
        label: str,
        value: str | None,
        kind: AnswerKind,
        *,
        source: AnswerSource = AnswerSource.PROFILE,
        note: str = "",
    ) -> None:
        sheet.answers[key] = Answer(key, label, value, kind, source, note=note)

    personal = profile.personal
    name_parts = personal.legal_name.split()
    add("legal_name", "Full legal name", personal.legal_name, AnswerKind.TEXT)
    add("first_name", "First name", name_parts[0] if name_parts else None, AnswerKind.TEXT)
    add(
        "last_name",
        "Last name",
        " ".join(name_parts[1:]) if len(name_parts) > 1 else None,
        AnswerKind.TEXT,
    )
    add("preferred_name", "Preferred name", personal.preferred_name, AnswerKind.TEXT)
    add("email", "Email", personal.email, AnswerKind.EMAIL)
    add("phone", "Phone", personal.phone, AnswerKind.PHONE)
    add(
        "address_line1",
        "Street address",
        personal.address_line1,
        AnswerKind.TEXT,
        note="not set in config/profile.yaml" if not personal.address_line1 else "",
    )
    add("city", "City", personal.city, AnswerKind.TEXT)
    add("state", "State", personal.state, AnswerKind.TEXT)
    add(
        "postal_code",
        "Postal code",
        personal.postal_code,
        AnswerKind.TEXT,
        note="not set in config/profile.yaml" if not personal.postal_code else "",
    )
    add("country", "Country", personal.country, AnswerKind.TEXT)

    add("linkedin", "LinkedIn", _https(profile.links.linkedin), AnswerKind.URL)
    add("github", "GitHub", _https(profile.links.github), AnswerKind.URL)
    add("portfolio", "Portfolio", _https(profile.links.portfolio), AnswerKind.URL)

    authorization = profile.authorization
    add(
        "authorized_to_work_us",
        "Authorized to work in the US",
        _yes_no(authorization.authorized_to_work_us),
        AnswerKind.BOOLEAN,
    )
    add(
        "requires_sponsorship_now",
        "Requires sponsorship now",
        _yes_no(authorization.requires_sponsorship_now),
        AnswerKind.BOOLEAN,
    )
    add(
        "requires_sponsorship_future",
        "Requires sponsorship now or in the future",
        _yes_no(authorization.requires_sponsorship_future),
        AnswerKind.BOOLEAN,
        note=(
            "deliberately unset in config/profile.yaml. Decide how you want to answer this one "
            "and write it there; it is not a field to leave to a default."
            if authorization.requires_sponsorship_future is None
            else ""
        ),
    )
    add(
        "visa_status_disclosure",
        "Work status",
        authorization.visa_status_disclosure,
        AnswerKind.TEXT,
    )

    preferences = profile.preferences
    add(
        "willing_to_relocate",
        "Willing to relocate",
        _yes_no(preferences.willing_to_relocate),
        AnswerKind.BOOLEAN,
    )
    add(
        "preferred_locations",
        "Preferred locations",
        ", ".join(preferences.preferred_locations),
        AnswerKind.TEXT,
    )
    add("remote_preference", "Work preference", preferences.remote_preference, AnswerKind.CHOICE)
    add(
        "earliest_start_date",
        "Earliest start date",
        preferences.earliest_start_date,
        AnswerKind.TEXT,
    )
    add(
        "notice_period_weeks",
        "Notice period, weeks",
        str(preferences.notice_period_weeks),
        AnswerKind.NUMBER,
    )

    compensation = profile.compensation
    add(
        "salary_expectation",
        "Salary expectation",
        _salary_answer(compensation),
        AnswerKind.TEXT,
        note=(
            ""
            if compensation.is_set
            else (
                "no range set in config/profile.yaml, so this defers. A form that makes the "
                "number mandatory will stop here."
            )
        ),
    )

    education = profile.education
    add("highest_degree", "Highest degree", education.highest_degree, AnswerKind.CHOICE)
    add("field_of_study", "Field of study", education.field, AnswerKind.TEXT)
    add("institution", "Institution", education.institution, AnswerKind.TEXT)
    add(
        "graduation_date",
        "Graduation date",
        _spell(education.graduation_date),
        AnswerKind.DATE,
    )
    add("referral_source", "How did you hear about us", profile.referral_source, AnswerKind.TEXT)

    total = _total_years(master, when)
    add(
        "years_total_experience",
        "Years of professional experience",
        str(total) if total else None,
        AnswerKind.NUMBER,
        source=AnswerSource.DERIVED,
        note="earliest role start in the master resume to today",
    )

    for eeo_key in ("gender", "race_ethnicity", "veteran_status", "disability_status"):
        override = overrides.get(eeo_key)
        sheet.answers[f"eeo_{eeo_key}"] = Answer(
            key=f"eeo_{eeo_key}",
            label=eeo_key.replace("_", " ").title(),
            value=override or REFUSAL_TEXT,
            kind=AnswerKind.CHOICE if override else AnswerKind.REFUSAL,
            source=AnswerSource.EEO_OVERRIDE if override else AnswerSource.EEO_LOCK,
            note=(
                "answered from config/eeo_override.yaml"
                if override
                else "voluntary self identification; declined by default"
            ),
        )

    return sheet


def _https(value: str) -> str:
    return value if value.startswith("http") else f"https://{value}"


def _spell(value: str) -> str:
    year, month = value.split("-")
    return f"{dt.date(int(year), int(month), 1):%B %Y}"


def _salary_answer(compensation: Compensation) -> str | None:
    """What goes in a salary box, or nothing.

    With no range configured the answer is the deferral text, which is a real
    answer to an optional field and not to a mandatory one. A form that insists
    on a number gets nothing here and the field is flagged, because the number
    is a decision the user has not made yet and this system does not make it for
    him.
    """
    if compensation.disclosure_policy == "always_defer":
        return compensation.deferral_text
    range_text = compensation.range_text()
    if range_text is not None:
        return range_text
    return compensation.deferral_text if compensation.target_base is None else None


def _total_years(master: MasterResume, today: dt.date) -> int:
    starts = [role.start for role in master.experience]
    if not starts:
        return 0
    earliest = min(starts)
    year, month = (int(part) for part in earliest.split("-"))
    months = (today.year - year) * 12 + (today.month - month)
    return max(1, round(months / 12))
