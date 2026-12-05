"""Lead Discovery data layer: public web search + public profile pages.

Three sources, cheapest first — none of them needs a login, cookie or
paid API key:

1. **Bing web search** (organic results) — the tools build queries from
   your own columns (name / company / title / location / industry) and
   read the public result index.
2. **Public LinkedIn profile pages** (`linkedin.com/in/...`) fetched
   anonymously. The public page itself carries the data: ``<title>``,
   ``og:title``, ``meta description`` and a schema.org ``Person``
   JSON-LD block with name, job title, employer and location. When
   LinkedIn refuses an anonymous request the caller reports
   ``BLOCKED`` / ``RATE LIMITED`` honestly — nothing is ever invented,
   and no login flow exists anywhere in this module.
3. **Company team / about pages** on the company's own domain — used
   for decision-maker extraction when a public page lists its people.

Every fetch passes the SSRF guard (``app.core.net_safety``) on every
redirect hop, and LinkedIn requests go through a global throttle so a
batch never hammers the edge host.
"""
from __future__ import annotations

import base64
import html as html_mod
import json
import queue
import random
import re
import threading
import time
from typing import Any
from urllib.parse import parse_qs, quote, urljoin, urlparse

import requests
from bs4 import BeautifulSoup

from app.core.config import settings
from app.core.net_safety import UnsafeURLError, assert_safe_url

# --------------------------------------------------------------------------
# constants
# --------------------------------------------------------------------------

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
)

HEADERS = {
    "User-Agent": UA,
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
    "Referer": "https://www.bing.com/",
}

# Anonymous profile fetch: no cookies, no session id, no login header.
PROFILE_HEADERS = {
    "User-Agent": UA,
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
    "Referer": "https://www.linkedin.com/",
    "Connection": "keep-alive",
}

# Testable endpoint template (tests monkeypatch this to a fixture server).
SEARCH_URL = "https://www.bing.com/search?q={q}&count=20&setlang=en"

SOURCE_SEARCH = "Web search"
SOURCE_PROFILE = "LinkedIn public page"
SOURCE_COMPANY_PAGE = "Company page"
SOURCE_LOCAL = "Local scoring"

STATUS_OK = "OK"
STATUS_PARTIAL = "PARTIAL"
# Search data is in hand but the profile page itself refused us.
STATUS_PARTIAL_RATE_LIMITED = "PARTIAL (RATE LIMITED)"
STATUS_NO_RESULT = "NO RESULT"
STATUS_NO_QUERY = "NO QUERY"
STATUS_RATE_LIMITED = "RATE LIMITED"
STATUS_BLOCKED = "BLOCKED"
STATUS_ERROR = "ERROR"

MAX_REDIRECTS = 5

# Domains that are never a company's own website: search engines, social
# networks, job boards, review/directory sites and data brokers. Used when
# turning a SERP into a *company prospect* list (a directory is not a
# prospect) and when resolving "company X's official website".
BAD_HOSTS = (
    "bing.com", "google.com", "googleusercontent.com", "g.co", "goo.gle",
    "yahoo.com", "duckduckgo.com", "baidu.com", "yandex.com", "ask.com",
    "microsoft.com", "msn.com",
    "facebook.com", "instagram.com", "twitter.com", "x.com", "linkedin.com",
    "youtube.com", "tiktok.com", "pinterest.com", "reddit.com", "snapchat.com",
    "wikipedia.org", "wikidata.org", "fandom.com",
    "glassdoor.com", "indeed.com", "ziprecruiter.com", "monster.com",
    "dice.com", "naukri.com", "careerbuilder.com", "simplyhired.com",
    "seek.com", "reed.co.uk", "stepstone.de", "jobbio.com",
    "crunchbase.com", "zoominfo.com", "rocketreach.co", "apollo.io",
    "owler.com", "craft.co", "dnb.com", "bloomberg.com", "opencorporates.com",
    "signalhire.com", "lusha.com", "seamless.ai",
    "g2.com", "capterra.com", "trustradius.com", "softwareadvice.com",
    "trustpilot.com", "sitejabber.com", "clutch.co", "goodfirms.co",
    "sourceforge.net", "getapp.com",
    "yelp.com", "tripadvisor.com", "yellowpages.com", "justdial.com",
    "indiamart.com", "tradeindia.com", "kompass.com", "yellowpages.com",
    "amazon.com", "ebay.com", "etsy.com",
    "github.com", "gitlab.com", "bitbucket.org",
    "medium.com", "substack.com", "wordpress.com", "blogspot.com",
    "quora.com", "slideshare.net", "issuu.com",
)

# Browsers are redirected to this when LinkedIn wants a login; a profile
# page that lands here is not readable anonymously.
GATE_MARKERS = (
    "authwall", "checkpoint/", "security verification", "unusual traffic",
    "captcha", "verifyhuman", "page-not-found", "profile-not-found",
)


# --------------------------------------------------------------------------
# honest status helpers
# --------------------------------------------------------------------------


def note(text: str, limit: int = 300) -> str:
    """Single-line, length-capped note (CSV cells must stay readable)."""
    return re.sub(r"\s+", " ", str(text or "")).strip()[:limit]


def reset_state() -> None:
    """Reset throttle state (tests and long-lived workers)."""
    global _linkedin_last, _linkedin_cooldown_until, _linkedin_cooldown_level
    with _linkedin_lock:
        _linkedin_last = 0.0
        _linkedin_cooldown_until = 0.0
        _linkedin_cooldown_level = 0


# --------------------------------------------------------------------------
# LinkedIn throttle: one anonymous request at a time, spaced out
# --------------------------------------------------------------------------

# LinkedIn rate-limits anonymous traffic per IP. Requests are serialised
# through a single global gate with a minimum interval, and a 429/403
# pushes the whole gate into a cool-down — the same policy as the Job
# Finder, so the two tools cannot double-punish the shared egress IP.
MIN_LINKEDIN_INTERVAL = 1.2
_LINKEDIN_COOLDOWNS = (30.0, 90.0)

_linkedin_lock = threading.Lock()
_linkedin_last = 0.0
_linkedin_cooldown_until = 0.0
_linkedin_cooldown_level = 0


def _linkedin_throttle() -> None:
    """Block until an anonymous LinkedIn request is allowed to go out."""
    global _linkedin_last
    while True:
        with _linkedin_lock:
            now = time.monotonic()
            wait = max(
                0.0,
                (_linkedin_last + MIN_LINKEDIN_INTERVAL) - now,
                _linkedin_cooldown_until - now,
            )
            if wait <= 0:
                _linkedin_last = now
                return
        time.sleep(min(wait, 1.0))


def _linkedin_refused() -> None:
    """LinkedIn answered with a throttle/block signal: back off."""
    global _linkedin_cooldown_until, _linkedin_cooldown_level
    with _linkedin_lock:
        delay = _LINKEDIN_COOLDOWNS[
            min(_linkedin_cooldown_level, len(_LINKEDIN_COOLDOWNS) - 1)
        ]
        _linkedin_cooldown_level += 1
        _linkedin_cooldown_until = max(
            _linkedin_cooldown_until, time.monotonic() + delay
        )


# --------------------------------------------------------------------------
# session pool: one TLS handshake per worker, not per record
# --------------------------------------------------------------------------

_SESSION_POOL: queue.Queue[requests.Session] = queue.Queue(maxsize=128)


def new_session() -> requests.Session:
    s = requests.Session()
    s.headers.update(HEADERS)
    if settings.PROXY_URL:
        s.proxies = {"http": settings.PROXY_URL, "https": settings.PROXY_URL}
    return s


def checkout_session() -> requests.Session:
    try:
        return _SESSION_POOL.get_nowait()
    except queue.Empty:
        return new_session()


def checkin_session(session: requests.Session) -> None:
    try:
        _SESSION_POOL.put_nowait(session)
    except queue.Full:
        try:
            session.close()
        except Exception:  # noqa: BLE001
            pass


# --------------------------------------------------------------------------
# Bing SERP
# --------------------------------------------------------------------------

_CHALLENGE_RE = re.compile(
    r"(our systems have detected unusual traffic|challenge-form|"
    r"/secure/.*challenge|<title>[^<]*captcha)",
    re.I,
)
_TAG_RE_CACHE: dict[str, re.Pattern[str]] = {}


def _tag_re(tag: str) -> re.Pattern[str]:
    pattern = _TAG_RE_CACHE.get(tag)
    if pattern is None:
        pattern = re.compile(rf"<{tag}[^>]*>(.*?)</{tag}>", re.I | re.S)
        _TAG_RE_CACHE[tag] = pattern
    return pattern


def strip_tags(fragment: str) -> str:
    text = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", fragment, flags=re.I | re.S)
    text = re.sub(r"<[^>]+>", " ", text)
    return re.sub(r"\s+", " ", html_mod.unescape(text)).strip()


def decode_bing_href(href: str) -> str:
    """Decode bing.com/ck/a?u=a1<base64> redirect wrappers."""
    if not href:
        return href
    href = html_mod.unescape(href)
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


def _parse_serp(page: str, limit: int) -> list[dict[str, str]]:
    """Organic ``b_algo`` blocks -> [{url, title, snippet}]."""
    out: list[dict[str, str]] = []
    blocks = re.findall(r'<li class="b_algo[^>]*>.*?</li>', page, flags=re.S)
    for block in blocks:
        m = re.search(r'<a[^>]+href="(https?://[^"]+)"', block)
        if not m:
            continue
        href = html_mod.unescape(m.group(1)).replace("&amp;", "&")
        url = decode_bing_href(href)
        if not url.startswith("http"):
            continue
        host = (urlparse(url).netloc or "").lower()
        if "bing.com" in host or "microsoft.com" in host:
            continue
        h2 = _tag_re("h2").search(block)
        title = strip_tags(h2.group(1)) if h2 else ""
        snippet = ""
        pm = re.search(r"<p[^>]*>(.*?)</p>", block, flags=re.I | re.S)
        if pm:
            snippet = strip_tags(pm.group(1))
        out.append({"url": url, "title": title, "snippet": snippet})
        if len(out) >= limit:
            break
    return out


def _site_missed(query: str, hits: list[dict[str, str]]) -> bool:
    """True when a ``site:`` query came back with nothing on that site.

    Render's datacenter IP gets Bing answers where the ``site:`` operator
    is silently ignored (profile queries come back with unrelated social
    pages), so a site-scoped answer that ignores the site is a degraded
    answer, not a genuine miss.
    """
    m = re.search(r"site:([^\s]+)", query, re.I)
    if not m:
        return False
    site = m.group(1).rstrip("/").lower()
    site_host, _, site_path = site.partition("/")
    site_path = f"/{site_path}" if site_path else ""
    for hit in hits:
        try:
            parts = urlparse(hit.get("url", ""))
        except Exception:  # noqa: BLE001
            continue
        host = re.sub(r"^www\.", "", (parts.netloc or "").lower())
        if not (host == site_host or host.endswith("." + site_host)):
            continue
        path = parts.path or ""
        if site_path and not (
            path == site_path or path.startswith(site_path + "/")
        ):
            continue
        return False
    return True


def _worker_search(
    session: requests.Session, query: str, timeout: float, limit: int
) -> tuple[list[dict[str, str]], bool] | None:
    """Retry a refused / site-ignored search through the Cloudflare Worker.

    The Worker's egress is not the Render datacenter IP, so the same
    query usually comes back with the real, site-scoped results. Returns
    ``None`` when no Worker proxy is configured (local dev and tests),
    which keeps the direct path authoritative there.
    """
    base = (settings.LINKEDIN_PROXY_URL or "").rstrip("/")
    secret = settings.LINKEDIN_PROXY_SECRET or ""
    if not base or not secret:
        return None
    headers = dict(HEADERS)
    headers["x-fidleads-proxy"] = secret
    url = f"{base}/internal/search?q={quote(query)}&count={min(limit, 50)}"
    try:
        r = session.get(url, headers=headers, timeout=(4.0, timeout))
    except requests.exceptions.RequestException:
        return None
    if r.status_code in (429, 403):
        return [], True
    if r.status_code >= 400:
        return None
    page = r.text or ""
    if _CHALLENGE_RE.search(page[:20000]) or 'id="b_results"' not in page:
        return [], True
    return _parse_serp(page, limit), False


def search(
    session: requests.Session, query: str, timeout: float = 10.0, limit: int = 20
) -> tuple[list[dict[str, str]], bool]:
    """Bing web search -> (organic results, rate_limited).

    ``rate_limited`` is True when Bing refused the request (429/403, its
    unusual-traffic challenge, or a page with no result container at
    all). Callers must report that honestly instead of pretending the
    query simply found nothing. When the direct answer is refused or
    ignores a ``site:`` scope, the query is retried through the Worker
    proxy if one is configured.
    """
    query = str(query or "").strip()
    if not query:
        return [], False
    url = SEARCH_URL.format(q=quote(query))
    try:
        r = session.get(url, headers=HEADERS, timeout=(4.0, timeout))
        status, page = r.status_code, (r.text or "")
    except requests.exceptions.RequestException:
        status, page = 0, ""
    if status in (429, 403):
        hits, rl = [], True
    elif status == 0 or status >= 400:
        hits, rl = [], False
    elif _CHALLENGE_RE.search(page[:20000]) or 'id="b_results"' not in page:
        # HTTP 200 but no result container at all (consent wall, degraded
        # shell, empty answer): the query was never answered, so callers
        # must report throttling — never "no matches".
        hits, rl = [], True
    else:
        hits, rl = _parse_serp(page, limit), False
    if rl or _site_missed(query, hits):
        proxied = _worker_search(session, query, timeout, limit)
        if proxied is not None:
            return proxied
    return hits, rl


# --------------------------------------------------------------------------
# domain rules
# --------------------------------------------------------------------------


def ok_company_domain(url: str) -> bool:
    """True when the URL looks like a company's own website."""
    try:
        host = (urlparse(url).netloc or "").lower()
    except Exception:  # noqa: BLE001
        return False
    host = re.sub(r"^www\.", "", host).split(":")[0]
    if not host or "." not in host:
        return False
    for bad in BAD_HOSTS:
        if host == bad or host.endswith("." + bad):
            return False
    return True


def host_of(url: str) -> str:
    """Hostname (lowercase, no ``www.``) — the port is kept, because a
    company site behind a non-standard port is still that company."""
    try:
        host = (urlparse(url).netloc or "").lower()
    except Exception:  # noqa: BLE001
        return ""
    return re.sub(r"^www\.", "", host)


def site_base(url: str) -> str:
    """``acme.com`` / ``https://acme.com/about`` -> origin URL.

    An explicit ``http://`` is preserved (some sites — and every local
    fixture — only speak plain HTTP).
    """
    text = str(url or "").strip()
    if not text:
        return ""
    if "://" not in text:
        text = "https://" + text
    try:
        parts = urlparse(text)
    except Exception:  # noqa: BLE001
        return ""
    scheme = parts.scheme if parts.scheme in ("http", "https") else "https"
    if not parts.netloc:
        return ""
    return f"{scheme}://{parts.netloc}"


def resolve_domain(
    session: requests.Session, company: str, timeout: float = 10.0
) -> tuple[str, bool]:
    """Best guess at a company's official site origin from the public web.

    Returns ``(site_origin, rate_limited)``; empty origin means no
    acceptable candidate — never a guess.
    """
    results, rate_limited = search(
        session, f"{company} official website", timeout=timeout, limit=10
    )
    for hit in results:
        if ok_company_domain(hit["url"]):
            base = site_base(hit["url"])
            if base:
                return base, rate_limited
    return "", rate_limited


# --------------------------------------------------------------------------
# SSRF-safe page fetch (per-hop validation, manual redirect loop)
# --------------------------------------------------------------------------


def fetch_page(
    url: str,
    timeout: float,
    session: requests.Session,
    headers: dict[str, str] | None = None,
) -> tuple[int, str, str] | None:
    """GET with per-hop SSRF validation.

    Returns ``(status_code, final_url, body)`` — body is only filled for
    HTML-ish 2xx responses. ``None`` means the request never completed.
    403/429 are returned so the caller can report them honestly.
    """
    tmo = (min(4.0, timeout), timeout)
    hdrs = headers or HEADERS
    current = url
    for _ in range(MAX_REDIRECTS + 1):
        assert_safe_url(current)  # raises UnsafeURLError (caller reports it)
        try:
            r = session.get(
                current, headers=hdrs, timeout=tmo, allow_redirects=False, verify=True
            )
        except requests.exceptions.SSLError:
            try:
                r = session.get(
                    current, headers=hdrs, timeout=tmo,
                    allow_redirects=False, verify=False,
                )
            except requests.exceptions.RequestException:
                return None
        except requests.exceptions.RequestException:
            return None

        if r.status_code in (301, 302, 303, 307, 308):
            loc = r.headers.get("Location")
            if not loc:
                return None
            current = urljoin(current, loc)
            if not current.startswith(("http://", "https://")):
                return None
            continue
        if r.status_code >= 400:
            return (r.status_code, r.url or current, "")
        ctype = r.headers.get("Content-Type", "")
        if ctype and not any(k in ctype for k in ("html", "xml", "text")):
            return (r.status_code, r.url or current, "")
        return (r.status_code, r.url or current, r.text or "")
    return None


# --------------------------------------------------------------------------
# LinkedIn public profile pages
# --------------------------------------------------------------------------

_PROFILE_SLUG_RE = re.compile(
    r"https?://(?:[a-z0-9-]+\.)?linkedin\.com/in/([A-Za-z0-9\-_%]+)", re.I
)


def profile_url(raw: str) -> str:
    """Normalise any linkedin.com/in/... URL to its clean public form."""
    m = _PROFILE_SLUG_RE.search(str(raw or ""))
    if not m:
        return ""
    slug = m.group(1).rstrip("/")
    return f"https://www.linkedin.com/in/{slug}"


def profile_urls(hits: list[dict[str, str]]) -> list[str]:
    """Public profile URLs from SERP hits, in order, de-duplicated."""
    seen: set[str] = set()
    out: list[str] = []
    for hit in hits:
        for candidate in (hit.get("url", ""), hit.get("snippet", "")):
            url = profile_url(candidate)
            if url and url not in seen:
                seen.add(url)
                out.append(url)
    return out


def _meta(soup: BeautifulSoup, **attrs: str) -> str:
    tag = soup.find("meta", attrs=attrs)
    if tag and tag.get("content"):
        return str(tag["content"]).strip()
    return ""


def _first_text(node: Any) -> str:
    if node is None:
        return ""
    if isinstance(node, str):
        return re.sub(r"\s+", " ", node).strip()
    return re.sub(r"\s+", " ", node.get_text(" ")).strip()


def _as_list(value: Any) -> list[Any]:
    if value is None:
        return []
    return value if isinstance(value, list) else [value]


def _walk_jsonld(data: Any) -> list[dict[str, Any]]:
    """Every object in a JSON-LD document that is (or contains) a Person."""
    found: list[dict[str, Any]] = []
    if isinstance(data, dict):
        types = _as_list(data.get("@type"))
        types = [str(t).lower() for t in types]
        if "person" in types:
            found.append(data)
        for value in data.values():
            found.extend(_walk_jsonld(value))
    elif isinstance(data, list):
        for value in data:
            found.extend(_walk_jsonld(value))
    return found


def _org_name(entry: Any) -> str:
    if isinstance(entry, dict):
        return _first_text(entry.get("name"))
    return _first_text(entry)


def _address_text(entry: Any) -> str:
    if not isinstance(entry, dict):
        return _first_text(entry)
    parts = [
        _first_text(entry.get(k))
        for k in ("addressLocality", "addressRegion", "addressCountry")
    ]
    return ", ".join(p for p in parts if p)


def parse_profile_page(body: str) -> dict[str, str]:
    """Extract the public fields of one LinkedIn profile page.

    Sources, in order: schema.org ``Person`` JSON-LD (richest),
    ``og:title``/``<title>``, then ``meta description``. Returns empty
    strings for anything the page does not publish — never a guess.
    """
    fields = {
        "name": "",
        "headline": "",
        "current_company": "",
        "location": "",
        "about": "",
    }
    if not body:
        return fields
    soup = BeautifulSoup(body, "html.parser")

    # 1) JSON-LD Person (name, jobTitle, worksFor, address, description)
    for script in soup.find_all("script", type="application/ld+json"):
        raw = script.string or script.get_text() or ""
        if not raw.strip():
            continue
        try:
            data = json.loads(raw)
        except (ValueError, TypeError):
            continue
        for person in _walk_jsonld(data):
            name = _first_text(person.get("name"))
            if not name:
                continue
            fields["name"] = name
            titles = [
                _first_text(t) for t in _as_list(person.get("jobTitle"))
            ]
            titles = [t for t in titles if t]
            if titles and not fields["headline"]:
                fields["headline"] = ", ".join(dict.fromkeys(titles))
            orgs = [
                _org_name(o) for o in _as_list(person.get("worksFor"))
            ]
            orgs = [o for o in orgs if o]
            if orgs and not fields["current_company"]:
                fields["current_company"] = orgs[0]
            address = _address_text(person.get("address"))
            if address and not fields["location"]:
                fields["location"] = address
            desc = _first_text(person.get("description"))
            if desc and not fields["about"]:
                fields["about"] = desc
            if fields["name"]:
                break
        if fields["name"]:
            break

    # 2) og:title / <title> -> "Name - Headline | LinkedIn"
    og_title = _meta(soup, property="og:title") or _first_text(soup.title)
    if og_title:
        title = re.sub(r"\s*\|\s*LinkedIn\s*$", "", og_title).strip()
        # A real profile title is "Name - Headline". A bare "LinkedIn"
        # (the authwall/gate title) names no person — never use it, or a
        # refused page would be reported as a profile called "LinkedIn".
        if " - " in title:
            if not fields["name"]:
                fields["name"] = title.split(" - ")[0].strip()
            if not fields["headline"]:
                fields["headline"] = title.split(" - ", 1)[1].strip()

    # 3) <h1> fallback (the page's own headline element)
    if not fields["name"]:
        h1 = soup.find("h1")
        candidate = _first_text(h1)
        if candidate and len(candidate) <= 80:
            fields["name"] = candidate

    # 4) meta description -> "… · Location: Seattle · 8 connections …"
    desc = _meta(soup, name="description")
    if desc:
        if not fields["about"]:
            fields["about"] = desc.split(" · ")[0].strip()
        if not fields["location"]:
            m = re.search(r"Location:\s*([^·|]+)", desc)
            if m:
                fields["location"] = m.group(1).strip()
        if not fields["current_company"]:
            m = re.search(r"Experience:\s*([^·|]+)", desc)
            if m:
                fields["current_company"] = m.group(1).strip()

    for key, value in list(fields.items()):
        fields[key] = note(value, 500)
    return fields


def fetch_public_profile(
    session: requests.Session, url: str, timeout: float = 15.0
) -> tuple[dict[str, str], str, str]:
    """Fetch one public LinkedIn profile anonymously.

    Returns ``(fields, status, note)``. There is no login, cookie or
    API key: if LinkedIn refuses the anonymous request the status is
    ``BLOCKED``/``RATE LIMITED`` and the fields stay empty.
    """
    if not profile_url(url):
        return {}, STATUS_NO_RESULT, "Not a public LinkedIn profile URL."
    # Same global gate as the Job Finder: one anonymous request at a
    # time, spaced out, so the two tools share one cooldown policy.
    _linkedin_throttle()
    try:
        got = fetch_page(url, timeout, session, headers=PROFILE_HEADERS)
    except UnsafeURLError:
        return {}, STATUS_BLOCKED, "Blocked by URL safety rules."
    except Exception as exc:  # noqa: BLE001 - isolate one profile
        return {}, STATUS_ERROR, note(f"{type(exc).__name__}: {exc}")
    if got is None:
        _linkedin_refused()
        return {}, STATUS_BLOCKED, "No response from LinkedIn."

    status_code, final, body = got
    if status_code == 429:
        _linkedin_refused()
        return {}, STATUS_RATE_LIMITED, "LinkedIn answered HTTP 429."
    if status_code in (401, 403, 451, 999):
        _linkedin_refused()
        return {}, STATUS_BLOCKED, f"LinkedIn answered HTTP {status_code}."
    if status_code == 404:
        return {}, STATUS_NO_RESULT, "Profile page not found."
    if status_code >= 400:
        return {}, STATUS_BLOCKED, f"LinkedIn answered HTTP {status_code}."

    fields = parse_profile_page(body)
    if fields.get("name"):
        return fields, STATUS_OK, ""

    haystack = (final + " " + body[:12000]).lower()
    if any(marker in haystack for marker in GATE_MARKERS):
        _linkedin_refused()
        if "unusual traffic" in haystack or "captcha" in haystack:
            return {}, STATUS_RATE_LIMITED, "LinkedIn served a bot challenge."
        return {}, STATUS_BLOCKED, "LinkedIn asked for a sign-in to view this profile."
    return {}, STATUS_BLOCKED, "LinkedIn returned no public profile data."


def parse_serp_profile(hit: dict[str, str]) -> dict[str, str]:
    """Name/headline from a search result titled ``Name - Role | LinkedIn``.

    Used when the profile page itself could not be fetched (or fetching
    is switched off) — the data still comes from the public result, and
    the caller labels it as such.
    """
    title = re.sub(r"\s*\|\s*LinkedIn\s*$", "", str(hit.get("title") or "")).strip()
    fields = {"name": "", "headline": "", "current_company": "", "location": ""}
    if not title:
        return fields
    parts = [p.strip() for p in title.split(" - ") if p.strip()]
    fields["name"] = parts[0] if parts else ""
    if len(parts) > 1:
        fields["headline"] = " - ".join(parts[1:])
    snippet = str(hit.get("snippet") or "")
    if snippet:
        m = re.search(r"Location:\s*([^·|]+)", snippet)
        if m:
            fields["location"] = m.group(1).strip()
    return fields


# --------------------------------------------------------------------------
# company team / about pages
# --------------------------------------------------------------------------

TITLE_KEYWORD_RE = re.compile(
    r"\b(?:chief|ceo|cto|cfo|coo|cmo|cio|cro|founder|co[- ]?founder|owner|"
    r"president|vice[- ]?president|vp|managing director|director|"
    r"head of|head|manager|lead|officer|partner|principal|chair|"
    r"recruiter|talent|human resources|hr|sales|marketing|"
    r"operations|engineer|technology|it|general manager)\b",
    re.I,
)

_PERSON_NAME_RE = re.compile(
    r"^[A-Z][A-Za-z.'\-]+(?:\s+[A-Za-z][A-Za-z.'\-]+){1,4}$"
)

# "Our Leadership Team" / "Meet the people" are section headings, not
# people — a name must not contain any of these words.
_BAD_NAME_RE = re.compile(
    r"\b(team|people|leadership|staff|crew|board|management|section|"
    r"our|meet|the|who|we|us|company|department)\b",
    re.I,
)


def _iter_jsonld_persons(soup: BeautifulSoup) -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    for script in soup.find_all("script", type="application/ld+json"):
        raw = script.string or script.get_text() or ""
        if not raw.strip():
            continue
        try:
            data = json.loads(raw)
        except (ValueError, TypeError):
            continue
        for person in _walk_jsonld(data):
            name = _first_text(person.get("name"))
            if not name or len(name) > 80:
                continue
            titles = [t for t in (_first_text(x) for x in _as_list(person.get("jobTitle"))) if t]
            out.append((name, ", ".join(dict.fromkeys(titles))))
    return out


def _iter_microdata_persons(soup: BeautifulSoup) -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    for node in soup.select('[itemtype*="schema.org/Person"]'):
        name_tag = node.find(attrs={"itemprop": "name"})
        title_tag = node.find(attrs={"itemprop": "jobTitle"})
        name = _first_text(name_tag)
        if name:
            out.append((name, _first_text(title_tag)))
    return out


def _heading_persons(soup: BeautifulSoup) -> list[tuple[str, str]]:
    """``<h3>Name</h3><p>Chief Executive Officer</p>`` style team cards."""
    out: list[tuple[str, str]] = []
    for heading in soup.find_all(["h2", "h3", "h4", "h5"]):
        name = _first_text(heading)
        if not name or len(name) > 80 or not _PERSON_NAME_RE.match(name):
            continue
        if _BAD_NAME_RE.search(name):
            continue
        title = ""
        sibling = heading.find_next_sibling()
        hops = 0
        while sibling is not None and hops < 3:
            text = _first_text(sibling)
            if text and len(text) <= 140 and TITLE_KEYWORD_RE.search(text):
                title = text
                break
            sibling = sibling.find_next_sibling()
            hops += 1
        if not title:
            parent = heading.parent
            if parent is not None:
                whole = _first_text(parent)
                if whole.startswith(name):
                    rest = whole[len(name):].strip(" -|·\n\t")
                    if rest and len(rest) <= 140 and TITLE_KEYWORD_RE.search(rest):
                        title = rest
        if title:
            out.append((name, title))
    return out


def extract_persons(body: str) -> list[dict[str, str]]:
    """People a public company page actually publishes.

    Sources: schema.org Person JSON-LD, Person microdata, then a
    heading + role-text heuristic for team cards. Duplicates collapse;
    only rows whose title looks like a real role are kept.
    """
    if not body:
        return []
    soup = BeautifulSoup(body, "html.parser")
    pairs: list[tuple[str, str]] = []
    pairs.extend(_iter_jsonld_persons(soup))
    pairs.extend(_iter_microdata_persons(soup))
    pairs.extend(_heading_persons(soup))

    seen: set[tuple[str, str]] = set()
    out: list[dict[str, str]] = []
    for name, title in pairs:
        name = note(name, 120)
        title = note(title, 160)
        if not name or _BAD_NAME_RE.search(name):
            continue
        if title and not TITLE_KEYWORD_RE.search(title):
            title = ""
        key = (name.lower(), title.lower())
        if key in seen:
            continue
        seen.add(key)
        out.append({"name": name, "title": title})
    return out


def fetch_company_people(
    session: requests.Session,
    base: str,
    timeout: float = 10.0,
    max_pages: int = 3,
) -> tuple[list[dict[str, str]], str, str]:
    """Fetch a company's homepage + about/team page and list its people.

    ``base`` is a domain or a full origin (``https://acme.com``). Returns
    ``(persons, page_url, status_note)``. Only the company's own origin
    is crawled (SSRF guard on every hop); external links are never
    followed.
    """
    home = site_base(base)
    if not home:
        return [], "", note("No company site.")
    pages: list[str] = [home]
    try:
        got = fetch_page(home, timeout, session)
    except UnsafeURLError:
        return [], "", note("Blocked by URL safety rules.")
    except Exception as exc:  # noqa: BLE001
        return [], "", note(f"{type(exc).__name__}: {exc}")
    if not got or got[0] >= 400 or not got[2]:
        return [], "", note("Company site unreachable.")

    persons = extract_persons(got[2])
    page_url = got[1]

    # Follow at most two same-domain about/team links.
    soup = BeautifulSoup(got[2], "html.parser")
    for a in soup.find_all("a", href=True):
        href = a["href"].strip()
        if not href or href.startswith(("#", "mailto:", "tel:", "javascript:")):
            continue
        full = urljoin(got[1], href).split("#")[0]
        if host_of(full) != host_of(home):
            continue
        text = _first_text(a)
        if not re.search(
            r"(about|team|people|leadership|management|who we are)",
            href + " " + text,
            re.I,
        ):
            continue
        if full not in pages:
            pages.append(full)
        if len(pages) > max_pages:
            break

    for candidate in pages[1:max_pages]:
        try:
            inner = fetch_page(candidate, timeout, session)
        except Exception:  # noqa: BLE001
            continue
        if inner and inner[0] < 400 and inner[2]:
            found = extract_persons(inner[2])
            if found:
                persons = found
                page_url = inner[1]
                break
    return persons, page_url, ""


# --------------------------------------------------------------------------
# role matching (decision-maker extraction)
# --------------------------------------------------------------------------

# A role label is matched by meaning, not by exact wording: "HR Manager"
# also matches "Head of People & Culture", "IT Manager" also matches
# "Director of Engineering". A compound label must satisfy every group it
# references — the function group AND the seniority group — so "Sales
# Manager" matches "VP of Sales" but never "Head of Human Resources".
# Tokens outside a group must all appear.
ROLE_SYNONYMS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("ceo", ("chief executive", "ceo", "managing director", "owner",
             "president", "founder", "co-founder", "cofounder")),
    ("founder", ("founder", "co-founder", "cofounder", "co-founder")),
    ("cto", ("chief technology", "cto", "chief technical")),
    ("cfo", ("chief financial", "cfo")),
    ("coo", ("chief operating", "coo")),
    ("cio", ("chief information", "cio")),
    ("hr", ("hr", "human resource", "human resources", "talent",
            "people & culture", "people and culture", "recruit",
            "head of people")),
    ("it", ("it ", "information technology", "tech", "software",
            "engineering", "systems", "infrastructure", "cto")),
    ("sales", ("sales", "business development", "revenue", "account",
               "commercial", "partnerships")),
    ("marketing", ("marketing", "brand", "demand gen", "growth",
                   "communications", "content")),
    ("operations", ("operations", "operational", "supply chain", "logistics")),
    ("manager", ("manager", "head of", "director", "lead", "supervisor",
                 "vp", "vice president", "president", "chief", "owner",
                 "founder", "principal", "partner")),
)

_STOPWORDS = {"of", "the", "and", "a", "an", "at", "&", "manager", "head"}


def role_matches(role: str, title: str) -> bool:
    """Does a public job title fulfil the requested decision-maker role?"""
    role_l = str(role or "").lower().strip()
    title_l = str(title or "").lower().strip()
    if not role_l or not title_l:
        return False
    if role_l in title_l:
        return True
    # Synonym groups referenced by any token of the role label: every
    # referenced group must match (function AND seniority), otherwise
    # "Sales Manager" would accept any "Head of …" title. Tokens are
    # matched on word boundaries so "it" does not claim "digital".
    referenced = [
        group
        for token, group in ROLE_SYNONYMS
        if re.search(rf"\b{re.escape(token)}\b", role_l)
    ]
    if referenced:
        return all(
            any(needle in title_l for needle in group) for group in referenced
        )
    tokens = [t for t in re.findall(r"[a-z]+", role_l) if t not in _STOPWORDS]
    if not tokens:
        return bool(referenced)
    return all(t in title_l for t in tokens)


def split_terms(raw: Any) -> list[str]:
    """``"CEO, HR Manager | Sales Manager"`` -> ["CEO", "HR Manager", ...]."""
    text = re.sub(r"[|;\n]+", ",", str(raw or ""))
    return [t.strip() for t in text.split(",") if t.strip()]


def page_identity(body: str) -> dict[str, str]:
    """Site name + page title of a fetched homepage.

    Used to label a discovered company with the name *it* publishes,
    rather than inventing one from the domain.
    """
    out = {"site_name": "", "title": ""}
    if not body:
        return out
    soup = BeautifulSoup(body, "html.parser")
    title = _first_text(soup.title)
    site_name = _meta(soup, property="og:site_name")
    if not site_name and title:
        # "<title>Acme Corp | Enterprise software in Berlin</title>"
        head = re.split(r"\s*[|–—-]\s*", title)[0].strip()
        if head and len(head) <= 80 and not re.match(
            r"^(home|welcome|index)\b", head, re.I
        ):
            site_name = head
    out["site_name"] = note(site_name, 120)
    out["title"] = note(title, 200)
    return out


# --------------------------------------------------------------------------
# scoring (audience qualification — fully offline)
# --------------------------------------------------------------------------


def match_term(text: str, term: str) -> float:
    """0.0 / 0.8 / 1.0 — no match, fuzzy match, exact containment."""
    text_l = str(text or "").lower()
    term_l = str(term or "").lower().strip()
    if not text_l or not term_l:
        return 0.0
    if term_l in text_l:
        return 1.0
    if len(term_l) >= 4:
        # token-window comparison so "Data Engineer" matches "Senior
        # Data Engineer (Remote)" without matching "Engineering Data".
        text_tokens = re.findall(r"[a-z0-9+#]+", text_l)
        term_tokens = re.findall(r"[a-z0-9+#]+", term_l)
        if term_tokens and all(t in text_tokens for t in term_tokens):
            return 0.9
        try:
            import difflib

            ratio = difflib.SequenceMatcher(None, text_l, term_l).ratio()
        except Exception:  # noqa: BLE001
            ratio = 0.0
        if ratio >= 0.85:
            return 0.8
    return 0.0


def score_signal(text: str, terms: list[str]) -> tuple[float, str]:
    """Best-matching term for one signal -> (0..1 match, matched term)."""
    best = 0.0
    best_term = ""
    for term in terms:
        value = match_term(text, term)
        if value > best:
            best, best_term = value, term
    return best, note(best_term, 80)
