"""The structural scan an applicant tracking system would fail a resume on.

The renderer is written to produce none of these, which is a promise about the
code. This is a check on the document, which is a different thing: it opens the
finished DOCX and looks for every construct known to break a parser, so a
future change to the renderer that reintroduces one fails a test rather than
silently costing interviews.

The list is the one a technical recruiter would run through by hand: tables
used for layout, text boxes, images, multiple columns, content in headers or
footers, tracked changes, mixed fonts, decorative bullet glyphs, tab stops used
for alignment, and date ranges written in a form a parser cannot split.

A clean scan says so plainly. Inventing a problem to have something to report is
the failure mode of every automated resume checker on the market, and this one
does not do it.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from docx import Document
from docx.oxml.ns import qn

# Bullet glyphs a parser reads as text. The renderer uses the first one; the
# rest are the decorative characters a template or a hand edit tends to bring.
STANDARD_BULLET = "•"
DECORATIVE_BULLETS = frozenset("➢✓✔▪■●→♦★►")

# "March 2023 to July 2024" does not split; "March 2023 - July 2024" does.
_MONTH = (
    r"(?:January|February|March|April|May|June|July|August|September|October|"
    r"November|December|Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)"
)
_DATE_WITH_TO = re.compile(
    rf"{_MONTH}\.? \d{{4}} (?:to|until|through) (?:{_MONTH}\.? \d{{4}}|Present)"
)
# Built from code points so the dash characters never appear in this file,
# which has its own gate against them.
_DASHES = "".join(chr(point) for point in (0x2013, 0x2014))
_DATE_WITH_DASH_CHAR = re.compile(
    rf"{_MONTH}\.? \d{{4}} ?[{_DASHES}] ?(?:{_MONTH}\.? \d{{4}}|Present)"
)


@dataclass(frozen=True, slots=True)
class AtsIssue:
    """One thing a parser would trip on, and what to do about it."""

    kind: str
    detail: str
    fix: str


@dataclass(frozen=True, slots=True)
class AtsScan:
    issues: tuple[AtsIssue, ...] = field(default=())
    fonts: tuple[str, ...] = ()
    paragraphs: int = 0

    @property
    def clean(self) -> bool:
        return not self.issues

    def as_dict(self) -> dict[str, object]:
        return {
            "clean": self.clean,
            "issues": [{"kind": i.kind, "detail": i.detail, "fix": i.fix} for i in self.issues],
            "fonts": list(self.fonts),
            "paragraphs": self.paragraphs,
        }


def scan_docx(path: Path) -> AtsScan:  # noqa: PLR0912 - one branch per known parser hazard
    """Open the document and look for everything on the list."""
    document = Document(str(path))
    body = document.element.body
    issues: list[AtsIssue] = []

    if document.tables:
        issues.append(
            AtsIssue(
                "tables",
                f"{len(document.tables)} table(s) in the body",
                "Replace the table with plain paragraphs in reading order. Parsers walk "
                "tables cell by cell and lose which heading a bullet belonged to.",
            )
        )

    if body.findall(f".//{qn('w:txbxContent')}"):
        issues.append(
            AtsIssue(
                "text_boxes",
                "at least one text box",
                "Move the text into the body. Text box contents are skipped by most parsers.",
            )
        )

    drawings = body.findall(f".//{qn('w:drawing')}") + body.findall(f".//{qn('w:pict')}")
    if drawings:
        issues.append(
            AtsIssue(
                "images",
                f"{len(drawings)} image or drawing element(s)",
                "Remove them. A parser cannot read an image, and a logo or a photo is the "
                "usual way a name or a heading ends up missing.",
            )
        )

    for cols in body.findall(f".//{qn('w:cols')}"):
        num = cols.get(qn("w:num"))
        if num and int(num) > 1:
            issues.append(
                AtsIssue(
                    "columns",
                    f"section with {num} columns",
                    "Use one column. Multi-column text is read straight across the page, "
                    "interleaving the two sides into nonsense.",
                )
            )
            break

    for section in document.sections:
        for label, container in (("header", section.header), ("footer", section.footer)):
            text = " ".join(p.text for p in container.paragraphs).strip()
            if text:
                issues.append(
                    AtsIssue(
                        f"{label}_content",
                        f"{label} contains: {text[:60]!r}",
                        f"Move it into the body. Content in a {label} is dropped by parsers, "
                        "and contact details are the usual casualty.",
                    )
                )

    if body.findall(f".//{qn('w:ins')}") or body.findall(f".//{qn('w:del')}"):
        issues.append(
            AtsIssue(
                "tracked_changes",
                "tracked insertions or deletions present",
                "Accept all changes before saving. A parser reads both the old and the new "
                "text, and a recruiter sees the edits.",
            )
        )

    fonts: set[str] = set()
    paragraphs = 0
    for paragraph in document.paragraphs:
        paragraphs += 1
        text = paragraph.text
        for run in paragraph.runs:
            rpr = run._r.rPr  # noqa: SLF001 - python-docx exposes no public accessor
            if rpr is not None and rpr.rFonts is not None:
                name = rpr.rFonts.get(qn("w:ascii"))
                if name:
                    fonts.add(name)
        if text[:1] in DECORATIVE_BULLETS:
            issues.append(
                AtsIssue(
                    "decorative_bullet",
                    f"paragraph starts with {text[:1]!r}: {text[1:40].strip()!r}",
                    f"Use {STANDARD_BULLET!r} or Word's own list numbering. Decorative glyphs "
                    "are read as the first character of the sentence.",
                )
            )
        if "\t" in text:
            issues.append(
                AtsIssue(
                    "tab_alignment",
                    f"tab character in: {text[:50]!r}",
                    "Remove the tab. Tab stops used to right-align dates come out as a "
                    "run-on line, or split into two entries.",
                )
            )
        if _DATE_WITH_TO.search(text):
            issues.append(
                AtsIssue(
                    "date_range_wording",
                    f"date range with a word between the dates: {text[:60]!r}",
                    "Write the range as 'Month YYYY - Month YYYY' with a hyphen. Parsers "
                    "look for date, separator, date, and 'to' is not a separator they know.",
                )
            )
        if _DATE_WITH_DASH_CHAR.search(text):
            issues.append(
                AtsIssue(
                    "date_range_dash",
                    f"date range with a dash character: {text[:60]!r}",
                    "Use a plain hyphen. En and em dashes are read correctly by most parsers "
                    "and by none of the old ones, and the hyphen is read by all of them.",
                )
            )

    # The document default is a font too, and the one every run without its own
    # falls back to. Count it once, so a body that sets Calibri at the style
    # level and nowhere else reads as one font rather than none.
    style_font = document.styles["Normal"].font.name
    if style_font:
        fonts.add(style_font)
    if len(fonts) > 1:
        issues.append(
            AtsIssue(
                "mixed_fonts",
                f"{len(fonts)} fonts: {', '.join(sorted(fonts))}",
                "Use one font throughout. Mixed fonts are not a parsing failure on their "
                "own, but they are how a pasted-in line from another document gets in, and "
                "those lines are where the other problems live.",
            )
        )

    return AtsScan(issues=tuple(issues), fonts=tuple(sorted(fonts)), paragraphs=paragraphs)
