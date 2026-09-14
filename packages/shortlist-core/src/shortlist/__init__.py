"""shortlist: a personal job pipeline.

Ingest postings from ATS APIs, aggregator APIs, startup company lists, the
user's own job alert emails and schema.org career pages. Normalize, dedupe,
extract structured requirements, score against a structured model of one
person's experience, and prepare tailored applications for human review.

The system never submits an application. That is a human click, every time.
"""

__version__ = "0.1.0"
