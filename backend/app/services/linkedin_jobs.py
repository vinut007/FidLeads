"""LinkedIn job finder through LinkedIn's public guest endpoints.

Ported from `vinut007/Linkedin-Job-Scrapper-By-Company-Name`
(``scraper_20_merged.py``): the LinkedIn guest search API needs no key,
no login and no cookie. One input record is one live search built from a
company name, an optional job title and an optional location; every
matching posting becomes one output row.

LinkedIn throttles anonymous traffic aggressively (HTTP 429) and
sometimes blocks datacenter IPs (HTTP 999/403). Nothing is fabricated:
a throttled search is reported as ``RATE LIMITED``, a blocked one as
``BLOCKED`` and an empty result as ``NO JOBS``. Requests are serialised
through one global 1.5 s gate so a small list does not trip the limit
instantly, and a 429 pauses every later request for 30 s (doubling up
to 120 s) instead of hammering the endpoint.

The guest feed is public but not a licensed data feed; respect
LinkedIn's terms when reusing the results.
"""
from __future__ import annotations

import difflib
import html as html_lib
import logging
import re
import threading
import time
from collections import OrderedDict
from typing import Any
from urllib.parse import urlsplit, urlunsplit

import requests
from bs4 import BeautifulSoup

from app.core.config import settings

logger = logging.getLogger(__name__)

SEARCH_URL = (
    "https://www.linkedin.com/jobs-guest/jobs/api/"
    "seeMoreJobPostings/search"
)
DETAIL_URL = (
    "https://www.linkedin.com/jobs-guest/jobs/api/jobPosting/{job_id}"
)

# LinkedIn rate-limits per edge host. When www starts answering 429 the
# same public guest endpoint usually still answers on a regional host, so
# requests fall back instead of marking a whole run rate-limited.
FALLBACK_HOSTS = (
    "uk.linkedin.com",
    "de.linkedin.com",
    "ca.linkedin.com",
    "au.linkedin.com",
    "fr.linkedin.com",
    "nl.linkedin.com",
    "sg.linkedin.com",
)

SOURCE = "LinkedIn (guest)"

STATUS_OK = "OK"
STATUS_PARTIAL = "PARTIAL (RATE LIMITED)"
STATUS_NO_JOBS = "NO JOBS"
STATUS_RATE_LIMITED = "RATE LIMITED"
STATUS_BLOCKED = "BLOCKED"
STATUS_NO_QUERY = "NO QUERY"
STATUS_ERROR = "ERROR"

DETAIL_OK = "OK"
DETAIL_UNAVAILABLE = "UNAVAILABLE"

PAGE_SIZE = 10
MAX_PAGES = 10  # guest search stops at 100 cards even for max_jobs=100

_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
    "Referer": "https://www.linkedin.com/jobs/search",
    "Connection": "keep-alive",
}

MIN_INTERVAL = 1.5
_COOLDOWNS = (30.0, 60.0, 120.0)

_lock = threading.Lock()
_last_request = 0.0
_cooldown_until = 0.0
_cooldown_level = 0
_host_cooldowns: dict[str, float] = {}
_preferred_host = ""

# Public job postings change slowly enough that a short shared cache both
# speeds repeat searches and cuts anonymous requests (LinkedIn's limit is
# per IP, and the free instance has one). Only successful results are kept.
_CACHE_TTL = 600.0
_CACHE_MAX = 300
_cache: "OrderedDict[tuple[Any, ...], tuple[float, list[dict[str, Any]], str, str]]" = (
    OrderedDict()
)


# ---------------------------------------------------------------------------
# rate-limited HTTP
# ---------------------------------------------------------------------------

def reset_state() -> None:
    """Reset throttle state (tests and long-lived workers)."""
    global _last_request, _cooldown_until, _cooldown_level, _preferred_host
    with _lock:
        _last_request = 0.0
        _cooldown_until = 0.0
        _cooldown_level = 0
        _preferred_host = ""
        _host_cooldowns.clear()
        _cache.clear()


def _cache_get(
    key: tuple[Any, ...],
) -> tuple[list[dict[str, Any]], str, str] | None:
    with _lock:
        entry = _cache.get(key)
        if entry is None:
            return None
        expires, jobs, status, note = entry
        if time.monotonic() >= expires:
            _cache.pop(key, None)
            return None
        _cache.move_to_end(key)
        return [dict(job) for job in jobs], status, note


def _cache_set(
    key: tuple[Any, ...],
    jobs: list[dict[str, Any]],
    status: str,
    note: str,
) -> None:
    if status not in (STATUS_OK, STATUS_NO_JOBS):
        return
    with _lock:
        _cache[key] = (
            time.monotonic() + _CACHE_TTL,
            [dict(job) for job in jobs],
            status,
            note,
        )
        _cache.move_to_end(key)
        while len(_cache) > _CACHE_MAX:
            _cache.popitem(last=False)


def _register_429() -> None:
    global _cooldown_until, _cooldown_level
    delay = _COOLDOWNS[min(_cooldown_level, len(_COOLDOWNS) - 1)]
    _cooldown_level += 1
    _cooldown_until = time.monotonic() + delay


def _is_challenge(content: bytes) -> bool:
    """LinkedIn sometimes answers 200 with a JS/meta-refresh block page."""
    head = content[:4000].lower()
    if b"http-equiv=\"refresh\"" in head and b"linkedin.com" in head:
        return True
    if b"authwall" in head:
        return True
    if b"<html" in head and b"<script" in head:
        markers = (
            b"base-card",
            b"top-card-layout",
            b"description__text",
            b"show-more-less-html",
        )
        if not any(marker in content for marker in markers):
            return True
    return False


def _url_variants(url: str) -> list[str]:
    """The same public guest endpoint on regional edge hosts.

    The host that last answered successfully is tried first; LinkedIn's
    429s are per edge host, so this avoids re-hitting a blocked host on
    every call.
    """
    parts = urlsplit(url)
    if parts.netloc.lower() != "www.linkedin.com":
        return [url]
    hosts: list[str] = []
    if _preferred_host:
        hosts.append(_preferred_host)
    hosts.append("www.linkedin.com")
    hosts.extend(host for host in FALLBACK_HOSTS if host != _preferred_host)
    variants: list[str] = []
    for host in hosts:
        candidate = urlunsplit(parts._replace(netloc=host))
        if candidate not in variants:
            variants.append(candidate)
    return variants


def _proxy_url(url: str) -> str | None:
    """Translate a public job page to our Worker proxy when configured.

    Render's shared free-tier egress IP is blocked by LinkedIn; the Worker's
    egress can fetch public job pages. Only the public posting page is
    proxied, as a last-resort fallback after direct hosts are tried. Search
    and guest-detail requests are never forced through the proxy. With no
    proxy configured (local development and tests) requests go direct.
    """
    base = (settings.LINKEDIN_PROXY_URL or "").rstrip("/")
    secret = settings.LINKEDIN_PROXY_SECRET or ""
    if not base or not secret:
        return None
    view = re.search(r"/jobs/view/(?:.*-)?(\d{5,})$", urlsplit(url).path)
    if view:
        return f"{base}/internal/linkedin/view/{view.group(1)}"
    return None


def _http_get(
    url: str, params: dict[str, Any] | None = None, timeout: float = 20.0
) -> tuple[requests.Response | None, str]:
    """Serialised GET with host failover and a global 429 back-off.

    Each LinkedIn edge host is tried once. A host that answered 429/999 is
    parked for a couple of minutes and the next host is used; only when
    every host refuses does the whole run pause. An optional Worker proxy
    for the public posting page is tried last.
    """
    global _last_request, _cooldown_level, _preferred_host
    with _lock:
        if time.monotonic() < _cooldown_until:
            return None, STATUS_RATE_LIMITED

        variants = _url_variants(url)
        proxy = _proxy_url(url)
        if proxy and proxy not in variants:
            variants = variants + [proxy]

        def host_key(candidate: str) -> str:
            if proxy is not None and candidate == proxy:
                return "proxy:" + urlsplit(candidate).path
            return urlsplit(candidate).netloc.lower()

        # Skip hosts still parked after a 429/block; if everything is
        # cooling down, retry whoever recovers first rather than inventing
        # a rate-limit result.
        now = time.monotonic()
        ready = [v for v in variants if now >= _host_cooldowns.get(host_key(v), 0.0)]
        if not ready:
            ready = [min(variants, key=lambda v: _host_cooldowns.get(host_key(v), 0.0))]

        saw_rate_limit = False
        saw_blocked = False
        attempted = False
        last_error = ""

        for candidate in ready:
            host = host_key(candidate)
            through_proxy = proxy is not None and candidate == proxy
            now = time.monotonic()
            wait = _last_request + MIN_INTERVAL - now
            if wait > 0:
                time.sleep(wait)
            _last_request = time.monotonic()
            attempted = True
            headers = _HEADERS
            if through_proxy:
                headers = {**_HEADERS, "x-fidleads-proxy": settings.LINKEDIN_PROXY_SECRET}
            try:
                resp = requests.get(
                    candidate,
                    params=params,
                    headers=headers,
                    timeout=timeout,
                )
            except requests.RequestException as exc:
                last_error = f"{STATUS_ERROR}: {type(exc).__name__}"
                continue

            if resp.status_code == 429:
                saw_rate_limit = True
                _host_cooldowns[host] = time.monotonic() + 120.0
                continue
            if resp.status_code in (403, 999):
                saw_blocked = True
                _host_cooldowns[host] = time.monotonic() + 300.0
                continue
            if resp.status_code >= 400:
                last_error = f"{STATUS_ERROR}: HTTP {resp.status_code}"
                continue
            if _is_challenge(resp.content):
                if b"http-equiv" in resp.content[:4000].lower():
                    saw_rate_limit = True
                else:
                    saw_blocked = True
                _host_cooldowns[host] = time.monotonic() + 120.0
                continue

            _cooldown_level = 0
            _host_cooldowns[host] = 0.0
            if not through_proxy and host != "www.linkedin.com":
                _preferred_host = host
            elif not through_proxy:
                _preferred_host = ""
            return resp, STATUS_OK

        if saw_rate_limit:
            # Pause every later request only when a *search* request finds no
            # host; a throttled detail/view call parks its host but must not
            # block searches or the job-page fallback.
            if url == SEARCH_URL:
                _register_429()
            return None, STATUS_RATE_LIMITED
        if saw_blocked:
            return None, STATUS_BLOCKED
        if last_error:
            return None, last_error
        if attempted:
            return None, STATUS_ERROR
        return None, STATUS_RATE_LIMITED


# ---------------------------------------------------------------------------
# text and company matching
# ---------------------------------------------------------------------------

_LEGAL_SUFFIXES = (
    "gmbh & co. kg", "gmbh & co kg", "& co. kg", "& co kg", "co. kg",
    "co kg", "sp. z o.o", "sp z o o", "sp z oo", "private limited",
    "pvt ltd", "pvt. ltd", "limited", "ltd", "inc", "llc", "s.a.", "s a",
    "a/s", "oy", "ab", "bv", "sarl", "sas", "pte", "pty", "aps", "gmbh",
    "kg", "ug", "e v", "e. v.", "deutschland", "germany", "poland",
    "france", "romania", "hungary", "bulgaria", "czech", "portugal",
    "spain", "italy", "netherlands", "belgium", "austria", "switzerland",
    "uk", "usa",
)


def normalize_company(value: Any) -> str:
    """Lowercase a company name and strip legal/geo suffixes and punctuation."""
    text = re.sub(r"[^\w\s&.]", " ", str(value or "").lower())
    text = re.sub(r"\s+", " ", text).strip()
    changed = True
    while changed:
        changed = False
        for suffix in _LEGAL_SUFFIXES:
            if text.endswith(suffix):
                text = text[: -len(suffix)].strip()
                changed = True
                break
    text = re.sub(r"[^\w\s]", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def company_match_score(query: Any, found: Any) -> float:
    """0-100 similarity between the searched company and a result's company.

    Ported from the reference repo's ``token_sort_ratio`` fuzzy match,
    implemented with the standard library (no rapidfuzz dependency).
    """
    a = normalize_company(query)
    b = normalize_company(found)
    if not a or not b:
        return 0.0
    if a == b:
        return 100.0
    # "google" vs "google india" / "acme" vs "acme corp"
    if len(a) >= 4 and (a in b or b in a):
        return 100.0
    tokens_a = " ".join(sorted(a.split()))
    tokens_b = " ".join(sorted(b.split()))
    score = difflib.SequenceMatcher(None, tokens_a, tokens_b).ratio() * 100
    if len(a) <= 4 or len(b) <= 4:
        score = min(
            score, difflib.SequenceMatcher(None, a, b).ratio() * 100
        )
    return round(score, 1)


def clean_text(value: Any, limit: int = 5000) -> str:
    """Strip tags/entities and collapse whitespace (reference ``clean``)."""
    text = html_lib.unescape(str(value or ""))
    text = re.sub(r"<[^>]+>", " ", text)
    try:
        import ftfy

        text = ftfy.fix_text(text)
    except Exception:  # noqa: BLE001 - optional fidelity repair
        pass
    # Stray Windows-1252 apostrophes are invalid UTF-8 in some postings and
    # arrive as U+FFFD; repair the common intra-word case, drop the rest.
    text = re.sub(r"(?<=\w)\ufffd(?=\w)", "'", text)
    text = text.replace("\ufffd", "")
    text = re.sub(r"\s+", " ", text).strip()
    return text[:limit]


# ---------------------------------------------------------------------------
# search-card parsing
# ---------------------------------------------------------------------------

def _job_id(card: Any, url: str) -> str:
    urn = str(card.get("data-entity-urn") or "")
    if "jobPosting:" in urn:
        tail = urn.split("jobPosting:")[-1].strip()
        if tail.isdigit():
            return tail
    path = url.split("?")[0]
    digits = re.findall(r"\d{6,}", path)
    return digits[-1] if digits else ""


def parse_search_html(html: str | bytes) -> list[dict[str, str]]:
    """Parse the guest search fragment into job-card dictionaries."""
    soup = BeautifulSoup(html or "", "lxml")
    cards = soup.select("div.base-card, div.base-search-card")
    if not cards:
        cards = soup.select("li div.base-search-card")
    jobs: list[dict[str, str]] = []
    seen: set[str] = set()

    for card in cards:
        title_el = card.select_one("h3.base-search-card__title") or card.select_one("h3")
        company_el = (
            card.select_one("h4.base-search-card__subtitle a")
            or card.select_one("h4.base-search-card__subtitle")
        )
        location_el = card.select_one("span.job-search-card__location")
        link_el = (
            card.select_one("a.base-card__full-link")
            or card.select_one("a.base-search-card__full-link")
            or card.select_one('a[href*="/jobs/view/"]')
        )
        time_el = card.select_one("time")

        title = clean_text(title_el.get_text(" ", strip=True) if title_el else "", 300)
        if not title:
            continue
        company = clean_text(
            company_el.get_text(" ", strip=True) if company_el else "", 200
        )
        location = clean_text(
            location_el.get_text(" ", strip=True) if location_el else "", 300
        )
        url = str(link_el.get("href") or "").split("?")[0] if link_el else ""
        job_id = _job_id(card, url)
        posted_date = ""
        posted_text = ""
        if time_el is not None:
            posted_date = str(time_el.get("datetime") or "")[:30]
            posted_text = clean_text(time_el.get_text(" ", strip=True), 60)

        key = job_id or url or f"{title}|{company}|{location}"
        if key in seen:
            continue
        seen.add(key)
        jobs.append(
            {
                "job_id": job_id[:40],
                "job_title": title,
                "company_name": company,
                "job_location": location,
                "posted_date": posted_date,
                "posted_text": posted_text,
                "job_url": url[:500],
            }
        )
    return jobs


# ---------------------------------------------------------------------------
# detail parsing
# ---------------------------------------------------------------------------

_COMMON_SKILLS = [
    "Python", "Java", "JavaScript", "TypeScript", "C++", "C#", "Go",
    "Rust", "SQL", "NoSQL", "AWS", "Azure", "GCP", "Docker", "Kubernetes",
    "React", "Angular", "Vue", "Node.js", "Django", "Flask", "Spring",
    "Kotlin", "Swift", "SAP", "Oracle", "Salesforce", "Tableau",
    "Power BI", "Excel", "Agile", "Scrum", "Leadership", "Communication",
    "Project Management", "Consulting", "Analytics", "Machine Learning",
    "Artificial Intelligence", "Data Engineering", "DevOps",
]

_CURRENCY = r"[$€£]|EUR|USD|GBP|PLN|CAD|AUD|INR|SGD|AED|JPY|CHF"
_EXP_RANGE_RE = re.compile(r"(\d+)\s*[-–to]+\s*(\d+)\s*years?", re.I)
_EXP_MIN_RE = re.compile(r"(\d+)\+?\s*years?", re.I)


def parse_experience(text: str) -> tuple[str, str]:
    if not text:
        return "", ""
    match = _EXP_RANGE_RE.search(text)
    if match:
        return match.group(1), match.group(2)
    match = _EXP_MIN_RE.search(text)
    if match:
        return match.group(1), ""
    return "", ""


def _num_to_int(raw: str) -> str:
    value = str(raw or "").strip().replace(",", "").replace(" ", "")
    if not value:
        return ""
    multiplier = 1
    if value[-1] in "Kk":
        multiplier = 1000
        value = value[:-1]
    elif value[-1] in "Mm":
        multiplier = 1000000
        value = value[:-1]
    value = value.replace("$", "").strip()
    if not value:
        return ""
    try:
        number = float(value) * multiplier
    except ValueError:
        return ""
    if number == int(number):
        return str(int(number))
    return str(round(number, 2))


def parse_salary(text: str) -> tuple[str, str, str]:
    """Return (currency, min, max) from free-text salary mentions."""
    if not text:
        return "", "", ""
    text = text.replace("–", "-").replace("—", "-").replace("−", "-")

    range_match = re.search(
        rf"({_CURRENCY})\s*([\d,.]+[KkMm]?)\s*(?:-|to)\s*"
        rf"({_CURRENCY})?\s*([\d,.]+[KkMm]?)",
        text,
        re.I,
    )
    if range_match:
        currency = (range_match.group(1) or range_match.group(3) or "").strip()
        raw_min, raw_max = range_match.group(2), range_match.group(4)
        if (
            raw_max
            and raw_max.strip()[-1:] in "KkMm"
            and raw_min
            and raw_min.strip()[-1:] not in "KkMm"
        ):
            raw_min = raw_min.strip() + raw_max.strip()[-1:]
        low = _num_to_int(raw_min)
        high = _num_to_int(raw_max)
        if low and high:
            try:
                if float(low) > float(high):
                    low, high = high, low
            except ValueError:
                pass
            return currency, low, high

    candidates = re.findall(rf"({_CURRENCY})\s*([\d,.]+[KkMm]?)", text, re.I)
    if candidates:
        hourly = "hour" in text.lower()
        for currency, number in candidates:
            value = _num_to_int(number)
            if not value:
                continue
            try:
                numeric = float(value)
            except ValueError:
                continue
            if (
                numeric >= 500
                or str(number).strip()[-1:] in "KkMm"
                or (hourly and numeric >= 10)
            ):
                return currency.strip(), value, value
        currency, number = candidates[0]
        value = _num_to_int(number)
        if value:
            return currency.strip(), value, value

    reverse = re.search(
        rf"([\d,.]+[KkMm]?)\s*({_CURRENCY})", text, re.I
    )
    if reverse:
        value = _num_to_int(reverse.group(1))
        if value:
            return reverse.group(2).strip(), value, value
    return "", "", ""


def _criteria(soup: BeautifulSoup) -> dict[str, str]:
    found = {"seniority_level": "", "employment_type": "", "job_function": "", "industries": ""}
    for item in soup.select("ul.description__job-criteria-list li"):
        header_el = item.select_one("h3")
        value_el = item.select_one("span.description__job-criteria-text") or item.select_one("span")
        header = clean_text(header_el.get_text(" ", strip=True) if header_el else "", 80).lower()
        value = clean_text(value_el.get_text(" ", strip=True) if value_el else "", 200)
        if not value:
            continue
        if "seniority" in header:
            found["seniority_level"] = value
        elif "employment" in header:
            found["employment_type"] = value
        elif "job function" in header:
            found["job_function"] = value
        elif "industr" in header:
            found["industries"] = (
                f"{found['industries']}, {value}" if found["industries"] else value
            )
    return found


def _education(text: str) -> str:
    match = re.search(
        r"(Bachelor[^.]{0,80}|Master[^.]{0,80}|Ph\.?D[^.]{0,80}|"
        r"B\.S\.[^.]{0,80}|M\.S\.[^.]{0,80}|Degree[^.]{0,80})",
        text,
        re.I,
    )
    return clean_text(match.group(0), 300) if match else ""


def parse_detail_html(html: str | bytes) -> dict[str, str]:
    """Parse a guest job-posting fragment into enrichment columns."""
    soup = BeautifulSoup(html or "", "lxml")
    title_el = soup.select_one("h2.top-card-layout__title")
    description_el = soup.select_one("div.show-more-less-html__markup") or soup.select_one(
        "div.description__text"
    )
    title = clean_text(title_el.get_text(" ", strip=True) if title_el else "", 300)
    description = clean_text(
        description_el.get_text(" ", strip=True) if description_el else "", 5000
    )
    if not title and not description:
        return {}

    criteria = _criteria(soup)
    currency, low, high = parse_salary(description)
    experience_min, experience_max = parse_experience(description)
    skills = [
        skill
        for skill in _COMMON_SKILLS
        if re.search(rf"\b{re.escape(skill)}\b", description, re.I)
    ]
    skills_el = soup.select_one("section.skills")
    if skills_el is not None:
        extra = clean_text(skills_el.get_text(" ", strip=True), 300)
        if extra:
            skills.append(extra)
    if not skills:
        match = re.search(r"Skills?:\s*([^\n]+)", description, re.I)
        if match:
            skills = [clean_text(match.group(1), 500)]

    salary = ""
    if low and high and low == high:
        salary = low
    elif low or high:
        salary = f"{low}-{high}" if low and high else (low or high)

    return {
        "job_title": title,
        "job_description": description,
        "seniority_level": criteria["seniority_level"],
        "employment_type": criteria["employment_type"],
        "job_function": criteria["job_function"],
        "industries": criteria["industries"],
        "skills": ", ".join(skills)[:500],
        "education": _education(description),
        "currency": currency[:20],
        "min_salary": low[:100],
        "max_salary": high[:100],
        "salary": salary[:100],
        "experience_min": experience_min,
        "experience_max": experience_max,
    }


# ---------------------------------------------------------------------------
# fetching
# ---------------------------------------------------------------------------

def _search_params(
    keywords: str,
    location: str,
    start: int,
    posted_within: int,
    remote_only: bool,
) -> dict[str, Any]:
    params: dict[str, Any] = {
        "keywords": keywords,
        "location": location,
        "start": start,
        "trk": "public_jobs_jobs-search-bar_search-submit",
    }
    if posted_within > 0:
        params["f_TPR"] = f"r{int(posted_within) * 86400}"
    if remote_only:
        params["f_WT"] = "2"
    return params


def fetch_search_page(
    keywords: str,
    location: str,
    start: int = 0,
    *,
    posted_within: int = 0,
    remote_only: bool = False,
) -> tuple[list[dict[str, str]], str]:
    response, status = _http_get(
        SEARCH_URL,
        _search_params(keywords, location, start, posted_within, remote_only),
    )
    if response is None or status != STATUS_OK:
        return [], status
    return parse_search_html(response.content), STATUS_OK


def fetch_job_detail(job_id: str, job_url: str = "") -> tuple[dict[str, str], str]:
    """Fetch one posting's description/criteria; never invents missing fields."""
    if not job_id and not job_url:
        return {}, DETAIL_UNAVAILABLE
    url = DETAIL_URL.format(job_id=job_id) if job_id else job_url
    response, status = _http_get(url, timeout=15.0)
    parsed: dict[str, str] = {}
    if response is not None and status == STATUS_OK:
        parsed = parse_detail_html(response.content)

    failures = [status]
    if not parsed and job_url:
        # The guest detail endpoint is throttled far more aggressively than
        # the public posting page (especially from datacenter IPs), so use the
        # page as a fallback whenever the detail call did not return content.
        fallback, fallback_status = _http_get(job_url, timeout=20.0)
        failures.append(fallback_status)
        if fallback is not None and fallback_status == STATUS_OK:
            parsed = parse_detail_html(fallback.content)

    if parsed:
        return parsed, DETAIL_OK
    if STATUS_RATE_LIMITED in failures:
        return {}, STATUS_RATE_LIMITED
    if STATUS_BLOCKED in failures:
        return {}, "BLOCKED"
    return {}, DETAIL_UNAVAILABLE


def search_jobs(
    *,
    company: str = "",
    title: str = "",
    location: str = "",
    max_jobs: int = 25,
    match_company: bool = True,
    company_threshold: float = 80.0,
    posted_within: int = 0,
    remote_only: bool = False,
    fetch_details: bool = False,
) -> tuple[list[dict[str, Any]], str, str]:
    """Search LinkedIn for one company/title/location combination.

    Returns ``(jobs, status, note)``. ``jobs`` may contain partial results
    when LinkedIn starts throttling mid-pagination; ``status`` says so
    instead of pretending the result is complete.
    """
    company = clean_text(company, 300)
    title = clean_text(title, 300)
    location = clean_text(location, 200)
    keywords = " ".join(part for part in (title, company) if part).strip()
    if not keywords:
        return [], STATUS_NO_QUERY, "Provide a company or a job title to search."

    try:
        max_jobs = max(1, min(100, int(max_jobs)))
    except (TypeError, ValueError):
        max_jobs = 25
    try:
        posted_within = max(0, min(365, int(posted_within)))
    except (TypeError, ValueError):
        posted_within = 0
    try:
        company_threshold = max(0.0, min(100.0, float(company_threshold)))
    except (TypeError, ValueError):
        company_threshold = 80.0

    cache_key = (
        company.lower(),
        title.lower(),
        location.lower(),
        max_jobs,
        bool(match_company),
        company_threshold,
        posted_within,
        bool(remote_only),
        bool(fetch_details),
    )
    cached = _cache_get(cache_key)
    if cached is not None:
        return cached

    collected: list[dict[str, Any]] = []
    seen: set[str] = set()
    raw_found = 0
    filtered_out = 0
    status = STATUS_OK
    note = ""
    filter_by_company = bool(company and match_company)

    for page in range(MAX_PAGES):
        start = page * PAGE_SIZE
        cards, page_status = fetch_search_page(
            keywords,
            location,
            start,
            posted_within=posted_within,
            remote_only=remote_only,
        )
        if page_status != STATUS_OK:
            status = (
                STATUS_PARTIAL if collected else page_status
            )
            if page_status == STATUS_RATE_LIMITED:
                note = (
                    "LinkedIn's guest endpoint rate-limited this search "
                    "(HTTP 429). Wait a minute and run it again; nothing "
                    "was fabricated."
                )
            elif page_status == STATUS_BLOCKED:
                note = (
                    "LinkedIn blocked the anonymous request (HTTP 999/403). "
                    "Try again later or from another network."
                )
            else:
                note = f"LinkedIn search failed: {page_status}."
            break

        if not cards:
            break
        raw_found += len(cards)

        for card in cards:
            score = (
                company_match_score(company, card["company_name"])
                if filter_by_company
                else 100.0
            )
            if filter_by_company and score < company_threshold:
                filtered_out += 1
                continue
            key = card["job_id"] or card["job_url"] or (
                f"{card['job_title']}|{card['company_name']}|{card['job_location']}"
            )
            if key in seen:
                continue
            seen.add(key)
            row: dict[str, Any] = dict(card)
            row["match_percentage"] = f"{score:.1f}"
            collected.append(row)
            if len(collected) >= max_jobs:
                break
        if len(collected) >= max_jobs:
            break
        if len(cards) < PAGE_SIZE:
            break

    if collected:
        collected = collected[:max_jobs]
        for row in collected:
            if fetch_details:
                detail, detail_status = fetch_job_detail(
                    row.get("job_id", ""), row.get("job_url", "")
                )
                if detail_status == STATUS_RATE_LIMITED:
                    row["detail_status"] = STATUS_RATE_LIMITED
                elif detail_status == "BLOCKED":
                    row["detail_status"] = "BLOCKED"
                elif detail_status == DETAIL_OK:
                    row.update(detail)
                    row["detail_status"] = DETAIL_OK
                else:
                    row["detail_status"] = DETAIL_UNAVAILABLE
            else:
                row["detail_status"] = "SKIPPED"
        if not note:
            if status == STATUS_PARTIAL:
                note = (
                    f"{len(collected)} job(s) found before LinkedIn started "
                    "rate-limiting further pages."
                )
            else:
                note = f"{len(collected)} job(s) found."
        _cache_set(cache_key, collected, status, note)
        return collected, status, note

    if status in (STATUS_RATE_LIMITED, STATUS_BLOCKED) or status.startswith(STATUS_ERROR):
        return [], status, note or "LinkedIn returned no usable response."
    if filter_by_company and filtered_out:
        note = (
            f"LinkedIn returned postings but none matched company "
            f"'{company}' at the {company_threshold:.0f}% threshold."
        )
        _cache_set(cache_key, [], STATUS_NO_JOBS, note)
        return [], STATUS_NO_JOBS, note
    note = "LinkedIn returned no postings for this search."
    _cache_set(cache_key, [], STATUS_NO_JOBS, note)
    return [], STATUS_NO_JOBS, note
