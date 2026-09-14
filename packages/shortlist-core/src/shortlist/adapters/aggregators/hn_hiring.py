"""Hacker News "Ask HN: Who is hiring" threads, through the Algolia API.

    GET https://hn.algolia.com/api/v1/search?query=...&tags=story,author_whoishiring
    GET https://hn.algolia.com/api/v1/items/{story_id}

Each top level comment is one posting written by a human in no particular
format. The first line is conventionally "Company | Role | Location | details",
and that convention holds often enough to be worth parsing, with the whole
comment kept as the description either way.

Every posting from this source is marked partial confidence. The comment is the
whole of what is known, and it is usually a paragraph rather than a job
description.
"""

from __future__ import annotations

import re
from typing import Any

from shortlist.adapters.base import Adapter
from shortlist.adapters.http import HttpClient
from shortlist.adapters.parsing import coerce_datetime, first_text
from shortlist.adapters.ratelimit import RateLimitPolicy
from shortlist.normalize.text import html_to_text
from shortlist.schema.enums import SourceConfidence, SourceTier
from shortlist.schema.raw import RawPosting

SEARCH_URL = "https://hn.algolia.com/api/v1/search_by_date"
ITEM_URL = "https://hn.algolia.com/api/v1/items/{story_id}"

# Only comments that look like a job ad. A "who is hiring" thread also carries
# meta discussion, and none of that is a posting.
_SEPARATOR = re.compile(r"\s*[|•\u2013]\s*")
_URL_IN_TEXT = re.compile(r"https?://[^\s<>\"']+")
_REMOTE_WORD = re.compile(r"\bremote\b", re.I)
_ONSITE_WORD = re.compile(r"\b(onsite|on-site|hybrid)\b", re.I)

MAX_THREADS = 2
MIN_COMMENT_CHARS = 80


class HnHiringAdapter(Adapter):
    name = "hn_hiring"
    source_tier = SourceTier.AGGREGATOR
    # A monthly thread is an archive. Last month's comments do not disappear,
    # and this month's thread not mentioning a role says nothing about it.
    enumerates_full_listing = False
    rate_limit = RateLimitPolicy(min_interval_seconds=1.0, max_concurrency=1)

    async def collect(self, client: HttpClient) -> list[RawPosting]:
        stories = await self._recent_threads(client)
        out: list[RawPosting] = []
        for story_id, story_title in stories:
            payload = await client.get_json(ITEM_URL.format(story_id=story_id))
            children = payload.get("children") if isinstance(payload, dict) else None
            if not isinstance(children, list):
                self.record_error(
                    "unexpected_payload", "no children on the thread item", target=str(story_id)
                )
                continue
            for comment in children:
                if not isinstance(comment, dict):
                    continue
                posting = self._to_posting(comment, story_id=story_id, story_title=story_title)
                if posting is not None:
                    out.append(posting)
        return out

    async def _recent_threads(self, client: HttpClient) -> list[tuple[int, str]]:
        payload = await client.get_json(
            SEARCH_URL,
            params={
                "query": "Ask HN: Who is hiring?",
                "tags": "story,author_whoishiring",
                "hitsPerPage": MAX_THREADS,
            },
        )
        hits = payload.get("hits") if isinstance(payload, dict) else None
        if not isinstance(hits, list):
            self.record_error("unexpected_payload", "no hits from the Algolia search")
            return []
        stories: list[tuple[int, str]] = []
        for hit in hits:
            if not isinstance(hit, dict):
                continue
            story_id = hit.get("objectID") or hit.get("story_id")
            title = first_text(hit.get("title")) or "Who is hiring"
            if story_id and "who is hiring" in title.casefold():
                try:
                    stories.append((int(story_id), title))
                except (TypeError, ValueError):
                    continue
        return stories

    def _to_posting(
        self, comment: dict[str, Any], *, story_id: int, story_title: str
    ) -> RawPosting | None:
        text = html_to_text(comment.get("text") or "")
        if len(text) < MIN_COMMENT_CHARS:
            return None

        first_line = text.split("\n", 1)[0].strip()
        fields = [f.strip() for f in _SEPARATOR.split(first_line) if f.strip()]
        if len(fields) < 2:
            return None

        company = fields[0][:200]
        title = fields[1][:200]
        # A first line that is a sentence rather than a header is meta
        # discussion, not an ad.
        if len(company.split()) > 8 or len(title.split()) > 12:
            return None

        urls = _URL_IN_TEXT.findall(text)
        apply_url = urls[0] if urls else f"https://news.ycombinator.com/item?id={comment.get('id')}"

        location_field = fields[2] if len(fields) > 2 else ""
        remote_hint: bool | None = None
        if _REMOTE_WORD.search(location_field) or _REMOTE_WORD.search(first_line):
            remote_hint = True
        if _ONSITE_WORD.search(location_field):
            remote_hint = None

        return self.safe_build(
            target=str(story_id),
            external_id=f"hn:{comment.get('id')}",
            company=company,
            title=title,
            apply_url=apply_url,
            listing_url=f"https://news.ycombinator.com/item?id={comment.get('id')}",
            location_raw=location_field or None,
            is_remote_hint=remote_hint,
            description_raw=text,
            description_is_html=False,
            posted_at=coerce_datetime(comment.get("created_at")),
            source_confidence=SourceConfidence.PARTIAL,
            extra={
                "thread": story_title,
                "thread_id": story_id,
                "author": first_text(comment.get("author")),
                "header_fields": fields[:6],
            },
        )
