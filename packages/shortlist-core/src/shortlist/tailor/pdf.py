"""DOCX to PDF, and then reading the PDF back to see what actually came out.

The conversion is the least interesting part of this module. The part that
matters is everything after it: a tailoring engine that silently drops a bullet
because of a page break bug is worse than no tailoring engine, because the
resume still looks finished. So the finished PDF is opened, its text is pulled
back out, and the result is checked against what the renderer said it wrote.

Four things are asserted, and each one has failed in a real document at some
point in the life of a resume pipeline:

* the text is selectable at all, which it is not when a converter rasterizes
* every selected bullet is present, in the order it was selected
* every number survived, because a broken line can eat a percent sign
* the page count is within budget

The no-invention check lives here too, as ``invented_sentences``. The test that
guards the architectural boundary calls it, and so does the prepare pipeline, so
a resume that fails it is never written to disk as a finished artifact rather
than being caught later by CI.
"""

from __future__ import annotations

import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path, PurePath

import pdfplumber

from shortlist.logging_setup import get_logger
from shortlist.tailor.master import MasterResume
from shortlist.tailor.render_docx import BULLET_GLYPH, TEMPLATE_STRINGS, RenderManifest
from shortlist.tailor.select import Selection
from shortlist.tailor.sentences import normalize_line, sentence_key, split_sentences

log = get_logger(__name__)

CONVERT_TIMEOUT_SECONDS = 180
# Geometry the renderer sets, repeated here so the fit loop can turn leftover
# vertical space back into a number of lines.
BOTTOM_MARGIN_POINTS = 32.4
POINTS_PER_LINE = 13.8
SOFFICE_CANDIDATES = ("soffice", "libreoffice")

# Anything that reads as a figure a recruiter would check.
_NUMBER = re.compile(r"\$?\d[\d,]*(?:\.\d+)?\s?(?:%|[MKB]\b|TB\b|\+)?")


class PdfConversionError(RuntimeError):
    """LibreOffice is missing, failed, or produced nothing."""


class PdfValidationError(RuntimeError):
    """The finished PDF does not match what the renderer said it wrote."""


@dataclass(frozen=True, slots=True)
class PdfValidation:
    page_count: int
    characters: int
    missing_bullets: tuple[str, ...] = ()
    out_of_order_bullets: tuple[str, ...] = ()
    missing_numbers: tuple[tuple[str, str], ...] = ()
    invented: tuple[str, ...] = ()
    stream_divergence: str | None = None
    over_budget: bool = False
    notes: tuple[str, ...] = field(default=())

    @property
    def ok(self) -> bool:
        return not (
            self.missing_bullets
            or self.out_of_order_bullets
            or self.missing_numbers
            or self.invented
            or self.stream_divergence is not None
            or self.over_budget
            or self.characters == 0
        )

    def failure_report(self) -> str:
        parts: list[str] = []
        if self.characters == 0:
            parts.append("the PDF has no extractable text, so no ATS can read it")
        if self.missing_bullets:
            parts.append(f"bullets missing from the PDF: {list(self.missing_bullets)}")
        if self.out_of_order_bullets:
            parts.append(f"bullets out of order in the PDF: {list(self.out_of_order_bullets)}")
        if self.missing_numbers:
            shown = [f"{bullet}: {number}" for bullet, number in self.missing_numbers]
            parts.append(f"figures that did not survive rendering: {shown}")
        if self.invented:
            parts.append(
                f"sentences in the PDF that are not in the master resume: {list(self.invented[:5])}"
            )
        if self.stream_divergence is not None:
            parts.append(self.stream_divergence)
        if self.over_budget:
            parts.append(f"the PDF runs to {self.page_count} pages, over the budget")
        return "; ".join(parts) or "no failures"


def find_soffice() -> str | None:
    for candidate in SOFFICE_CANDIDATES:
        found = shutil.which(candidate)
        if found:
            return found
    return None


def profile_url(directory: PurePath) -> str:
    """The private profile as a URL LibreOffice will parse on either platform.

    Not an f-string. On Windows a temp directory is C:\\Users\\... and
    "file://" prepended to that leaves the drive letter and the whole path in
    the URL's host field, where LibreOffice cannot use it. It then fails to
    create the profile and exits non-zero partway through the conversion,
    reporting whatever it could not write rather than the actual cause, which
    is a long way from the mistake. as_uri() gives file:///C:/Users/... on
    Windows and file:///tmp/... on POSIX.
    """
    return directory.as_uri()


def convert_to_pdf(
    docx_path: Path, out_dir: Path, *, timeout: int = CONVERT_TIMEOUT_SECONDS
) -> Path:
    """Run LibreOffice headless once, into a private profile.

    The private profile matters: LibreOffice keeps a lock in the user profile
    directory and a second concurrent conversion against the shared one exits
    zero having written nothing, which reads downstream as a missing file rather
    than as a conversion failure.
    """
    soffice = find_soffice()
    if soffice is None:
        msg = (
            "LibreOffice was not found on PATH. Install it and put the soffice "
            "binary on PATH; on Windows that directory is usually "
            r"C:\Program Files\LibreOffice\program"
            ". There is no DOCX-only mode: the readback that proves the resume "
            "invented nothing reads the rendered PDF, so a run without it would "
            "skip that check."
        )
        raise PdfConversionError(msg)

    out_dir.mkdir(parents=True, exist_ok=True)
    expected = out_dir / f"{docx_path.stem}.pdf"
    if expected.exists():
        expected.unlink()

    with tempfile.TemporaryDirectory(
        prefix="shortlist-soffice-", ignore_cleanup_errors=True
    ) as parent:
        # The profile is a path inside the temp directory, not the temp
        # directory itself, because LibreOffice wants to create it. Handed one
        # that already exists and holds no profile, it reads that as a broken
        # installation: on Windows it refuses to start and reports its own
        # bootstrap.ini as corrupt, in a dialog box that --headless never runs
        # far enough to suppress, so the conversion hangs on a modal window
        # nobody is watching. On POSIX it tolerates the existing directory,
        # which is why a suite that runs there does not notice.
        profile = Path(parent) / "profile"
        command = [
            soffice,
            f"-env:UserInstallation={profile_url(profile)}",
            "--headless",
            "--norestore",
            "--convert-to",
            "pdf:writer_pdf_Export",
            "--outdir",
            str(out_dir),
            str(docx_path),
        ]
        try:
            completed = subprocess.run(  # noqa: S603 - fixed argv, no shell, paths are ours
                command,
                capture_output=True,
                text=True,
                timeout=timeout,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            msg = f"LibreOffice did not finish converting {docx_path.name} within {timeout}s"
            raise PdfConversionError(msg) from exc

    if not expected.exists():
        detail = (completed.stderr or completed.stdout or "").strip()[:400]
        msg = f"LibreOffice exited {completed.returncode} without writing {expected.name}: {detail}"
        raise PdfConversionError(msg)
    return expected


@dataclass(frozen=True, slots=True)
class PdfText:
    pages: tuple[str, ...]

    @property
    def text(self) -> str:
        return "\n".join(self.pages)

    @property
    def normalized(self) -> str:
        """The whole document as one continuous, comparable string.

        Delegates to ``reflow`` rather than joining lines itself. There used to
        be two ways to flatten a PDF here and they disagreed about a word broken
        across a line, which showed up as a bullet that was plainly on the page
        being reported as missing from it.
        """
        return reflow(self.text)

    @property
    def page_count(self) -> int:
        return len(self.pages)

    @property
    def characters(self) -> int:
        return len(self.text.strip())


def read_pdf(path: Path) -> PdfText:
    with pdfplumber.open(str(path)) as document:
        pages = tuple((page.extract_text() or "") for page in document.pages)
    return PdfText(pages)


def measure_lines(path: Path) -> tuple[int, int, float]:
    """Pages, rendered text lines, and how much of the last page is still empty.

    Used by the fit loop. A character count cannot know where a page break will
    land, so the decision to add a bullet back or take one away is made from the
    finished document rather than from the estimate that produced it.
    """
    with pdfplumber.open(str(path)) as document:
        pages = document.pages
        if not pages:
            return 0, 0, 0.0
        total = 0
        last_bottom = 0.0
        height = float(pages[-1].height)
        for page in pages:
            tops = sorted({round(float(word["top"]), 0) for word in page.extract_words()})
            lines = 0
            previous = -100.0
            for top in tops:
                if top - previous > 3.0:
                    lines += 1
                previous = top
            total += lines
            if page is pages[-1] and tops:
                last_bottom = max(float(word["bottom"]) for word in page.extract_words())
        free_points = max(0.0, height - BOTTOM_MARGIN_POINTS - last_bottom)
        return len(pages), total, free_points / POINTS_PER_LINE


def _numbers_in(text: str) -> tuple[str, ...]:
    return tuple(match.group(0).strip() for match in _NUMBER.finditer(text))


def _number_present(number: str, haystack: str) -> bool:
    """Is this figure still in the document.

    Compared with the separators removed, because a converter is entitled to
    render a thin space inside a thousands group and an extractor is entitled to
    give it back as a normal space.
    """
    needle = number.replace(",", "").replace(" ", "")
    return needle in haystack.replace(",", "").replace(" ", "")


_LINE_BREAK_HYPHEN = re.compile(r"-\s*\n\s*(?=[a-z0-9])")


def reflow(text: str) -> str:
    """One page-broken PDF back into one continuous stream.

    pdfplumber returns the visual lines, so a sentence that wrapped arrives in
    pieces. Comparing those pieces to whole sentences produces failures that are
    about typesetting rather than about content, which is the fastest way to
    make a guard that people learn to ignore.

    The one subtlety is a line that ends on a hyphen. Automatic hyphenation is
    switched off in the renderer, so a trailing hyphen is always a real hyphen
    inside a word like ``red-teaming`` that happened to wrap there, and the two
    halves join with no space between them.
    """
    stripped = text.replace(BULLET_GLYPH, " ")
    joined = _LINE_BREAK_HYPHEN.sub("-", stripped)
    return normalize_line(" ".join(joined.split("\n")))


def expected_stream(manifest: RenderManifest) -> str:
    """Exactly what the renderer says it put in the document, in order."""
    return normalize_line(" ".join(line.text for line in manifest.lines))


def stream_mismatch(pdf_text: PdfText, manifest: RenderManifest) -> str | None:
    """Compare the finished document against the manifest, character for character.

    This is the strongest check available and it subsumes three weaker ones: if
    the streams are identical then nothing was invented, nothing was dropped and
    nothing moved. When they differ, the message names the first position they
    diverge at, which is almost always enough to see whether the cause is a
    missing bullet or a converter quirk.
    """
    actual = reflow(pdf_text.text)
    expected = expected_stream(manifest)
    if actual == expected:
        return None
    limit = min(len(actual), len(expected))
    index = next((i for i in range(limit) if actual[i] != expected[i]), limit)
    return (
        f"the PDF text diverges from what the renderer wrote at character {index}. "
        f"In the PDF: {actual[max(0, index - 60) : index + 60]!r}. "
        f"Expected: {expected[max(0, index - 60) : index + 60]!r}"
    )


def invented_sentences(
    pdf_text: PdfText, master: MasterResume, selection: Selection
) -> tuple[str, ...]:
    """Sentences in the document that the user did not write.

    The independent second opinion on the same question ``stream_mismatch``
    answers. It works from the sentence set rather than from the manifest, so a
    renderer that composed a sentence AND recorded it in its own manifest, which
    a single check would accept, fails here.

    Structural lines, meaning the contact block, the role headers, the skills
    lines and the education lines, are assembled from master fields rather than
    written as prose, so they are matched against the permitted structural set
    instead of against the sentence set.
    """
    allowed = {sentence_key(s) for s in master.allowed_sentences()}
    allowed |= {sentence_key(s) for s in master.allowed_structural_lines()}
    allowed |= {sentence_key(s) for s in TEMPLATE_STRINGS}
    allowed |= {sentence_key(group.rendered_line) for group in selection.skills}
    allowed.discard("")

    out: list[str] = []
    for sentence in split_sentences(reflow(pdf_text.text)):
        key = sentence_key(sentence)
        if not key or key in allowed:
            continue
        if _covered_by_run(key, allowed):
            continue
        out.append(sentence)
    return tuple(dict.fromkeys(out))


def _covered_by_run(key: str, allowed: set[str]) -> bool:
    """Is this a run of permitted lines that share one sentence terminator.

    Neither a skills line nor a role header ends in a period, so the splitter
    cannot separate one from the line after it. Rather than teach the splitter
    about layout, the run is accepted when it can be consumed left to right by
    permitted lines with nothing left over.
    """
    remaining = key
    ordered = sorted(allowed, key=len, reverse=True)
    guard = 0
    while remaining and guard < 40:
        guard += 1
        for candidate in ordered:
            if candidate and remaining.startswith(candidate):
                remaining = remaining[len(candidate) :].strip()
                break
        else:
            return False
    return not remaining


def validate_pdf(
    pdf_path: Path,
    selection: Selection,
    manifest: RenderManifest,
    master: MasterResume,
    *,
    max_pages: int = 2,
) -> PdfValidation:
    pdf_text = read_pdf(pdf_path)
    body = pdf_text.normalized
    folded = body.casefold()

    missing: list[str] = []
    out_of_order: list[str] = []
    missing_numbers: list[tuple[str, str]] = []

    # Walk the document once, forwards. Searching from the start for each bullet
    # separately would report the wrong thing whenever two bullets share an
    # opening sentence: both would resolve to the same position and the order
    # check would be comparing a bullet against itself.
    cursor = 0
    for bullet in selection.kept_bullets:
        sentences = split_sentences(bullet.text)
        first_key = sentence_key(sentences[0]) if sentences else ""
        if not first_key:
            missing.append(bullet.bullet_id)
            continue
        position = folded.find(first_key, cursor)
        if position < 0:
            if folded.find(first_key) < 0:
                missing.append(bullet.bullet_id)
            else:
                out_of_order.append(bullet.bullet_id)
            continue
        cursor = position + len(first_key)
        for number in _numbers_in(bullet.text):
            if not _number_present(number, body):
                missing_numbers.append((bullet.bullet_id, number))

    notes: list[str] = []
    expected_order = manifest.bullet_order
    selected_order = tuple(b.bullet_id for b in selection.kept_bullets)
    if expected_order != selected_order:
        notes.append(
            f"the renderer wrote bullets in a different order than selection chose: "
            f"{list(expected_order)} against {list(selected_order)}"
        )

    validation = PdfValidation(
        page_count=pdf_text.page_count,
        characters=pdf_text.characters,
        missing_bullets=tuple(missing),
        out_of_order_bullets=tuple(out_of_order),
        missing_numbers=tuple(missing_numbers),
        invented=invented_sentences(pdf_text, master, selection),
        stream_divergence=stream_mismatch(pdf_text, manifest),
        over_budget=pdf_text.page_count > max_pages,
        notes=tuple(notes),
    )
    if not validation.ok:
        log.warning(
            "tailor.pdf_validation_failed",
            pdf=str(pdf_path),
            pages=validation.page_count,
            detail=validation.failure_report(),
        )
    return validation
