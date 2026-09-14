"""Structured requirement extraction, cached by content hash."""

from shortlist.extract.normalize import normalize_requirements
from shortlist.extract.providers import (
    AnthropicExtractor,
    ExtractionOutput,
    ExtractionProvider,
    VocabularyExtractor,
)
from shortlist.extract.service import ExtractionService, ExtractionStats
from shortlist.extract.vocabulary import SkillVocabulary, load_vocabulary

__all__ = [
    "AnthropicExtractor",
    "ExtractionOutput",
    "ExtractionProvider",
    "ExtractionService",
    "ExtractionStats",
    "SkillVocabulary",
    "VocabularyExtractor",
    "load_vocabulary",
    "normalize_requirements",
]
