"""Location parsing.

Sources describe place in every format a human might type. This parser handles
the ones that actually occur, records the raw string always, and declines to
guess when a string is ambiguous. An unparsed location is ``UNSPECIFIED``, which
the filter treats as "do not reject on location", because rejecting a good role
over a location string nobody can parse is the expensive mistake here.
"""

from __future__ import annotations

import re

from shortlist.normalize.company import strip_accents
from shortlist.schema.canonical import Location
from shortlist.schema.enums import RemoteType

_WS = re.compile(r"\s+")

US_STATES: dict[str, str] = {
    "alabama": "AL",
    "alaska": "AK",
    "arizona": "AZ",
    "arkansas": "AR",
    "california": "CA",
    "colorado": "CO",
    "connecticut": "CT",
    "delaware": "DE",
    "district of columbia": "DC",
    "florida": "FL",
    "georgia": "GA",
    "hawaii": "HI",
    "idaho": "ID",
    "illinois": "IL",
    "indiana": "IN",
    "iowa": "IA",
    "kansas": "KS",
    "kentucky": "KY",
    "louisiana": "LA",
    "maine": "ME",
    "maryland": "MD",
    "massachusetts": "MA",
    "michigan": "MI",
    "minnesota": "MN",
    "mississippi": "MS",
    "missouri": "MO",
    "montana": "MT",
    "nebraska": "NE",
    "nevada": "NV",
    "new hampshire": "NH",
    "new jersey": "NJ",
    "new mexico": "NM",
    "new york": "NY",
    "north carolina": "NC",
    "north dakota": "ND",
    "ohio": "OH",
    "oklahoma": "OK",
    "oregon": "OR",
    "pennsylvania": "PA",
    "rhode island": "RI",
    "south carolina": "SC",
    "south dakota": "SD",
    "tennessee": "TN",
    "texas": "TX",
    "utah": "UT",
    "vermont": "VT",
    "virginia": "VA",
    "washington": "WA",
    "west virginia": "WV",
    "wisconsin": "WI",
    "wyoming": "WY",
}
_STATE_CODES: frozenset[str] = frozenset(US_STATES.values())

_COUNTRY_ALIASES: dict[str, str] = {
    "us": "US",
    "usa": "US",
    "u.s.": "US",
    "u.s.a.": "US",
    "united states": "US",
    "united states of america": "US",
    "america": "US",
    "uk": "GB",
    "united kingdom": "GB",
    "great britain": "GB",
    "england": "GB",
    "canada": "CA",
    "india": "IN",
    "germany": "DE",
    "france": "FR",
    "ireland": "IE",
    "netherlands": "NL",
    "spain": "ES",
    "poland": "PL",
    "australia": "AU",
    "singapore": "SG",
    "israel": "IL",
    "japan": "JP",
    "brazil": "BR",
    "mexico": "MX",
    "portugal": "PT",
    "sweden": "SE",
}

_REMOTE = re.compile(
    r"\b(remote|work from home|wfh|distributed|anywhere|virtual|telecommut\w*)\b", re.I
)
_HYBRID = re.compile(r"\b(hybrid|flex(?:ible)? (?:work|office)|\d\s*days? (?:in|per|a)\b)", re.I)
_ONSITE = re.compile(r"\b(on[\s\-]?site|onsite|in[\s\-]?office|in[\s\-]?person)\b", re.I)

# Strings that carry no place at all.
_EMPTY_TOKENS: frozenset[str] = frozenset(
    {"", "n/a", "na", "none", "various", "multiple locations", "flexible", "tbd", "-"}
)


def detect_remote_type(*texts: str | None, hint: bool | None = None) -> RemoteType:
    """Classify the work arrangement from any strings that might say.

    ``hint`` is an explicit boolean a source provided, which outranks text when
    it says remote, because a source that has a dedicated field is more reliable
    than a location string. It does not outrank an explicit hybrid mention.
    """
    blob = " ".join(t for t in texts if t)
    if _HYBRID.search(blob):
        return RemoteType.HYBRID
    if hint is True:
        return RemoteType.REMOTE
    if _REMOTE.search(blob):
        return RemoteType.REMOTE
    if _ONSITE.search(blob):
        return RemoteType.ONSITE
    return RemoteType.UNSPECIFIED


def _canonical_state(token: str) -> str | None:
    t = token.strip().rstrip(".").casefold()
    if t in US_STATES:
        return US_STATES[t]
    upper = token.strip().rstrip(".").upper()
    if upper in _STATE_CODES:
        return upper
    return None


def _canonical_country(token: str) -> str | None:
    t = token.strip().rstrip(".").casefold()
    if t in _COUNTRY_ALIASES:
        return _COUNTRY_ALIASES[t]
    upper = token.strip().upper()
    if len(upper) == 2 and upper.isalpha() and upper not in _STATE_CODES:
        return upper
    return None


def parse_location(
    raw: str | None,
    *,
    remote_hint: bool | None = None,
    extra_text: str | None = None,
    city: str | None = None,
    state: str | None = None,
    country: str | None = None,
) -> Location:
    """Build a Location, preferring explicit structured fields when a source has them."""
    remote_type = detect_remote_type(raw, extra_text, hint=remote_hint)

    if city or state or country:
        return Location(
            raw=raw,
            city=_clean_component(city),
            state=_canonical_state(state) if state else _clean_component(state),
            country=_canonical_country(country) if country else None,
            remote_type=remote_type,
        )

    if raw is None or raw.strip().casefold() in _EMPTY_TOKENS:
        return Location(raw=raw, remote_type=remote_type)

    text = strip_accents(raw)
    # Drop parenthetical arrangement notes before splitting on commas.
    text = re.sub(r"[\(\[][^\)\]]*[\)\]]", " ", text)
    text = _REMOTE.sub(" ", text)
    text = _HYBRID.sub(" ", text)
    text = _ONSITE.sub(" ", text)
    # Sources join several offices with slashes or semicolons. Take the first,
    # and keep the whole string in ``raw`` so nothing is lost.
    text = re.split(r"[;/]| or |\band\b", text, maxsplit=1)[0]
    parts = [_WS.sub(" ", p).strip(" ,-") for p in text.split(",")]
    parts = [p for p in parts if p and p.casefold() not in _EMPTY_TOKENS]

    if not parts:
        return Location(raw=raw, remote_type=remote_type)

    out_city: str | None = None
    out_state: str | None = None
    out_country: str | None = None

    tail = parts[-1]
    if (code := _canonical_country(tail)) and len(parts) >= 2:
        out_country = code
        parts = parts[:-1]
        tail = parts[-1] if parts else ""

    if parts:
        if (st := _canonical_state(parts[-1])) is not None:
            out_state = st
            out_country = out_country or "US"
            parts = parts[:-1]
        elif len(parts) == 1 and (code := _canonical_country(parts[0])) is not None:
            out_country = code
            parts = []

    if parts:
        out_city = _clean_component(parts[0])

    return Location(
        raw=raw,
        city=out_city,
        state=out_state,
        country=out_country,
        remote_type=remote_type,
    )


def _clean_component(value: str | None) -> str | None:
    if not value:
        return None
    cleaned = _WS.sub(" ", strip_accents(value)).strip(" ,-")
    if not cleaned or cleaned.casefold() in _EMPTY_TOKENS:
        return None
    return cleaned.title() if cleaned.islower() or cleaned.isupper() else cleaned
