"""Company URL Finder processor (Phase 2 · Business Intelligence).

Port of the reference implementation `vinut007/Bing-Company-url-finder`
(`newenrich.py`), adapted for FIDLEADS in **no-browser mode**:

1. **Bing Maps overlay API** (primary) — plain HTTP GET to
   `bing.com/maps/overlaybfpr`, parses the `website` field out of the
   listing's `data-entity` JSON / raw JSON blobs.
2. **Wikidata official website (P856)** — the free Wikidata API (with
   the descriptive User-Agent Wikimedia requires) supplies the entity's
   official website; a **near-exact label match** (≥0.85 similarity)
   outranks a search hit so subsidiaries never displace the corporate
   site. The reference's browser-only Google Maps path is not ported.
3. **Bing web search top-3** — plain HTTP GET to `bing.com/search`,
   extracts the first organic results, decodes `bing.com/ck/a`
   redirect wrappers and picks the best domain match with the
   reference's `score_domain` heuristic (token coverage,
   legal-suffix stripping, geo-token damping, initials matching).
   Retried once with an `official website` query escalation, because
   Bing serves decoy SERPs to datacenter IPs for some queries.
4. Directory/social domains (BAD_DOMAINS) are never accepted.

The browser-only paths of the reference (rendered Maps page, Google
Maps fallback) are intentionally not ported — this tool never launches
a browser. Result URLs are *not* fetched (SSRF surface is nil); only
fixed bing.com endpoints are requested, with polite per-record delays.
"""
from __future__ import annotations

import base64
import difflib
import html
import json
import random
import re
import time
from typing import Any
from urllib.parse import parse_qs, quote, urlparse

import requests

from app.core.config import settings
from app.engine.processors import register_processor

# Testable endpoint templates (tests monkeypatch these to a fixture server).
OVERLAY_URL = "https://www.bing.com/maps/overlaybfpr?q={q}"
SEARCH_URL = "https://www.bing.com/search?q={q}&count=10&setlang=en"
WIKIDATA_API = "https://www.wikidata.org/w/api.php"

# Wikimedia requires a descriptive User-Agent; browser-spoofed UAs get 429.
WIKIDATA_UA = (
    "FIDLEADS/1.0 (company-url-finder; contact: support@fidleads.app) python-requests"
)

# Backoff window (seconds) before retrying a 429/403 overlay response.
_RETRY_WAIT = (3.0, 6.0)

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
)

OVERLAY_HEADERS = {
    "User-Agent": UA,
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
    "Referer": "https://www.bing.com/maps",
}

SEARCH_HEADERS = {
    "User-Agent": UA,
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
    "Referer": "https://www.bing.com/",
}

# --------------------------------------------------------------------------
# domain rules (ported from newenrich.py)
# --------------------------------------------------------------------------

BAD_DOMAINS = {
    "bing.com", "microsoft.com", "google.com", "googleusercontent.com",
    "facebook.com", "linkedin.com", "twitter.com", "x.com", "instagram.com",
    "yelp.com", "tripadvisor.com", "yellowpages.com", "cybozu.com",
    "wikipedia.org", "googlemaps.com", "g.co", "goo.gle",
    "dnb.com", "bloomberg.com", "emis.com", "companyhouse.de", "sgpgrid.com",
    "info-clipper.com", "abncheck.com", "opencorporates.com", "zoominfo.com",
    "craft.co", "crunchbase.com", "glassdoor.com", "indeed.com", "owler.com",
    "rocketreach.co", "apollo.io", "youtube.com", "vimeo.com",
    "amazon.com", "ebay.com",
    "indiatimes.com", "economictimes.com", "indiamart.com", "zaubacorp.com",
    "justdial.com", "tradeindia.com", "kompass.com",
}

LEGAL_SUFFIXES = {
    "gmbh", "ltd", "limited", "inc", "incorporated", "llc", "plc", "corp",
    "corporation", "co", "company", "berhad", "sdn", "bhd", "pvt", "private",
    "sa", "sarl", "sas", "pty", "bv", "ag", "kg", "ev", "ug", "ohg", "ltda",
    "lda", "nv", "ab", "as", "aps", "spa", "srl", "sro", "doo", "kft", "oy",
    "pte", "holdings", "holding", "group", "partners",
}

GEO_TOKENS = {
    "india", "indian", "germany", "german", "brazil", "brazilian", "france",
    "french", "japan", "japanese", "malaysia", "malaysian", "denmark",
    "danish", "australia", "australian", "italy", "italian", "hong", "kong",
    "china", "chinese", "switzerland", "swiss", "canada", "canadian", "usa",
    "america", "american", "mexico", "mexican", "spain", "spanish", "uk",
    "england", "english", "britain", "british", "russia", "russian",
    "korea", "korean",
}


def ok_domain(url: str) -> bool:
    try:
        host = urlparse(url).netloc.lower()
    except Exception:  # noqa: BLE001
        return False
    host = re.sub(r"^www\.", "", host)
    if not host or host in BAD_DOMAINS:
        return False
    for bad in BAD_DOMAINS:
        if host == bad or host.endswith("." + bad):
            return False
    return True


def truncate_to_base_domain(url: str) -> str:
    """scheme + netloc + '/' (drops paths/queries/fragments)."""
    try:
        parsed = urlparse(url)
        if parsed.scheme and parsed.netloc:
            return f"{parsed.scheme}://{parsed.netloc}/"
    except Exception:  # noqa: BLE001
        pass
    return url


def clean_website(url: str | None) -> str | None:
    if not url:
        return None
    url = url.strip()
    if url.lower().startswith("http"):
        return truncate_to_base_domain(url)
    return None


def extract_core_domain(host: str) -> str:
    host = host.lower().strip()
    host = re.sub(r"^www\.", "", host).split(":")[0].split("/")[0]
    if not host:
        return ""
    parts = host.split(".")
    if len(parts) == 1:
        return parts[0]
    if len(parts) == 2:
        return parts[0]
    two_level_suffixes = {
        "co", "com", "net", "org", "ac", "gov", "edu", "ne", "or", "ltd", "plc",
    }
    if len(parts[-1]) == 2 and parts[-2] in two_level_suffixes and len(parts) >= 3:
        return parts[-3]
    return parts[-2]


def tokenize_company(name: str) -> list[str]:
    if not name:
        return []
    name = name.lower()
    name = re.sub(r"[^0-9a-z\u00c0-\u024f]+", " ", name)
    tokens = name.split()
    filtered = [t for t in tokens if len(t) >= 2 and t not in LEGAL_SUFFIXES]
    if not filtered:
        filtered = [t for t in tokens if len(t) >= 2]
    return filtered


def score_domain(company_name: str, url: str) -> float:
    """How well the URL's domain matches the company name (0.0 - 1.0)."""
    if not company_name or not url:
        return 0.0
    try:
        host = urlparse(url).netloc.lower()
    except Exception:  # noqa: BLE001
        return 0.0
    host = re.sub(r"^www\.", "", host).split(":")[0]
    if not host:
        return 0.0
    core = extract_core_domain(host)
    if not core:
        return 0.0
    core = core.lower()
    host_nodot = host.replace(".", "").replace("-", "")
    tokens = tokenize_company(company_name)
    if not tokens:
        return 0.0
    company_concat = "".join(tokens)
    matched_geo_only = True
    best_sub_score = 0.0
    core_parts = re.split(r"[-_]+", core)
    for tok in tokens:
        is_geo = tok in GEO_TOKENS
        if len(tok) >= 3 and tok in core:
            if not is_geo:
                matched_geo_only = False
            if len(tok) >= 5 and len(tok) / len(core) >= 0.4:
                best_sub_score = max(best_sub_score, 0.93)
            else:
                best_sub_score = max(best_sub_score, 0.87)
        if len(core) >= 4 and core in tok:
            if not is_geo:
                matched_geo_only = False
            best_sub_score = max(best_sub_score, 0.86)
        if len(tok) >= 3 and any(tok == cp or tok in cp for cp in core_parts):
            if not is_geo:
                matched_geo_only = False
            best_sub_score = max(best_sub_score, 0.88)
    if best_sub_score > 0:
        if matched_geo_only and len(tokens) > 1:
            return 0.35
        return best_sub_score
    if 2 <= len(core) <= 4:
        initials = "".join(t[0] for t in tokens if t)
        if core == initials[: len(core)]:
            return 0.90
        if core == initials:
            return 0.92
        if tokens and core == tokens[0][: len(core)] and len(core) >= 2:
            return 0.65
    host_for_coverage = host_nodot
    matches = 0
    geo_matches = 0
    for tok in tokens:
        if len(tok) >= 3 and tok in host_for_coverage:
            matches += 1
            if tok in GEO_TOKENS:
                geo_matches += 1
        elif len(tok) >= 3 and any(tok in part for part in core_parts):
            matches += 1
            if tok in GEO_TOKENS:
                geo_matches += 1
    if matches > 0 and matches == geo_matches and len(tokens) > 1:
        coverage = 0
    else:
        effective_matches = (
            matches - geo_matches if (matches - geo_matches) > 0 else matches
        )
        if matches == geo_matches:
            coverage = matches / len(tokens) * 0.4
        else:
            coverage = (
                effective_matches
                / len([t for t in tokens if t not in GEO_TOKENS])
                if any(t not in GEO_TOKENS for t in tokens)
                else matches / len(tokens)
            )
    if coverage >= 0.5:
        return 0.78 + coverage * 0.15
    if coverage >= 0.33 and len(tokens) >= 3:
        return 0.62 + coverage * 0.2
    ratio_core = difflib.SequenceMatcher(None, company_concat, core).ratio()
    ratio_host = difflib.SequenceMatcher(None, company_concat, host_nodot).ratio()
    ratio = max(ratio_core, ratio_host)
    if coverage > 0:
        ratio = max(ratio, coverage * 0.7)
    return ratio


def pick_best_url(company_name: str, urls: list[str], threshold: float = 0.5) -> tuple[str | None, float]:
    if not urls:
        return None, 0.0
    scored: list[tuple[float, str]] = []
    for u in urls:
        if not u or not ok_domain(u):
            continue
        if "bing.com" in u or "microsoft.com" in u:
            continue
        scored.append((score_domain(company_name, u), u))
    if not scored:
        return None, 0.0
    scored.sort(reverse=True)
    best_score, best_url = scored[0]
    if best_score < threshold:
        return None, best_score
    return truncate_to_base_domain(best_url), best_score


def decode_bing_href(href: str) -> str:
    """Decode bing.com/ck/a?u=a1<base64> redirect wrappers."""
    if not href:
        return href
    href = html.unescape(href)
    if "bing.com/ck/a" not in href:
        return href
    try:
        qs = parse_qs(urlparse(href).query)
        u = (qs.get("u") or [None])[0]
        if not u:
            return href
        if len(u) >= 2 and u[0] == "a" and u[1].isdigit():
            u = u[2:]
        u += "=" * (-len(u) % 4)
        decoded = base64.b64decode(u, altchars=b"-_").decode("utf-8", errors="replace")
        if decoded.startswith("http"):
            return decoded
    except Exception:  # noqa: BLE001
        pass
    return href


def name_ratio(a: str, b: str) -> float:
    """Similarity between two company names (0.0 - 1.0).

    Compares both the raw strings and legal-suffix-stripped token forms
    ("Reliance Industries" vs "Reliance Industries Limited" -> 1.0), so a
    corporate entity label is recognized as an exact match.
    """
    raw = difflib.SequenceMatcher(None, a.lower().strip(), b.lower().strip()).ratio()
    ta, tb = " ".join(tokenize_company(a)), " ".join(tokenize_company(b))
    if ta and tb:
        raw = max(raw, difflib.SequenceMatcher(None, ta, tb).ratio())
    return raw


# --------------------------------------------------------------------------
# lookups (plain HTTP — no browser)
# --------------------------------------------------------------------------


def _session() -> requests.Session:
    s = requests.Session()
    if settings.PROXY_URL:
        s.proxies = {"http": settings.PROXY_URL, "https": settings.PROXY_URL}
    return s


def bing_overlay_lookup(
    session: requests.Session, query: str, timeout: float
) -> tuple[str, str, str, bool]:
    """Bing Maps overlay API -> (place_name, website, source, rate_limited)."""
    url = OVERLAY_URL.format(q=quote(query))
    rate_limited = False
    for attempt in range(2):
        try:
            r = session.get(url, headers=OVERLAY_HEADERS, timeout=(4.0, timeout))
        except requests.exceptions.RequestException:
            time.sleep(1)
            continue
        if r.status_code in (429, 403):
            rate_limited = True
            if attempt == 0:
                time.sleep(random.uniform(*_RETRY_WAIT))
                continue
            return "", "", "", True
        if not r.status_code < 400:
            time.sleep(1)
            continue
        txt = html.unescape(r.text)
        # Method 1: direct website JSON in the payload.
        m = re.search(r'"website"\s*:\s*"(http[^"]+)"', txt)
        if m:
            site = clean_website(m.group(1))
            if site and ok_domain(site):
                name = ""
                seg = txt[max(0, m.start() - 3000) : m.start()]
                nm = re.findall(r'"title"\s*:\s*"([^"]+)"', seg)
                if nm:
                    name = html.unescape(nm[-1])
                else:
                    nm2 = re.findall(r'"name"\s*:\s*"([^"]+)"', seg)
                    if nm2:
                        name = html.unescape(nm2[-1])
                return name, site, "bing_maps", False
        # Method 2: data-entity attribute blobs (multiple listings).
        raw_entities = re.findall(r'data-entity="([^"]+)"', r.text)
        if not raw_entities:
            raw_entities = re.findall(r"data-entity='([^']+)'", txt)
        for ent_raw in raw_entities[:5]:
            try:
                d = json.loads(html.unescape(ent_raw))
                ent = d.get("entity") or {}
                site_cand = (ent.get("website") or "").strip()
                if site_cand.startswith("http") and ok_domain(site_cand):
                    return (
                        (ent.get("title") or ent.get("name") or "").strip(),
                        clean_website(site_cand) or "",
                        "bing_maps",
                        False,
                    )
            except Exception:  # noqa: BLE001
                continue
        return "", "", "", False
    return "", "", "", rate_limited


def bing_search_urls(
    session: requests.Session, query: str, timeout: float
) -> tuple[list[str], bool]:
    """Bing web search -> top-3 organic URLs, rate_limited flag."""
    url = SEARCH_URL.format(q=quote(query))
    try:
        r = session.get(url, headers=SEARCH_HEADERS, timeout=(4.0, timeout))
    except requests.exceptions.RequestException:
        return [], False
    if not r.status_code < 400:
        return [], r.status_code in (429, 403)
    txt = r.text
    if "Our systems have detected unusual traffic" in txt:
        return [], True
    urls: list[str] = []
    blocks = re.findall(r'<li class="b_algo[^>]*>.*?</li>', txt, flags=re.S)
    for b in blocks:
        m = re.search(r'<a[^>]+href="(https?://[^"]+)"', b)
        if not m:
            continue
        href = html.unescape(m.group(1)).replace("&amp;", "&")
        decoded = decode_bing_href(href)
        if "bing.com" in decoded:
            continue
        if decoded.startswith("http") and ok_domain(decoded):
            urls.append(decoded)
        if len(urls) >= 3:
            break
    if not urls:
        for m in re.finditer(r'href="(https?://[^"]+)"', txt):
            href = html.unescape(m.group(1))
            if "bing.com" in href or "microsoft.com" in href:
                continue
            decoded = decode_bing_href(href)
            if decoded.startswith("http") and decoded not in urls and ok_domain(decoded):
                urls.append(decoded)
            if len(urls) >= 3:
                break
    return urls[:3], False


def wikidata_lookup(
    session: requests.Session, name: str, timeout: float
) -> tuple[str | None, str, float]:
    """Wikidata P856 (official website) -> (url, entity_label, label_ratio)."""
    headers = {"User-Agent": WIKIDATA_UA, "Accept": "application/json"}
    try:
        r = session.get(
            WIKIDATA_API,
            params={
                "action": "wbsearchentities",
                "search": name,
                "language": "en",
                "format": "json",
                "limit": 3,
                "type": "item",
            },
            headers=headers,
            timeout=(4.0, timeout),
        )
        if r.status_code != 200:
            return None, "", 0.0
        hits = r.json().get("search", [])
        ids = [h["id"] for h in hits]
        if not ids:
            return None, "", 0.0
        r2 = session.get(
            WIKIDATA_API,
            params={
                "action": "wbgetentities",
                "ids": "|".join(ids),
                "props": "claims|labels",
                "languages": "en",
                "format": "json",
            },
            headers=headers,
            timeout=(4.0, timeout),
        )
        if r2.status_code != 200:
            return None, "", 0.0
        entities = r2.json().get("entities", {})
        for qid in ids:
            ent = entities.get(qid) or {}
            label = ((ent.get("labels") or {}).get("en") or {}).get("value", "")
            for stmt in (ent.get("claims") or {}).get("P856", []):
                try:
                    v = stmt["mainsnak"]["datavalue"]["value"]
                except (KeyError, TypeError):
                    continue
                if isinstance(v, str) and v.startswith("http") and ok_domain(v):
                    ratio = name_ratio(name, label)
                    return truncate_to_base_domain(v), label, ratio
        return None, "", 0.0
    except (requests.exceptions.RequestException, ValueError):
        return None, "", 0.0


# --------------------------------------------------------------------------
# processor entry point
# --------------------------------------------------------------------------


def _clamp(v: Any, lo: float, hi: float, default: float) -> float:
    try:
        val = float(v)
    except (TypeError, ValueError):
        return default
    return max(lo, min(hi, val))


@register_processor("company_url_finder")
def process_company_url(row: dict[str, Any], config: dict[str, Any]) -> dict[str, Any]:
    """One record = one company name. Returns the output row."""
    input_column = config.get("input_column", "company_name")
    company = str(row.get(input_column) or "").strip()

    threshold = _clamp(config.get("threshold", 0.55), 0.0, 1.0, 0.55)
    min_match = _clamp(config.get("min_match", 0.7), 0.0, 1.0, 0.7)
    delay = _clamp(config.get("delay_ms", 500), 0.0, 5000.0, 500) / 1000.0
    timeout = _clamp(config.get("timeout", 15), 3.0, 60.0, 15.0)
    use_search = bool(config.get("use_search_fallback", True))
    use_wikidata = bool(config.get("use_wikidata", True))

    out = dict(row)
    if not company or company.upper() == "NULL":
        out.update(url="", score="", match="", source="", status="NO COMPANY NAME")
        return out

    session = _session()
    try:
        name, site, source, rate_limited = bing_overlay_lookup(session, company, timeout)
        # Wikidata runs even when search may hit: a near-exact entity label
        # (e.g. "Reliance Industries" -> ril.com) beats a subsidiary page
        # that merely scores well on domain tokens.
        wd_url, wd_ratio = None, 0.0
        if not site and use_wikidata:
            wd_url, _label, wd_ratio = wikidata_lookup(session, company, timeout)
        search_site = None
        if not site and use_search:
            urls, rl = bing_search_urls(session, company, timeout)
            rate_limited = rate_limited or rl
            search_site, _ = (
                pick_best_url(company, urls, threshold) if urls else (None, 0.0)
            )
            if not search_site:
                # Bing feeds decoy SERPs to datacenter IPs for some queries;
                # the escalated query usually comes back real.
                urls2, rl2 = bing_search_urls(
                    session, f"{company} official website", timeout
                )
                rate_limited = rate_limited or rl2
                search_site, _ = (
                    pick_best_url(company, urls2, threshold) if urls2 else (None, 0.0)
                )
        if not site:
            if wd_url and wd_ratio >= 0.85:
                site, source = wd_url, "wikidata"
            elif search_site:
                site, source = search_site, "bing_search"
            elif wd_url and (
                wd_ratio >= 0.6 or score_domain(company, wd_url) >= threshold
            ):
                # Accept a weaker Wikidata hit only when the entity label
                # matches the query or the domain itself matches — never
                # ship a wrong entity's website.
                site, source = wd_url, "wikidata"
        if site:
            score = score_domain(company, site)
            if source == "bing_maps":
                match = "high"
            elif source == "wikidata":
                match = "high" if (wd_ratio >= 0.7 or score >= min_match) else "low"
            else:
                match = "high" if score >= min_match else "low"
            out.update(
                url=site,
                score=round(score, 3),
                match=match,
                source=source,
                status="OK",
            )
        elif rate_limited:
            out.update(url="", score="", match="", source="", status="RATE LIMITED")
        else:
            out.update(url="", score="", match="", source="", status="NO RESULT")
    except Exception as exc:  # noqa: BLE001 - isolate one record
        out.update(url="", score="", match="", source="", status=f"ERROR: {type(exc).__name__}")
    finally:
        session.close()

    if delay > 0:
        time.sleep(random.uniform(delay * 0.6, delay * 1.4))
    return out
