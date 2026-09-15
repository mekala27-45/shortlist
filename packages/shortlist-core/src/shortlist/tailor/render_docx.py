"""DOCX rendering, under rules written for machines that read badly.

An applicant tracking system parses a resume by walking the document body in
order and guessing at structure from formatting. Everything that helps a human
skim and hurts that guess is banned here: no tables holding layout, no text
boxes, no images, no content in headers or footers, no column breaks, no
decorative glyphs standing in for bullets. What is left is a single stream of
paragraphs in reading order, which is the only shape every parser handles.

Two details that look cosmetic and are not. Hyphenation is switched off, because
a word broken across a line break comes back out of the PDF with a hyphen in it
and no longer matches the master file, which would fail the no-invention check
for a formatting reason. And the font is Calibri, which Word has natively and
LibreOffice substitutes with the metric-compatible Carlito, so the page count is
the same whether the PDF is produced here or on the user's machine.

Every paragraph written is recorded in a ``RenderManifest`` with where its text
came from. That manifest is the first of the two independent checks that the
renderer did not invent anything; reading the text back out of the finished PDF
is the second.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

from docx import Document
from docx.enum.section import WD_SECTION_START
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml.ns import qn
from docx.shared import Inches, Pt, RGBColor

from shortlist.tailor.select import RoleSelection, Selection

if TYPE_CHECKING:  # pragma: no cover - typing only
    from docx.document import Document as DocxDocument
    from docx.text.paragraph import Paragraph

BULLET_GLYPH = "•"
BODY_FONT = "Calibri"
BODY_SIZE_PT = 10.0
NAME_SIZE_PT = 20.0
SUBTITLE_SIZE_PT = 10.5
HEADING_SIZE_PT = 11.0
INK = RGBColor(0x11, 0x11, 0x11)

SUMMARY_HEADING = "PROFESSIONAL SUMMARY"
SKILLS_HEADING = "TECHNICAL SKILLS"
EXPERIENCE_HEADING = "PROFESSIONAL EXPERIENCE"
PROJECTS_HEADING = "SELECTED PROJECTS"
EDUCATION_HEADING = "EDUCATION"

# The complete set of strings the renderer may write that did not come from the
# master resume. Adding one means editing this constant, which means the change
# shows up in a diff and in the no-invention test rather than slipping in as a
# formatting tweak.
TEMPLATE_STRINGS: frozenset[str] = frozenset(
    {SUMMARY_HEADING, SKILLS_HEADING, EXPERIENCE_HEADING, PROJECTS_HEADING, EDUCATION_HEADING}
)

ProvenanceKind = Literal[
    "template", "identity", "summary", "bullet", "role_header", "clients", "skills", "education"
]


@dataclass(frozen=True, slots=True)
class RenderedLine:
    kind: ProvenanceKind
    text: str
    source: str


@dataclass(frozen=True, slots=True)
class RenderManifest:
    """Every paragraph written, and where its text came from.

    Checked before the PDF is even produced. A renderer that starts composing
    its own sentences fails here first, with the offending line named.
    """

    lines: tuple[RenderedLine, ...]

    def of_kind(self, *kinds: str) -> tuple[RenderedLine, ...]:
        return tuple(line for line in self.lines if line.kind in kinds)

    @property
    def prose(self) -> tuple[RenderedLine, ...]:
        return self.of_kind("summary", "bullet")

    @property
    def template_text(self) -> frozenset[str]:
        return frozenset(line.text for line in self.lines if line.kind == "template")

    @property
    def bullet_order(self) -> tuple[str, ...]:
        return tuple(line.source for line in self.lines if line.kind == "bullet")


def _no_hyphenation(document: DocxDocument) -> None:
    settings = document.settings.element
    for tag, value in (("w:autoHyphenation", "0"), ("w:doNotHyphenateCaps", "1")):
        element = settings.makeelement(qn(tag), {qn("w:val"): value})
        settings.append(element)


def _configure(document: DocxDocument) -> None:
    style = document.styles["Normal"]
    style.font.name = BODY_FONT
    style.font.size = Pt(BODY_SIZE_PT)
    style.font.color.rgb = INK
    rpr = style.element.get_or_add_rPr()
    rfonts = rpr.get_or_add_rFonts()
    for attribute in ("w:ascii", "w:hAnsi", "w:cs", "w:eastAsia"):
        rfonts.set(qn(attribute), BODY_FONT)
    paragraph_format = style.paragraph_format
    paragraph_format.space_before = Pt(0)
    paragraph_format.space_after = Pt(0)
    paragraph_format.line_spacing = 1.0

    section = document.sections[0]
    section.start_type = WD_SECTION_START.NEW_PAGE
    section.page_width = Inches(8.5)
    section.page_height = Inches(11)
    section.top_margin = Inches(0.45)
    section.bottom_margin = Inches(0.45)
    section.left_margin = Inches(0.6)
    section.right_margin = Inches(0.6)
    # Headers and footers exist in every docx. They stay empty: a parser that
    # reads them puts the contents at the top of its text stream, ahead of the
    # name, and some of them then treat that line as the candidate's name.
    section.header.is_linked_to_previous = False
    section.footer.is_linked_to_previous = False
    for container in (section.header, section.footer):
        for paragraph in container.paragraphs:
            paragraph.text = ""
    _no_hyphenation(document)


def _rule_below(paragraph: Paragraph) -> None:
    """A hairline under a section heading.

    A paragraph border, not a drawing. Parsers ignore it; humans use it to find
    the sections, and a human reads this document too.
    """
    ppr = paragraph._p.get_or_add_pPr()  # noqa: SLF001 - python-docx exposes no public API
    borders = ppr.makeelement(qn("w:pBdr"), {})
    bottom = borders.makeelement(
        qn("w:bottom"),
        {
            qn("w:val"): "single",
            qn("w:sz"): "6",
            qn("w:space"): "1",
            qn("w:color"): "9A9A9A",
        },
    )
    borders.append(bottom)
    ppr.append(borders)


class ResumeRenderer:
    """Turns a ``Selection`` into a DOCX plus the manifest of what it wrote."""

    def __init__(self, selection: Selection, identity_lines: dict[str, str]) -> None:
        self.selection = selection
        self.identity = identity_lines
        self._lines: list[RenderedLine] = []

    def render(self, path: Path) -> RenderManifest:
        document = Document()
        _configure(document)

        self._header(document)
        self._section(document, SUMMARY_HEADING)
        self._paragraph(
            document,
            self.selection.summary.text,
            kind="summary",
            source=f"summary_variants[{self.selection.summary.variant_id}]",
            space_after=5,
        )

        self._section(document, SKILLS_HEADING)
        for group in self.selection.skills:
            self._skill_line(document, group.name, group.items)

        self._section(document, EXPERIENCE_HEADING)
        for role in self.selection.positions:
            self._entry(document, role)

        # Only when there is something to put under it. An empty heading reads as
        # a section the writer meant to fill in and forgot.
        projects = self.selection.projects
        if projects:
            self._section(document, PROJECTS_HEADING)
            for project in projects:
                self._entry(document, project)

        self._section(document, EDUCATION_HEADING)
        for index, line in enumerate(self.identity["education"].split("\n")):
            if line.strip():
                self._paragraph(
                    document,
                    line.strip(),
                    kind="education",
                    source=f"education[{index}]",
                    space_after=1,
                )

        path.parent.mkdir(parents=True, exist_ok=True)
        document.save(str(path))
        return RenderManifest(tuple(self._lines))

    # --- pieces -----------------------------------------------------------

    def _header(self, document: DocxDocument) -> None:
        name = document.add_paragraph()
        name.alignment = WD_ALIGN_PARAGRAPH.CENTER
        run = name.add_run(self.identity["name"])
        run.bold = True
        run.font.size = Pt(NAME_SIZE_PT)
        name.paragraph_format.space_after = Pt(1)
        self._lines.append(RenderedLine("identity", self.identity["name"], "identity.name"))

        for key, size, space in (
            ("subtitle", SUBTITLE_SIZE_PT, 1),
            ("contact", BODY_SIZE_PT, 1),
            ("links", BODY_SIZE_PT, 6),
        ):
            paragraph = document.add_paragraph()
            paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
            run = paragraph.add_run(self.identity[key])
            run.font.size = Pt(size)
            paragraph.paragraph_format.space_after = Pt(space)
            self._lines.append(RenderedLine("identity", self.identity[key], f"identity.{key}"))

    def _section(self, document: DocxDocument, title: str) -> None:
        paragraph = document.add_paragraph()
        run = paragraph.add_run(title)
        run.bold = True
        run.font.size = Pt(HEADING_SIZE_PT)
        paragraph.paragraph_format.space_before = Pt(7)
        paragraph.paragraph_format.space_after = Pt(3)
        _rule_below(paragraph)
        self._lines.append(RenderedLine("template", title, "template.section_heading"))

    def _skill_line(self, document: DocxDocument, name: str, items: tuple[str, ...]) -> None:
        paragraph = document.add_paragraph()
        paragraph.paragraph_format.space_after = Pt(2)
        paragraph.paragraph_format.left_indent = Inches(0.0)
        label = paragraph.add_run(f"{name}: ")
        label.bold = True
        paragraph.add_run(", ".join(items))
        self._lines.append(RenderedLine("skills", f"{name}: {', '.join(items)}", f"skills[{name}]"))

    def _entry(self, document: DocxDocument, role: RoleSelection) -> None:
        """One position or one project: its header, its client line, its bullets.

        Shared so a project cannot drift into rendering differently from a job,
        and so the provenance record covers both the same way.
        """
        self._role_header(document, role.header, role.role_id)
        if role.clients:
            self._paragraph(
                document,
                role.clients,
                kind="clients",
                source=f"experience[{role.role_id}].clients",
                italic=True,
                space_after=2,
            )
        for bullet in role.kept:
            self._bullet(document, bullet.text, bullet.bullet_id)

    def _role_header(self, document: DocxDocument, header: str, role_id: str) -> None:
        paragraph = document.add_paragraph()
        run = paragraph.add_run(header)
        run.bold = True
        paragraph.paragraph_format.space_before = Pt(5)
        paragraph.paragraph_format.space_after = Pt(2)
        self._lines.append(RenderedLine("role_header", header, f"experience[{role_id}].header"))

    def _bullet(self, document: DocxDocument, text: str, bullet_id: str) -> None:
        paragraph = document.add_paragraph()
        paragraph.paragraph_format.left_indent = Inches(0.18)
        paragraph.paragraph_format.first_line_indent = Inches(-0.18)
        paragraph.paragraph_format.space_after = Pt(2)
        paragraph.add_run(f"{BULLET_GLYPH} {text}")
        self._lines.append(RenderedLine("bullet", text, bullet_id))

    def _paragraph(
        self,
        document: DocxDocument,
        text: str,
        *,
        kind: ProvenanceKind,
        source: str,
        space_after: int = 2,
        italic: bool = False,
    ) -> None:
        # Left aligned, never justified. Justification stretches the spaces, and
        # a PDF text extractor reports those stretched gaps as multiple spaces,
        # which turns a formatting choice into a content mismatch.
        paragraph = document.add_paragraph()
        paragraph.paragraph_format.space_after = Pt(space_after)
        run = paragraph.add_run(text)
        run.italic = italic
        self._lines.append(RenderedLine(kind, text, source))


def render_resume(
    selection: Selection, identity_lines: dict[str, str], path: Path
) -> RenderManifest:
    return ResumeRenderer(selection, identity_lines).render(path)


def identity_lines_for(master: Any) -> dict[str, str]:
    """The four header lines plus the education block, assembled from fields.

    Kept next to the renderer so the strings the renderer writes and the strings
    ``MasterResume.allowed_structural_lines`` permits are built by the same code
    reading the same fields.
    """
    return {
        "name": master.identity.name,
        "subtitle": master.identity.subtitle,
        "contact": master.identity.contact_line(),
        "links": master.identity.links_line(),
        "education": "\n".join(entry.line() for entry in master.education),
    }
