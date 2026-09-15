"""Which ATS is this, and how sure are we.

URL pattern first, DOM signature second, in that order and for a reason. The
URL is available before the page loads, costs nothing, and is right most of the
time. The DOM signature is what catches the other case, which is more common
than it sounds: an embedded Greenhouse or Lever form on an employer's own
careers domain has a URL that says nothing at all.

Detection returns a confidence rather than a boolean. A URL match plus a DOM
match is certain; a DOM match alone on a page whose URL says nothing is likely;
one weak signal is a guess. The fill driver treats anything below ``LIKELY`` as
unknown and flags the application rather than filling a form it half recognises.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import IntEnum
from urllib.parse import urlparse

from shortlist.browser.fieldmap import AtsFieldMap
from shortlist.schema.enums import AtsVendor


class Confidence(IntEnum):
    UNKNOWN = 0
    GUESS = 1
    LIKELY = 2
    CERTAIN = 3


@dataclass(frozen=True, slots=True)
class Detection:
    vendor: AtsVendor
    confidence: Confidence
    matched_url_patterns: tuple[str, ...] = ()
    matched_dom_signatures: tuple[str, ...] = ()
    reason: str = ""

    @property
    def usable(self) -> bool:
        """Confident enough to fill, and with a map that can fill anything."""
        return self.confidence >= Confidence.LIKELY and self.vendor is not AtsVendor.UNKNOWN


UNKNOWN = Detection(AtsVendor.UNKNOWN, Confidence.UNKNOWN, reason="nothing matched")

# Hosts whose presence in a URL says which vendor without any page content.
# Kept as a check on the YAML rather than as a second source of truth: every
# entry here must also appear in that vendor's map, and a test asserts it.
_STRONG_HOST = re.compile(
    r"(boards|job-boards)\.greenhouse\.io|jobs\.lever\.co|jobs\.ashbyhq\.com"
    r"|apply\.workable\.com|jobs\.smartrecruiters\.com|myworkdayjobs\.com"
)


def detect_from_url(url: str, maps: dict[AtsVendor, AtsFieldMap]) -> Detection:
    """Vendor from the URL alone, before anything has loaded."""
    lowered = (url or "").casefold()
    if not lowered:
        return UNKNOWN

    host = (urlparse(lowered).netloc or lowered).casefold()
    best: Detection = UNKNOWN
    for vendor, field_map in maps.items():
        matched = tuple(p for p in field_map.url_patterns if p.casefold() in lowered)
        if not matched:
            continue
        strong = bool(_STRONG_HOST.search(host))
        confidence = Confidence.LIKELY if strong else Confidence.GUESS
        candidate = Detection(
            vendor=vendor,
            confidence=confidence,
            matched_url_patterns=matched,
            reason=f"url contains {', '.join(matched)}",
        )
        if candidate.confidence > best.confidence or (
            candidate.confidence == best.confidence
            and len(matched) > len(best.matched_url_patterns)
        ):
            best = candidate
    return best


def combine(url_hit: Detection, dom_hits: dict[AtsVendor, tuple[str, ...]]) -> Detection:
    """Fold the DOM evidence into the URL guess.

    Agreement raises confidence to certain. DOM evidence for a vendor the URL
    said nothing about is enough on its own, because that is exactly the
    embedded form case. Disagreement between a weak URL guess and a DOM
    signature resolves in favour of the DOM, since the page is the thing being
    filled.
    """
    present = {vendor: sigs for vendor, sigs in dom_hits.items() if sigs}

    if url_hit.vendor in present:
        return Detection(
            vendor=url_hit.vendor,
            confidence=Confidence.CERTAIN,
            matched_url_patterns=url_hit.matched_url_patterns,
            matched_dom_signatures=present[url_hit.vendor],
            reason=(
                f"url and page agree: {', '.join(url_hit.matched_url_patterns)} plus "
                f"{', '.join(present[url_hit.vendor])}"
            ),
        )

    if present:
        vendor, signatures = max(present.items(), key=lambda item: (len(item[1]), item[0]))
        conflicted = url_hit.vendor is not AtsVendor.UNKNOWN and url_hit.vendor != vendor
        reason = f"page markup matches {vendor}: {', '.join(signatures)}"
        if conflicted:
            reason += (
                f", while the url suggested {url_hit.vendor}. The page wins: an embedded form "
                f"sits on the employer's own domain."
            )
        return Detection(
            vendor=vendor,
            confidence=Confidence.CERTAIN if len(signatures) > 1 else Confidence.LIKELY,
            matched_url_patterns=url_hit.matched_url_patterns if not conflicted else (),
            matched_dom_signatures=signatures,
            reason=reason,
        )

    if url_hit.vendor is not AtsVendor.UNKNOWN:
        return Detection(
            vendor=url_hit.vendor,
            confidence=url_hit.confidence,
            matched_url_patterns=url_hit.matched_url_patterns,
            reason=(
                f"{url_hit.reason}, but nothing in the page markup confirmed it. "
                f"That usually means the form has not rendered yet, or it is in an iframe."
            ),
        )
    return UNKNOWN


def signature_selectors(maps: dict[AtsVendor, AtsFieldMap]) -> dict[AtsVendor, tuple[str, ...]]:
    """Every DOM signature to probe, by vendor. One query each, all in one pass."""
    return {vendor: field_map.dom_signatures for vendor, field_map in maps.items()}
