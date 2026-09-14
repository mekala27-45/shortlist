"""Form answers, cover letters, and the questions this system refuses to answer.

Two rules run through everything here. A field with no defensible answer is
reported rather than filled, and a demographic question is answered with a
refusal that no value in a committed file can change.
"""

from shortlist.answers.letter import (
    CoverLetter,
    build_cover_letter,
    letter_invented_sentences,
)
from shortlist.answers.library import AnswerLibrary, ApprovedAnswer, load_library
from shortlist.answers.profile import (
    EEO_FIELDS,
    REFUSAL,
    REFUSAL_TEXT,
    Profile,
    get_profile,
    load_eeo_overrides,
    load_profile,
    today_utc,
)
from shortlist.answers.sheet import (
    Answer,
    AnswerKind,
    AnswerSheet,
    AnswerSource,
    build_answer_sheet,
)

__all__ = [
    "EEO_FIELDS",
    "REFUSAL",
    "REFUSAL_TEXT",
    "Answer",
    "AnswerKind",
    "AnswerLibrary",
    "AnswerSheet",
    "AnswerSource",
    "ApprovedAnswer",
    "CoverLetter",
    "Profile",
    "build_answer_sheet",
    "build_cover_letter",
    "get_profile",
    "letter_invented_sentences",
    "load_eeo_overrides",
    "load_library",
    "load_profile",
    "today_utc",
]
