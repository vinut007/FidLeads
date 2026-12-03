"""Bing Map Business Finder processor (Phase 2 · Business Intelligence).

Combined tool (Option A): one run = discovery + contact extraction.

**Stage 1 — discovery.** Bing Maps REST ``LocalSearch``
(``dev.virtualearth.net/REST/v1/LocalSearch``) with a ``sessionKey``
scraped from ``bing.com/maps/search``. The legacy ``/overlaybfpr``
HTML endpoint the reference repo (vinut007/Bing-Company-url-finder)
used is dead as of this build, so the Maps UI's own REST endpoint is
the source. It returns at most ~5 entities per call and ignores
``offset``, so one search fans out over:

1. query variants — "<type> in <location>", "<type> <location>", and
   (when the location geocodes) the bare "<type>" constrained by the
   map view, and
2. a geographic grid — the geocoded bounding box as the full view,
   its 4 quadrants, then 16 sub-cells,

de-duplicating by (name, coordinates) until ``max_results`` (5-99)
unique businesses are collected. The ``Website`` field arrives as a
``bing.com/ck/a`` base64 wrapper and is decoded to the real URL.

**Stage 2 — contacts.** Every discovered website is crawled with the
Website Contact Finder engine (``web_contacts.scrape_url``): emails,
phone numbers and social links from the homepage + contact pages —
plain HTTP, no browser (the --no-browser mode).

One input record (a location) expands into N output rows (businesses).
"""
from __future__ import annotations

import re
import time
from typing import Any
from urllib.parse import quote, urlparse

import requests

from app.core.config import settings
from app.engine.processors import register_processor
from app.engine.processors.company_url_finder import (
    clean_website,
    decode_bing_href,
    ok_domain,
)
from app.engine.processors.web_contacts import HEADERS as SITE_HEADERS
from app.engine.processors.web_contacts import scrape_url

# Testable endpoint templates (tests monkeypatch these to a fixture server).
MAPS_PAGE_URL = "https://www.bing.com/maps/search?q={q}"
LOCALSEARCH_URL = "https://dev.virtualearth.net/REST/v1/LocalSearch"
GEOCODE_URL = "https://dev.virtualearth.net/REST/v1/Locations"

# LocalSearch honours maxResults<=25 (50 makes Bing answer with zero
# resources) and has no working offset — the query-variant x bbox-grid
# fan-out below is what gets past the ~5-results-per-call ceiling.
PAGE_SIZE = 25
MIN_RESULTS, MAX_RESULTS = 5, 99

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
)

MAPS_HEADERS = {
    "User-Agent": UA,
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
    "Referer": "https://www.bing.com/maps",
}
JSON_HEADERS = {**MAPS_HEADERS, "Accept": "application/json"}

# The Maps sessionKey is fetched once and reused across REST calls.
_KEY_CACHE: dict[str, Any] = {"key": "", "at": 0.0}
_KEY_TTL_SECS = 30 * 60

# Every output row ships this exact column set (CSV stays stable even
# when a row has no website / no contacts).
OUTPUT_COLUMNS = [
    "location",
    "business_type",
    "business_name",
    "address",
    "city",
    "region",
    "country",
    "phone",
    "website",
    "latitude",
    "longitude",
    "emails",
    "phones",
    "social_links",
    "pages_scraped",
    "contacts_status",
    "status",
]


def _clamp(v: Any, lo: float, hi: float, default: float) -> float:
    try:
        val = float(v)
    except (TypeError, ValueError):
        return default
    return max(lo, min(hi, val))


# --------------------------------------------------------------------------
# Bing Maps REST plumbing
# --------------------------------------------------------------------------


def session_key(
    session: requests.Session, timeout: float = 15.0, force: bool = False
) -> str:
    """Extract (and cache) the Maps ``sessionKey`` the REST API needs."""
    now = time.time()
    if (
        not force
        and _KEY_CACHE["key"]
        and now - float(_KEY_CACHE["at"]) < _KEY_TTL_SECS
    ):
        return str(_KEY_CACHE["key"])
    try:
        r = session.get(
            MAPS_PAGE_URL.format(q=quote("test")),
            headers=MAPS_HEADERS,
            timeout=(4.0, timeout),
        )
        key = ""
        if r.status_code < 400:
            m = re.search(r'"sessionKey"\s*:\s*"([^"]+)"', r.text)
            key = m.group(1) if m else ""
    except requests.RequestException:
        # Fetch failed: keep serving the previous key if we still hold one.
        return str(_KEY_CACHE["key"])
    _KEY_CACHE["key"] = key
    _KEY_CACHE["at"] = now
    return key


def geocode_bbox(
    session: requests.Session, location: str, key: str, timeout: float
) -> tuple[float, float, float, float] | None:
    """(min_lat, min_lon, max_lat, max_lon) for a place name, or None."""
    try:
        r = session.get(
            GEOCODE_URL,
            params={"query": location, "key": key, "o": "json", "maxResults": 1},
            headers=JSON_HEADERS,
            timeout=(4.0, timeout),
        )
        data = r.json()
    except (requests.RequestException, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    if data.get("authenticationResultCode") != "ValidCredentials":
        return None
    resources = ((data.get("resourceSets") or [{}])[0].get("resources") or [])
    if not resources:
        return None
    # Live Bing returns `bbox` as [south, west, north, east]; some
    # responses (and the test fixture) use a `boundingBox` dict instead.
    bb = resources[0].get("boundingBox")
    if isinstance(bb, dict):
        try:
            box = (
                float(bb["southLatitude"]),
                float(bb["westLongitude"]),
                float(bb["northLatitude"]),
                float(bb["eastLongitude"]),
            )
        except (KeyError, TypeError, ValueError):
            return None
    else:
        arr = resources[0].get("bbox") or []
        if len(arr) != 4:
            return None
        try:
            box = tuple(float(x) for x in arr)
        except (TypeError, ValueError):
            return None
    min_lat, min_lon, max_lat, max_lon = box
    # Widen degenerate boxes so the grid quadrants actually differ.
    mid_lat = (min_lat + max_lat) / 2
    mid_lon = (min_lon + max_lon) / 2
    if max_lat - min_lat < 0.1:
        min_lat, max_lat = mid_lat - 0.05, mid_lat + 0.05
    if max_lon - min_lon < 0.1:
        min_lon, max_lon = mid_lon - 0.05, mid_lon + 0.05
    return (round(min_lat, 6), round(min_lon, 6), round(max_lat, 6), round(max_lon, 6))


def local_search(
    session: requests.Session,
    query: str,
    key: str,
    timeout: float,
    view: str | None = None,
) -> tuple[list[dict[str, Any]], bool]:
    """One LocalSearch call -> (entities, auth_failed)."""
    params: dict[str, Any] = {
        "query": query,
        "maxResults": PAGE_SIZE,
        "key": key,
        "o": "json",
    }
    if view:
        params["userMapView"] = view
    try:
        r = session.get(
            LOCALSEARCH_URL, params=params, headers=JSON_HEADERS, timeout=(4.0, timeout)
        )
        data = r.json()
    except (requests.RequestException, ValueError):
        return [], False
    if not isinstance(data, dict):
        return [], False
    code = data.get("authenticationResultCode")
    if code in ("InvalidCredentials", "Denied"):
        return [], True  # caller refreshes the sessionKey and retries once
    if code != "ValidCredentials":
        return [], False
    return ((data.get("resourceSets") or [{}])[0].get("resources") or []), False


# --------------------------------------------------------------------------
# discovery fan-out (query variants x geographic grid)
# --------------------------------------------------------------------------


def _entity_key(ent: dict[str, Any]) -> tuple[str, tuple[str, ...]]:
    coords = (ent.get("point") or {}).get("coordinates") or []
    return (str(ent.get("name") or "").strip().lower(), tuple(str(c) for c in coords))


def _query_variants(business_type: str, location: str, has_bbox: bool) -> list[str]:
    bt = " ".join((business_type or "").split())
    loc = " ".join((location or "").split())
    if bt and loc:
        out = [f"{bt} in {loc}", f"{bt} {loc}"]
        if has_bbox:
            # Only safe with a map view: without one the bare term would
            # return businesses from anywhere on earth.
            out.append(bt)
        return out
    if bt:
        return [bt]
    if loc:
        return [loc]
    return []


def _fmt_cell(min_lat: float, min_lon: float, max_lat: float, max_lon: float) -> str:
    return f"{min_lat:.6f},{min_lon:.6f},{max_lat:.6f},{max_lon:.6f}"


def _grid_views(
    bbox: tuple[float, float, float, float]
) -> tuple[str, list[str], list[str]]:
    """Full-area view, 4 quadrants, 16 sub-cells (userMapView strings)."""
    min_lat, min_lon, max_lat, max_lon = bbox
    mid_lat, mid_lon = (min_lat + max_lat) / 2, (min_lon + max_lon) / 2
    full = _fmt_cell(min_lat, min_lon, max_lat, max_lon)
    quads = [
        _fmt_cell(min_lat, min_lon, mid_lat, mid_lon),
        _fmt_cell(min_lat, mid_lon, mid_lat, max_lon),
        _fmt_cell(mid_lat, min_lon, max_lat, mid_lon),
        _fmt_cell(mid_lat, mid_lon, max_lat, max_lon),
    ]
    lat_steps = [
        min_lat,
        (min_lat + mid_lat) / 2,
        mid_lat,
        (mid_lat + max_lat) / 2,
        max_lat,
    ]
    lon_steps = [
        min_lon,
        (min_lon + mid_lon) / 2,
        mid_lon,
        (mid_lon + max_lon) / 2,
        max_lon,
    ]
    sub = [
        _fmt_cell(lat_steps[i], lon_steps[j], lat_steps[i + 1], lon_steps[j + 1])
        for i in range(4)
        for j in range(4)
    ]
    return full, quads, sub


def _work_plan(
    variants: list[str], bbox: tuple[float, float, float, float] | None
) -> list[tuple[str, str | None]]:
    """(query, view) calls in priority order: breadth first, then grid depth."""
    if not bbox:
        return [(q, None) for q in variants]
    full, quads, sub = _grid_views(bbox)
    plan: list[tuple[str, str | None]] = [(q, full) for q in variants]
    plan += [(q, v) for v in quads for q in variants]
    plan += [(variants[0], v) for v in sub]
    return plan


def discover_businesses(
    session: requests.Session,
    location: str,
    business_type: str,
    max_results: int,
    delay: float,
    timeout: float,
) -> tuple[list[dict[str, Any]], str]:
    """Fan out LocalSearch over query variants x bbox grid -> (entities, err)."""
    key = session_key(session, timeout)
    if not key:
        return [], "session key unavailable"
    bbox = geocode_bbox(session, location, key, timeout)
    variants = _query_variants(business_type, location, bbox is not None)
    if not variants:
        return [], "nothing to search for (no location or business type)"

    plan = _work_plan(variants, bbox)
    seen: dict[tuple[str, tuple[str, ...]], dict[str, Any]] = {}
    for idx, (query, view) in enumerate(plan):
        if len(seen) >= max_results:
            break
        entities, auth_failed = local_search(session, query, key, timeout, view)
        if auth_failed:
            # sessionKey went stale mid-run: refresh once and retry the call.
            key = session_key(session, timeout, force=True)
            if key:
                entities, _ = local_search(session, query, key, timeout, view)
        for ent in entities:
            seen.setdefault(_entity_key(ent), ent)
            if len(seen) >= max_results:
                break
        if delay > 0 and len(seen) < max_results and idx < len(plan) - 1:
            time.sleep(delay)
    return list(seen.values()), ""


# --------------------------------------------------------------------------
# row shaping + stage 2 (contact crawl)
# --------------------------------------------------------------------------


def _fmt_phone(value: Any) -> str:
    if isinstance(value, dict):
        return str(value.get("formattedNumber") or value.get("value") or "").strip()
    return str(value or "").strip()


def _blank_row(
    base: dict[str, Any], location: str, business_type: str, status: str
) -> dict[str, Any]:
    out = dict(base)
    for col in OUTPUT_COLUMNS:
        out[col] = ""
    out["location"] = location
    out["business_type"] = business_type
    out["status"] = status
    return out


def _business_row(
    base: dict[str, Any],
    ent: dict[str, Any],
    location: str,
    business_type: str,
) -> dict[str, Any]:
    addr = ent.get("Address") or {}
    coords = (ent.get("point") or {}).get("coordinates") or []
    website = decode_bing_href(str(ent.get("Website") or "")).strip()
    if website and not website.lower().startswith("http"):
        website = ""  # not a URL — treat as no website
    if website:
        website = clean_website(website) or website
        # Bing substitutes its own link when a listing has no website.
        host = urlparse(website).netloc.lower()
        if host.startswith("www."):
            host = host[4:]
        if host == "bing.com" or host.endswith(".bing.com"):
            website = ""

    out = dict(base)
    out.update(
        location=location,
        business_type=business_type,
        business_name=str(ent.get("name") or "").strip(),
        address=str(addr.get("formattedAddress") or "").strip(),
        city=str(addr.get("locality") or "").strip(),
        region=str(addr.get("adminDistrict") or "").strip(),
        country=str(addr.get("countryRegion") or "").strip(),
        phone=_fmt_phone(ent.get("PhoneNumber")),
        website=website,
        latitude=coords[0] if len(coords) > 0 else "",
        longitude=coords[1] if len(coords) > 1 else "",
        emails="",
        phones="",
        social_links="",
        pages_scraped="",
        contacts_status="",
        status="OK",
    )
    return out


def _fill_contacts(
    out_row: dict[str, Any], cfg: dict[str, Any], session: requests.Session
) -> None:
    """Stage 2: crawl the business website with the web_contacts engine."""
    try:
        scraped = scrape_url(out_row["website"], cfg, session)
    except Exception as exc:  # noqa: BLE001 - isolate one business
        out_row["contacts_status"] = f"ERROR: {type(exc).__name__}"
        return
    sep = " | "
    socials = scraped.get("socials") or {}
    out_row["emails"] = sep.join(scraped.get("emails") or [])
    out_row["phones"] = sep.join(scraped.get("phones") or [])
    out_row["social_links"] = sep.join(
        f"{label}: {u}" for label, urls in socials.items() for u in urls
    )
    out_row["pages_scraped"] = sep.join(scraped.get("pages") or [])
    out_row["contacts_status"] = scraped.get("status") or ""


# --------------------------------------------------------------------------
# processor entry point
# --------------------------------------------------------------------------


@register_processor("bing_business_finder")
def process_bing_business(
    row: dict[str, Any], config: dict[str, Any]
) -> list[dict[str, Any]]:
    """One record = one location -> N business rows (discovery + contacts)."""
    input_column = config.get("input_column", "location")
    location = str(row.get(input_column) or "").strip()
    business_type = " ".join(
        str(row.get("business_type") or config.get("business_type") or "").split()
    )
    max_results = int(_clamp(config.get("max_results", 10), MIN_RESULTS, MAX_RESULTS, 10))
    delay = _clamp(config.get("delay_ms", 700), 0.0, 5000.0, 700) / 1000.0
    timeout = _clamp(config.get("timeout", 10), 3.0, 60.0, 10.0)
    extract = bool(config.get("extract_contacts", True))
    scrape_cfg = {
        "max_pages": int(_clamp(config.get("max_pages", 3), 1, 10, 3)),
        "timeout": timeout,
        "max_secs": _clamp(config.get("max_secs", 25), 5.0, 120.0, 25.0),
        "guess": bool(config.get("guess", True)),
        "respect_robots": bool(config.get("respect_robots", False)),
        "browser_fallback": bool(config.get("browser_fallback", False)),
    }

    if not location:
        return [_blank_row(row, location, business_type, "SKIPPED (empty location)")]

    session = requests.Session()
    session.headers.update(MAPS_HEADERS)
    if settings.PROXY_URL:
        session.proxies = {"http": settings.PROXY_URL, "https": settings.PROXY_URL}
    site_session: requests.Session | None = None
    try:
        entities, err = discover_businesses(
            session, location, business_type, max_results, delay, timeout
        )
        if err:
            return [_blank_row(row, location, business_type, f"ERROR: {err}")]
        if not entities:
            return [_blank_row(row, location, business_type, "NO RESULTS")]
        if extract:
            site_session = requests.Session()
            site_session.headers.update(SITE_HEADERS)
            if settings.PROXY_URL:
                site_session.proxies = {
                    "http": settings.PROXY_URL,
                    "https": settings.PROXY_URL,
                }

        results: list[dict[str, Any]] = []
        for ent in entities:
            out_row = _business_row(row, ent, location, business_type)
            if not extract:
                out_row["contacts_status"] = "SKIPPED (extract_contacts off)"
            elif not out_row["website"]:
                out_row["contacts_status"] = "NO WEBSITE"
            elif not ok_domain(out_row["website"]):
                out_row["contacts_status"] = "SKIPPED (non-company domain)"
            else:
                _fill_contacts(out_row, scrape_cfg, site_session)
            results.append(out_row)
        return results
    except Exception as exc:  # noqa: BLE001 - isolate one record
        return [_blank_row(row, location, business_type, f"ERROR: {type(exc).__name__}")]
    finally:
        session.close()
        if site_session is not None:
            site_session.close()
