"""URL canonicalization.

Two jobs. Strip the tracking parameters that make one apply URL look like four,
and rank apply URLs so the direct ATS link wins over an aggregator redirect.
Aggregator redirects expire, and an expired one drops you on a signup wall
weeks after the posting was worth applying to.
"""

from __future__ import annotations

import re
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

from shortlist.schema.enums import AtsVendor, SourceTier

# Removed from every URL. Case insensitive, prefix matched for the ad platforms
# that mint a new parameter every quarter.
_TRACKING_EXACT: frozenset[str] = frozenset(
    {
        "gh_src",
        "gh_jid_src",
        "lever-source",
        "lever-origin",
        "lever-via",
        "ashby_jid_src",
        "source",
        "src",
        "ref",
        "referrer",
        "referer",
        "trk",
        "trackingid",
        "trackingId",
        "refid",
        "rgtk",
        "jobpositionid",
        "applyflow",
        "from",
        "origin",
        "campaign",
        "medium",
        "channel",
        "recommended",
        "position",
        "pageNum",
        "eBP",
        "vjk",
        "jsa",
        "tk",
        "sessionid",
        "session_id",
        "cid",
        "iis",
        "iisn",
        "cf_chl_tk",
    }
)
_TRACKING_PREFIX: tuple[str, ...] = ("utm_", "hsa_", "fb", "gcl", "msclk", "mc_", "_hs")

# Parameters that identify the posting and must never be stripped.
_KEEP_ALWAYS: frozenset[str] = frozenset(
    {
        "gh_jid",
        "jid",
        "id",
        "jobid",
        "job_id",
        "ashby_jid",
        "shortcode",
        "posting_id",
        "req",
        "reqid",
        "requisitionid",
        "oid",
        "pid",
        "vacancy",
        "lang",
        "jobfamilygroupid",
    }
)

_ATS_HOST_PATTERNS: tuple[tuple[AtsVendor, re.Pattern[str]], ...] = (
    (AtsVendor.GREENHOUSE, re.compile(r"(^|\.)(greenhouse\.io|grnh\.se)$", re.I)),
    (AtsVendor.LEVER, re.compile(r"(^|\.)(lever\.co|hire\.lever\.co)$", re.I)),
    (AtsVendor.ASHBY, re.compile(r"(^|\.)ashbyhq\.com$", re.I)),
    (AtsVendor.WORKABLE, re.compile(r"(^|\.)workable\.com$", re.I)),
    (AtsVendor.SMARTRECRUITERS, re.compile(r"(^|\.)smartrecruiters\.com$", re.I)),
    (AtsVendor.RECRUITEE, re.compile(r"(^|\.)recruitee\.com$", re.I)),
    (AtsVendor.BAMBOOHR, re.compile(r"(^|\.)bamboohr\.com$", re.I)),
    (
        AtsVendor.WORKDAY,
        re.compile(r"(^|\.)(myworkdayjobs\.com|workday\.com|wd\d+\.myworkdaysite\.com)$", re.I),
    ),
    (AtsVendor.ICIMS, re.compile(r"(^|\.)icims\.com$", re.I)),
    (AtsVendor.TALEO, re.compile(r"(^|\.)(taleo\.net|tbe\.taleo\.net)$", re.I)),
)

_AGGREGATOR_HOSTS = re.compile(
    r"(^|\.)(adzuna\.[a-z.]+|indeed\.com|linkedin\.com|glassdoor\.[a-z.]+|"
    r"ziprecruiter\.com|dice\.com|builtin\.com|wellfound\.com|angel\.co|"
    r"remoteok\.com|remotive\.com|himalayas\.app|arbeitnow\.com|jooble\.org|"
    r"simplyhired\.com|talent\.com|lensa\.com|jobs2careers\.com)$",
    re.I,
)


def canonicalize_url(raw: str) -> str:
    """Strip tracking noise, normalize the host, keep everything identifying."""
    if not raw:
        return raw
    value = raw.strip()
    if value.startswith("//"):
        value = "https:" + value
    if not value.lower().startswith(("http://", "https://")):
        value = "https://" + value

    parsed = urlparse(value)
    scheme = "https" if parsed.scheme in ("http", "https") else parsed.scheme
    netloc = parsed.netloc.lower()
    if netloc.endswith(":443"):
        netloc = netloc[:-4]
    if netloc.endswith(":80"):
        netloc = netloc[:-3]

    kept: list[tuple[str, str]] = []
    for key, val in parse_qsl(parsed.query, keep_blank_values=False):
        lowered = key.lower()
        if lowered in {k.lower() for k in _KEEP_ALWAYS}:
            kept.append((key, val))
            continue
        if lowered in {t.lower() for t in _TRACKING_EXACT}:
            continue
        if any(lowered.startswith(p.lower()) for p in _TRACKING_PREFIX):
            continue
        kept.append((key, val))

    path = parsed.path.rstrip("/") or "/"
    return urlunparse((scheme, netloc, path, "", urlencode(kept, doseq=True), ""))


def detect_ats(url: str) -> AtsVendor:
    """Which ATS an apply URL belongs to, by host then by path.

    Host first because it is unambiguous. Path second because some employers
    proxy an ATS behind their own domain and leave the path shape intact.
    """
    if not url:
        return AtsVendor.UNKNOWN
    host = urlparse(canonicalize_url(url)).netloc.lower()
    for vendor, pattern in _ATS_HOST_PATTERNS:
        if pattern.search(host):
            return vendor
    path = urlparse(canonicalize_url(url)).path.lower()
    path_hints: tuple[tuple[AtsVendor, str], ...] = (
        (AtsVendor.GREENHOUSE, "/embed/job_app"),
        (AtsVendor.GREENHOUSE, "/boards/"),
        (AtsVendor.LEVER, "/lever/"),
        (AtsVendor.WORKDAY, "/job/"),
        (AtsVendor.ICIMS, "/jobs/search"),
    )
    for vendor, hint in path_hints:
        if hint in path:
            return vendor
    return AtsVendor.UNKNOWN


def is_aggregator_url(url: str) -> bool:
    host = urlparse(canonicalize_url(url)).netloc.lower()
    return bool(_AGGREGATOR_HOSTS.search(host))


def apply_url_rank(url: str, source_tier: SourceTier) -> int:
    """Lower is better. Used to choose one apply URL among several sightings.

    A direct ATS URL outranks everything, whatever source carried it. An
    aggregator host outranks nothing. This is the rule that keeps the system
    from sending the user to an expired redirect.
    """
    if detect_ats(url) is not AtsVendor.UNKNOWN:
        return 0
    if is_aggregator_url(url):
        return 3
    return {
        SourceTier.ATS: 1,
        SourceTier.COMPANY_SITE: 1,
        SourceTier.AGGREGATOR: 3,
        SourceTier.EMAIL_ALERT: 4,
    }.get(source_tier, 2)


def domain_of(url: str) -> str | None:
    host = urlparse(canonicalize_url(url)).netloc.lower().removeprefix("www.")
    return host or None
