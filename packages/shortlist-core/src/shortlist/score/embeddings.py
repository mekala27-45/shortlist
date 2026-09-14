"""Embeddings and the calibration that makes them usable.

Two encoders behind one interface.

``SentenceTransformerEncoder`` is the intended one: all-MiniLM-L6-v2, run
locally, no API cost, cached per description hash. It is used whenever the
model is installed and its weights are available.

``HashedLexicalEncoder`` runs when it is not. It is a real encoder, not a
placeholder: sublinear term frequency over word unigrams and bigrams, hashed
into a fixed dimensional space with signed buckets, L2 normalized. Cosine
between two of its vectors measures shared vocabulary, which is a weaker signal
than a sentence transformer but a real one. Every vector records which encoder
produced it, and the cache key includes the model name, because mixing vectors
from two encoders in one cosine comparison produces numbers that look fine and
mean nothing.

Both feed the same calibration. Raw cosine against one resume sits in a narrow
band, so the score component is the percentile of a posting's similarity within
the observed distribution rather than the raw value.
"""

from __future__ import annotations

import abc
import bisect
import hashlib
import itertools
import math
import re
from collections import Counter
from dataclasses import dataclass
from typing import Any

import numpy as np
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from shortlist.db.models import SemanticCalibrationRow, utcnow
from shortlist.db.repository import CacheRepository
from shortlist.logging_setup import get_logger
from shortlist.schema.canonical import content_hash
from shortlist.schema.enums import EmbeddingMethod
from shortlist.settings import Settings, get_settings

log = get_logger(__name__)

_WORD = re.compile(r"[a-z0-9+#][a-z0-9+#./-]*")
# Sampled values kept for the percentile calculation. Large enough that the
# distribution is stable, small enough that the row stays small.
CALIBRATION_SAMPLE_CAP = 2000


class Encoder(abc.ABC):
    model_name: str
    method: EmbeddingMethod
    dimensions: int

    @abc.abstractmethod
    def encode(self, text: str) -> list[float]: ...


class HashedLexicalEncoder(Encoder):
    """Hashed sublinear term frequency over unigrams and bigrams."""

    method = EmbeddingMethod.HASHED_LEXICAL

    def __init__(self, dimensions: int = 384) -> None:
        self.dimensions = dimensions
        self.model_name = f"hashed-lexical-{dimensions}"

    def encode(self, text: str) -> list[float]:
        tokens = _WORD.findall((text or "").casefold())
        if not tokens:
            return [0.0] * self.dimensions
        grams = Counter(tokens)
        grams.update(f"{a}_{b}" for a, b in itertools.pairwise(tokens))

        vector = np.zeros(self.dimensions, dtype=np.float64)
        for gram, count in grams.items():
            digest = hashlib.blake2b(gram.encode("utf-8"), digest_size=8).digest()
            index = int.from_bytes(digest[:4], "little") % self.dimensions
            # A sign bit keeps unrelated terms that collide from always adding
            # to each other, which is what makes the trick work at this size.
            sign = 1.0 if digest[4] & 1 else -1.0
            vector[index] += sign * (1.0 + math.log(count))

        norm = float(np.linalg.norm(vector))
        if norm == 0.0:
            return [0.0] * self.dimensions
        normalized: list[float] = [float(x) for x in (vector / norm)]
        return normalized


class SentenceTransformerEncoder(Encoder):
    """all-MiniLM-L6-v2, or whatever model the settings name."""

    method = EmbeddingMethod.SENTENCE_TRANSFORMERS

    def __init__(self, model_name: str) -> None:
        # Deferred: sentence-transformers is an optional extra and pulls in
        # torch. The hashed encoder must work without it.
        from sentence_transformers import SentenceTransformer  # noqa: PLC0415

        self.model_name = model_name
        self._model = SentenceTransformer(model_name)
        self.dimensions = int(self._model.get_sentence_embedding_dimension())

    def encode(self, text: str) -> list[float]:
        vector: Any = self._model.encode(text or "", normalize_embeddings=True)
        out: list[float] = [float(x) for x in vector]
        return out


def build_encoder(settings: Settings | None = None) -> Encoder:
    """The sentence transformer when it is available, the lexical encoder otherwise.

    The fallback is logged at warning level with the reason, because a silent
    downgrade would make every semantic_fit number in the database quietly
    incomparable with the ones before it.
    """
    resolved = settings or get_settings()
    try:
        encoder = SentenceTransformerEncoder(resolved.embedding_model)
    except Exception as exc:  # noqa: BLE001
        log.warning(
            "embeddings.fallback",
            requested=resolved.embedding_model,
            reason=f"{type(exc).__name__}: {exc}",
            detail=(
                "falling back to the hashed lexical encoder. Install the 'embeddings' "
                "extra and make the model weights reachable to use the sentence "
                "transformer. Every vector records which encoder produced it."
            ),
        )
        return HashedLexicalEncoder(resolved.embedding_dimensions)
    log.info("embeddings.ready", model=encoder.model_name, dimensions=encoder.dimensions)
    return encoder


def cosine(left: list[float], right: list[float]) -> float:
    """Cosine similarity, clamped to [0, 1].

    Negative similarity carries no meaning here: a posting that is the semantic
    opposite of the resume is no worse than one that is unrelated.
    """
    if not left or not right or len(left) != len(right):
        return 0.0
    a = np.asarray(left, dtype=np.float64)
    b = np.asarray(right, dtype=np.float64)
    denominator = float(np.linalg.norm(a) * np.linalg.norm(b))
    if denominator == 0.0:
        return 0.0
    return max(0.0, min(1.0, float(np.dot(a, b) / denominator)))


@dataclass(slots=True)
class Calibration:
    """The observed similarity distribution for one encoder.

    Raw cosine against a single resume sits in a narrow band whose position
    depends entirely on the encoder, so an absolute rescale would have to be
    retuned every time the encoder changes and would be wrong in between. The
    percentile within the observed distribution is encoder independent by
    construction.
    """

    model: str
    samples: list[float]
    count: int

    @classmethod
    def from_batch(cls, model: str, values: list[float]) -> Calibration:
        """A calibration built from the run in hand.

        Used on a cold start, when the stored distribution has too few
        observations to trust. Ranking a posting against the other postings in
        the same run is a weaker signal than ranking it against everything ever
        seen, and it is a far better one than an absolute constant.
        """
        return cls(model=model, samples=sorted(values), count=len(values))

    def percentile(self, value: float) -> float:
        """Where ``value`` sits in the observed distribution, 0 to 1."""
        if not self.samples:
            return 0.0
        position = bisect.bisect_left(self.samples, value)
        return position / len(self.samples)

    @property
    def ready(self) -> bool:
        return len(self.samples) > 0


class EmbeddingService:
    """Encoding with a content hash cache, plus the calibration store."""

    def __init__(
        self,
        cache: CacheRepository,
        session: AsyncSession,
        *,
        encoder: Encoder | None = None,
        settings: Settings | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.cache = cache
        self.session = session
        self.encoder = encoder or build_encoder(self.settings)
        self._pending: list[float] = []

    async def embed(self, text: str, *, digest: str | None = None) -> list[float]:
        key = digest or content_hash(text)
        if cached := await self.cache.get_embedding(key, self.encoder.model_name):
            return cached
        vector = self.encoder.encode(text)
        await self.cache.put_embedding(
            key, self.encoder.model_name, self.encoder.method.value, vector
        )
        return vector

    async def similarity(
        self, text: str, reference: list[float], *, digest: str | None = None
    ) -> float:
        value = cosine(await self.embed(text, digest=digest), reference)
        self._pending.append(value)
        return value

    async def load_calibration(self) -> Calibration:
        row = await self.session.get(SemanticCalibrationRow, self.encoder.model_name)
        if row is None:
            return Calibration(self.encoder.model_name, [], 0)
        return Calibration(self.encoder.model_name, sorted(row.quantiles or []), row.sample_count)

    async def flush_calibration(self) -> int:
        """Fold this run's observations into the stored distribution.

        The sample is capped and thinned by taking every other element when it
        overflows, which keeps the shape of the distribution while bounding the
        row. A reservoir would be more correct and this is more legible, which
        matters more for a number a human has to sanity check.
        """
        if not self._pending:
            return 0
        row = await self.session.get(SemanticCalibrationRow, self.encoder.model_name)
        existing = list(row.quantiles or []) if row else []
        merged = sorted(existing + self._pending)
        while len(merged) > CALIBRATION_SAMPLE_CAP:
            merged = merged[::2]

        count = (row.sample_count if row else 0) + len(self._pending)
        total = (row.sum_value if row else 0.0) + sum(self._pending)
        squares = (row.sum_squares if row else 0.0) + sum(v * v for v in self._pending)

        statement = pg_insert(SemanticCalibrationRow).values(
            model=self.encoder.model_name,
            sample_count=count,
            sum_value=total,
            sum_squares=squares,
            minimum=min(merged),
            maximum=max(merged),
            quantiles=merged,
            updated_at=utcnow(),
        )
        await self.session.execute(
            statement.on_conflict_do_update(
                index_elements=["model"],
                set_={
                    "sample_count": statement.excluded.sample_count,
                    "sum_value": statement.excluded.sum_value,
                    "sum_squares": statement.excluded.sum_squares,
                    "minimum": statement.excluded.minimum,
                    "maximum": statement.excluded.maximum,
                    "quantiles": statement.excluded.quantiles,
                    "updated_at": statement.excluded.updated_at,
                },
            )
        )
        written = len(self._pending)
        self._pending = []
        return written
