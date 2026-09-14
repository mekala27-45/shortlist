"""The ingestion run: fetch, normalize, dedupe, extract, filter, score, close."""

from shortlist.pipeline.ingest import IngestionPipeline, RunReport

__all__ = ["IngestionPipeline", "RunReport"]
