"""Small helpers every adapter needs and none should reimplement."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from dateutil import parser as date_parser


def coerce_datetime(value: Any) -> datetime | None:  # noqa: PLR0911
    """A UTC datetime from whatever a source sent, or None.

    Handles ISO 8601 with and without a zone, epoch seconds, epoch
    milliseconds, and the date-only form. Returns None rather than guessing
    when the value is not a time, because a wrong posted_at silently corrupts
    the age filter and the days-live analytics.
    """
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value.astimezone(UTC) if value.tzinfo else value.replace(tzinfo=UTC)
    if isinstance(value, int | float):
        seconds = float(value)
        # Anything past this is milliseconds. 10^11 seconds is the year 5138.
        if seconds > 1e11:
            seconds /= 1000.0
        if seconds <= 0:
            return None
        try:
            return datetime.fromtimestamp(seconds, tz=UTC)
        except (OverflowError, OSError, ValueError):
            return None
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        if text.isdigit():
            return coerce_datetime(int(text))
        try:
            parsed = date_parser.parse(text)
        except (ValueError, OverflowError, TypeError):
            return None
        return parsed.astimezone(UTC) if parsed.tzinfo else parsed.replace(tzinfo=UTC)
    return None


def coerce_float(value: Any) -> float | None:  # noqa: PLR0911
    """A number from a source's string, or None. Strips currency and commas."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int | float):
        return float(value) if value else None
    if isinstance(value, str):
        cleaned = value.strip().replace(",", "").replace("$", "").replace("£", "")
        cleaned = cleaned.replace("€", "").replace("USD", "").replace("usd", "").strip()
        if cleaned.lower().endswith("k"):
            cleaned = cleaned[:-1]
            try:
                return float(cleaned) * 1000
            except ValueError:
                return None
        try:
            return float(cleaned)
        except ValueError:
            return None
    return None


def first_text(*values: Any) -> str | None:
    """The first value that is a non empty string once stripped."""
    for value in values:
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None


def join_sections(*sections: Any) -> str:
    """Concatenate description sections a source splits across several fields.

    Workable sends description, requirements and benefits separately;
    SmartRecruiters sends four named sections. A scorer that only reads the
    first one misses every required skill.
    """
    parts: list[str] = []
    for section in sections:
        if isinstance(section, str) and section.strip():
            parts.append(section.strip())
    return "\n\n".join(parts)


def as_list(value: Any) -> list[Any]:
    """A list from a field a source sometimes sends as a scalar."""
    if value is None:
        return []
    if isinstance(value, list):
        return value
    if isinstance(value, tuple | set):
        return list(value)
    return [value]


def dig(data: Any, *path: str, default: Any = None) -> Any:
    """Walk nested dictionaries without a chain of ``.get`` calls."""
    current = data
    for key in path:
        if not isinstance(current, dict):
            return default
        current = current.get(key)
        if current is None:
            return default
    return current
