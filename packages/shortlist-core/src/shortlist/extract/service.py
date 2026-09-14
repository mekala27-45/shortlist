"""Requirement extraction, cached by description hash.

Each posting is parsed once, ever. Two sources carrying an identical description
produce one extraction, and a posting that reappears next week costs nothing.

The cache key is the content hash of the normalized description, so a source
reformatting its markup does not force a re-extraction, and the prompt version
is stored alongside so a prompt change can be reasoned about later.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from pathlib import Path

from shortlist.db.repository import CacheRepository
from shortlist.extract.normalize import normalize_requirements
from shortlist.extract.providers import (
    AnthropicExtractor,
    ExtractionProvider,
    VocabularyExtractor,
)
from shortlist.extract.vocabulary import SkillVocabulary, load_vocabulary
from shortlist.logging_setup import get_logger
from shortlist.schema.canonical import MIN_DESCRIPTION_CHARS, JobPosting
from shortlist.schema.enums import ExtractionMethod
from shortlist.schema.requirements import Requirements
from shortlist.settings import Settings, get_settings

log = get_logger(__name__)


@dataclass(slots=True)
class ExtractionStats:
    performed: int = 0
    cached: int = 0
    skipped_short: int = 0
    failed: int = 0
    by_method: dict[str, int] = field(default_factory=dict)


class ExtractionService:
    """Owns the provider, the vocabulary and the cache."""

    def __init__(
        self,
        cache: CacheRepository,
        *,
        settings: Settings | None = None,
        provider: ExtractionProvider | None = None,
        vocabulary: SkillVocabulary | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.cache = cache
        self.vocabulary = vocabulary or load_vocabulary(
            Path(self.settings.config_dir) / "skills.yaml"
        )
        self.provider = provider or self._default_provider()
        self.stats = ExtractionStats()
        self._semaphore = asyncio.Semaphore(self.settings.extraction_max_concurrency)

    def _default_provider(self) -> ExtractionProvider:
        if self.settings.extraction_is_llm_backed:
            log.info("extract.provider", provider="anthropic", model=self.settings.extraction_model)
            return AnthropicExtractor(self.settings)
        log.warning(
            "extract.provider_degraded",
            provider="vocabulary",
            detail=(
                "SHORTLIST_ANTHROPIC_API_KEY is not set, so requirements come from the "
                "vocabulary extractor. Every row is stamped 'vocabulary' and the dashboard "
                "shows which extractor produced each posting."
            ),
        )
        return VocabularyExtractor(self.vocabulary)

    async def requirements_for(
        self, posting: JobPosting
    ) -> tuple[Requirements, ExtractionMethod] | None:
        """Extract or read from cache. Returns None when there is nothing to parse."""
        description = posting.description_raw or ""
        if len(description) < MIN_DESCRIPTION_CHARS:
            self.stats.skipped_short += 1
            return None

        digest = posting.description_hash
        if cached := await self.cache.get_requirements(digest):
            requirements, method = cached
            self.stats.cached += 1
            return self.normalize(requirements), ExtractionMethod(method)

        async with self._semaphore:
            try:
                output = await self.provider.extract(
                    title=posting.title,
                    company=posting.company_raw,
                    location=posting.location.display,
                    description=description,
                )
            except Exception as exc:  # noqa: BLE001
                self.stats.failed += 1
                log.warning(
                    "extract.failed",
                    job_id=str(posting.id),
                    company=posting.company_raw,
                    error=f"{type(exc).__name__}: {exc}",
                )
                return None

        normalized = self.normalize(output.requirements)
        await self.cache.put_requirements(
            digest,
            normalized,
            method=output.method.value,
            model=output.model,
            prompt_version=self.provider.prompt_version,
            input_tokens=output.input_tokens,
            output_tokens=output.output_tokens,
        )
        self.stats.performed += 1
        self.stats.by_method[output.method.value] = (
            self.stats.by_method.get(output.method.value, 0) + 1
        )
        return normalized, output.method

    def normalize(self, requirements: Requirements) -> Requirements:
        """Fold skills onto the vocabulary. See extract.normalize."""
        return normalize_requirements(requirements, self.vocabulary)
