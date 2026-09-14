"""Hard filters, the weighted score, and the explanation that justifies it."""

from shortlist.score.candidate import CandidateProfile, load_candidate
from shortlist.score.config import (
    FilterConfig,
    FilterRule,
    ScoringConfig,
    load_filter_config,
    load_scoring_config,
)
from shortlist.score.embeddings import (
    Calibration,
    EmbeddingService,
    HashedLexicalEncoder,
    build_encoder,
    cosine,
)
from shortlist.score.filters import FilterOutcome, apply_filters, flag_counts, rejection_counts
from shortlist.score.scorer import ScoringInputs, score_posting

__all__ = [
    "Calibration",
    "CandidateProfile",
    "EmbeddingService",
    "FilterConfig",
    "FilterOutcome",
    "FilterRule",
    "HashedLexicalEncoder",
    "ScoringConfig",
    "ScoringInputs",
    "apply_filters",
    "build_encoder",
    "cosine",
    "flag_counts",
    "load_candidate",
    "load_filter_config",
    "load_scoring_config",
    "rejection_counts",
    "score_posting",
]
