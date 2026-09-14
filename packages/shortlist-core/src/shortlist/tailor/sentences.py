"""Sentence splitting and text normalization shared by the renderer and the guard.

Both sides of the no-invention check have to agree on what a sentence is, or
the check passes for the wrong reason. The master file is YAML written by hand;
the other side is text pulled back out of a PDF by pdfplumber, which arrives
with different line breaks, occasional ligatures and whatever the font did to
the spaces. Everything funnels through ``normalize_line`` before comparison so
those differences cannot register as invented content.

The splitter is deliberately conservative. It refuses to break on a period that
sits inside a number, a version, an abbreviation or an initialism, because
``$5.5M`` and ``99.9%`` and ``U.S.`` appear all over this particular resume and
a splitter that breaks them turns one true sentence into two fragments that
match nothing.
"""

from __future__ import annotations

import re
import unicodedata

# Abbreviations that end in a period and do not end a sentence.
ABBREVIATIONS: frozenset[str] = frozenset(
    {
        "approx",
        "co",
        "corp",
        "dr",
        "e.g",
        "eg",
        "est",
        "etc",
        "fig",
        "i.e",
        "ie",
        "inc",
        "jr",
        "llc",
        "ltd",
        "mr",
        "mrs",
        "ms",
        "no",
        "ph.d",
        "phd",
        "prof",
        "sr",
        "st",
        "u.s",
        "u.k",
        "vs",
    }
)

_BULLET_GLYPHS = "•‣▪●◦⁃∙*·"
_LEADING_GLYPH = re.compile(rf"^[{re.escape(_BULLET_GLYPHS)}\s\-‐]+")
_WHITESPACE = re.compile(r"\s+")
_SENTENCE_END = re.compile(r"([.!?])([\"')\]]*)(\s+|$)")

_REPLACEMENTS = {
    "\u2018": "'",
    "\u2019": "'",
    "\u201a": "'",
    "\u201c": '"',
    "\u201d": '"',
    "\u2013": "-",
    "\u2014": "-",
    "\u2010": "-",
    "\u2011": "-",
    "\u2212": "-",
    "\u00a0": " ",
    "\u202f": " ",
    "\u2009": " ",
    "\u200b": "",
    "\u00ad": "",
    "\ufb00": "ff",
    "\ufb01": "fi",
    "\ufb02": "fl",
    "\ufb03": "ffi",
    "\ufb04": "ffl",
    "\u2026": "...",
}


def normalize_line(value: str) -> str:
    """One text into the one shape every comparison in this package uses.

    NFKC folds the ligatures and the odd width variants a PDF font can emit,
    the replacement table handles the punctuation that survives NFKC unchanged,
    then whitespace collapses and any leading bullet glyph comes off.
    """
    if not value:
        return ""
    text = unicodedata.normalize("NFKC", value)
    for source, target in _REPLACEMENTS.items():
        text = text.replace(source, target)
    text = _WHITESPACE.sub(" ", text)
    text = _LEADING_GLYPH.sub("", text)
    return text.strip()


def _ends_abbreviation(chunk: str) -> bool:
    tail = chunk.rstrip()
    if not tail.endswith("."):
        return False
    word = tail[:-1].split()[-1].casefold() if tail[:-1].split() else ""
    if word in ABBREVIATIONS:
        return True
    # A single letter before the period is an initial: "J. Smith".
    if len(word) == 1 and word.isalpha():
        return True
    # A dotted initialism, "M.S." or "U.S.A.", reads as one token.
    return bool(re.fullmatch(r"(?:[a-z]\.)+[a-z]", word))


def split_sentences(value: str) -> tuple[str, ...]:
    """Split normalized prose into sentences, keeping the terminator.

    Numbers keep their periods because the regex only considers a terminator
    followed by whitespace or end of string, and ``4.6%`` has no space after
    its period. Abbreviations are handled by lookback rather than by lookahead,
    since a sentence can legitimately start with a lowercase word after a
    quoted fragment.
    """
    text = normalize_line(value)
    if not text:
        return ()

    out: list[str] = []
    start = 0
    for match in _SENTENCE_END.finditer(text):
        end = match.end(2)
        candidate = text[start:end]
        if _ends_abbreviation(candidate):
            continue
        cleaned = candidate.strip()
        if cleaned:
            out.append(cleaned)
        start = match.end()
    remainder = text[start:].strip()
    if remainder:
        out.append(remainder)
    return tuple(out)


_TRAILING_TERMINATOR = re.compile(r"[.!?][\"')\]]*$")


def sentence_key(value: str) -> str:
    """Comparison key for a sentence: normalized, casefolded, terminator dropped.

    Case is folded because a renderer that small-caps a heading would otherwise
    read as invented text, and the terminator is dropped because a sentence at
    the end of a paragraph sometimes loses it in extraction.

    Only a real terminator comes off, along with any quote or bracket that
    closes after it. A bare closing bracket stays: a skills line ending in
    "time-series forecasting (ARIMA, Prophet)" is not a sentence and stripping
    its parenthesis made it stop matching the line it came from, which read
    downstream as the renderer having invented the skills section.
    """
    text = _TRAILING_TERMINATOR.sub("", normalize_line(value).rstrip())
    return " ".join(text.casefold().split())


def sentence_keys(values: object) -> frozenset[str]:
    if isinstance(values, str):
        return frozenset(sentence_key(s) for s in split_sentences(values) if sentence_key(s))
    if isinstance(values, (list, tuple, set, frozenset)):
        out: set[str] = set()
        for item in values:
            out |= sentence_keys(item)
        return frozenset(out)
    return frozenset()
