"""Description text handling.

Sources send HTML, HTML-escaped HTML, markdown and plain text, sometimes two of
those in one payload. Everything is reduced to plain text once, here, so that
the description hash is stable across a source reformatting its markup and the
extractor never sees a wall of tags.
"""

from __future__ import annotations

import html
import re

from bs4 import BeautifulSoup

_WS_RUN = re.compile(r"[ \t ]+")
_BLANK_RUN = re.compile(r"\n{3,}")
_BULLET_FIX = re.compile(r"^[\s]*[•●▪·\*\-\u2013]\s*", re.MULTILINE)

# Blocks that carry no job information and inflate every hash and every token
# count. Removed before text extraction.
_DROP_TAGS = ("script", "style", "noscript", "svg", "iframe", "head")


def html_to_text(raw: str) -> str:
    """Plain text from whatever markup a source sent.

    Handles the double-escaped case (``&lt;p&gt;``) that Greenhouse and several
    aggregators produce, by unescaping first and checking whether tags appeared.
    """
    if not raw:
        return ""
    text = raw
    unescaped = html.unescape(text)
    if "<" in unescaped and ">" in unescaped:
        text = unescaped

    if "<" not in text:
        return normalize_whitespace(html.unescape(text))

    soup = BeautifulSoup(text, "lxml")
    for tag in soup(_DROP_TAGS):
        tag.decompose()
    for br in soup.find_all("br"):
        br.replace_with("\n")
    for li in soup.find_all("li"):
        li.insert_before("\n- ")
    for block in soup.find_all(["p", "div", "h1", "h2", "h3", "h4", "h5", "h6", "tr"]):
        block.insert_after("\n")

    return normalize_whitespace(soup.get_text(separator=" "))


def normalize_whitespace(text: str) -> str:
    """Collapse runs of spaces, normalize bullets, cap blank lines at one."""
    value = text.replace("\r\n", "\n").replace("\r", "\n")
    value = _WS_RUN.sub(" ", value)
    value = _BULLET_FIX.sub("- ", value)
    value = "\n".join(line.strip() for line in value.split("\n"))
    value = _BLANK_RUN.sub("\n\n", value)
    return value.strip()


def to_plain_text(raw: str, *, is_html: bool | None = None) -> str:
    """Entry point used by the normalizer."""
    if not raw:
        return ""
    if is_html is False and "<" not in raw and "&lt;" not in raw:
        return normalize_whitespace(html.unescape(raw))
    return html_to_text(raw)


def word_shingles(text: str, size: int = 5) -> set[str]:
    """Word n-gram shingles, used for near-duplicate description comparison."""
    words = re.findall(r"[a-z0-9]+", text.casefold())
    if len(words) < size:
        return {" ".join(words)} if words else set()
    return {" ".join(words[i : i + size]) for i in range(len(words) - size + 1)}


def jaccard(left: set[str], right: set[str]) -> float:
    """Jaccard similarity. Returns 0.0 when either side is empty."""
    if not left or not right:
        return 0.0
    intersection = len(left & right)
    union = len(left) + len(right) - intersection
    return intersection / union if union else 0.0


def containment(left: set[str], right: set[str]) -> float:
    """How much of the smaller document appears in the larger one.

    The right measure for "is this a copy of part of that", which is what a
    staffing repost is. An agency takes the employer's responsibilities and
    requirements and drops the company boilerplate and the benefits, so the
    repost is close to a strict subset of the original.

    Jaccard punishes that shape badly: a perfect subset half the length of its
    source scores 0.5 no matter how exactly it was copied, and the score falls
    further every time the employer adds a paragraph. Containment is stable
    under exactly the edit a repost makes.
    """
    if not left or not right:
        return 0.0
    return len(left & right) / min(len(left), len(right))


def truncate_words(text: str, limit: int) -> str:
    words = text.split()
    if len(words) <= limit:
        return text
    return " ".join(words[:limit]) + " ..."
