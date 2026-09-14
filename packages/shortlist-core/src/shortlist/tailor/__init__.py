"""Turning a posting into a resume, using only sentences the user wrote.

The public surface is small on purpose. ``TailoringService.tailor`` is the whole
job: select, render, convert, measure, adjust, validate, and refuse to write an
artifact that did not survive all of it.
"""

from shortlist.tailor.keywords import KeywordCoverage, coverage, delta
from shortlist.tailor.master import MasterResume, get_master_resume, load_master_resume
from shortlist.tailor.pdf import (
    PdfConversionError,
    PdfValidation,
    PdfValidationError,
    convert_to_pdf,
    invented_sentences,
    read_pdf,
    stream_mismatch,
    validate_pdf,
)
from shortlist.tailor.render_docx import RenderManifest, identity_lines_for, render_resume
from shortlist.tailor.select import PostingSignal, Selection, select
from shortlist.tailor.service import TailoredResume, TailoringError, TailoringService

__all__ = [
    "KeywordCoverage",
    "MasterResume",
    "PdfConversionError",
    "PdfValidation",
    "PdfValidationError",
    "PostingSignal",
    "RenderManifest",
    "Selection",
    "TailoredResume",
    "TailoringError",
    "TailoringService",
    "convert_to_pdf",
    "coverage",
    "delta",
    "get_master_resume",
    "identity_lines_for",
    "invented_sentences",
    "load_master_resume",
    "read_pdf",
    "render_resume",
    "select",
    "stream_mismatch",
    "validate_pdf",
]
