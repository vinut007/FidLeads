"""Careers Page Finder processor (Phase 2 · Lead Generation).

Port of the reference implementation
`vinut007/COMPANY-CAREERS-PAGE--FINDING` (`find_careers.py`), adapted for
FIDLEADS — plain HTTP only (the reference is already requests+bs4, no browser):

1. **Direct path probe** — parallel GETs to `/careers`, `/jobs`,
   `/open-positions`, `/vacancies`, `/join-us`… plus `careers.domain` /
   `jobs.domain` subdomains. First page that validates as a real careers
   page wins (common paths ranked ahead of exotic ones).
2. **Homepage link scan** — fetch the homepage, collect same-domain anchors
   whose URL or anchor text looks careers-related, validate candidates
   concurrently.
3. **CTA drill-down** — from the careers landing page, follow "View Jobs",
   "Current Openings", "Life at X"… style links (140+ real-world CTA
   labels, `data-href`/`onclick` button patterns) up to `drill_hops` deep
   to the page that actually lists jobs (JobPosting JSON-LD / listing
   signals).
4. **Validation + same-domain rule** — external ATS boards (greenhouse,
   lever, workday, indeed, linkedin…) are rejected: the careers URL must
   live on the company's own domain or a subdomain of it.

Every fetch passes the SSRF guard (`app.core.net_safety`), including each
redirect hop. One record = one company domain → one output row, processed
through the shared job engine (batching, retries, credits, history).
"""
from __future__ import annotations

import random
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any
from urllib.parse import urljoin, urlparse

import requests
from bs4 import BeautifulSoup

from app.core.net_safety import UnsafeURLError, assert_safe_url
from app.engine.processors import register_processor

# --------------------------------------------------------------------------
# constants (ported from find_careers.py)
# --------------------------------------------------------------------------

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
}

# English + major EU language paths
CAREER_PATHS = [
    "/careers", "/careers/", "/career", "/jobs", "/jobs/", "/job",
    "/open-positions", "/open-positions/", "/vacancies", "/vacancies/",
    "/opportunities", "/opportunities/", "/join-us", "/join-us/",
    "/join-our-team", "/join-our-team/", "/work-with-us", "/work-with-us/",
    "/work-for-us", "/work-for-us/", "/we-are-hiring", "/hiring",
    "/about/careers", "/about/careers/", "/company/careers",
    "/company/careers/", "/about/jobs", "/company/jobs",
    "/en/careers", "/en/jobs", "/us/careers", "/careers.html",
    "/careers.php", "/jobs.html", "/employment", "/life-at",
    # Multi-language
    "/karriere", "/karriere/", "/stellenangebote", "/offene-stellen",
    "/carrieres", "/carrieres/", "/recrutement", "/nos-offres",
    "/empleo", "/empleo/", "/trabaja-con-nosotros", "/ofertas-de-empleo",
    "/vacatures", "/vacatures/", "/werken-bij",
    "/vagas", "/vagas/", "/trabalhe-conosco",
    "/carriera", "/lavora-con-noi", "/posizioni-aperte",
    "/lediga-jobb", "/jobba-hos-oss",
    "/kariera", "/oferty-pracy",
]

CAREER_LINK_RE = re.compile(
    r"\b(career|careers|job|jobs|job-opening|job-posting|vacan|open-position|"
    r"join[-_ ]?us|join[-_ ]?our[-_ ]?team|work[-_ ]?(with|for|at)[-_ ]?us|"
    r"we[-_ ]?are[-_ ]?hiring|hiring|opportunit|talent|recruit|"
    r"internship[-_ ]?(program|job|opportunit|position|career)|"
    r"student[-_ ]?(job|employ|opportunit|position|career)|"
    # EU languages
    r"karriere|stellenangebote|offene[-_ ]?stellen|"
    r"carri[eè]res?|recrutement|offres?[-_ ]?d[-_ ]?emploi|"
    r"empleo|vacatures|werken[-_ ]?bij|vagas|carriera|"
    r"lavora[-_ ]?con[-_ ]?noi|lediga[-_ ]?jobb|oferty[-_ ]?pracy)\b",
    re.I,
)

BAD_EXT = re.compile(
    r"\.(pdf|jpg|jpeg|png|gif|svg|css|js|zip|docx?|xlsx?|mp4|webp|ico|woff2?)(\?|$)",
    re.I,
)

# External job boards / social — never accepted as careers URL (same-domain rule)
EXTERNAL_HOSTS = (
    "linkedin.com", "facebook.com", "x.com", "twitter.com", "instagram.com",
    "youtube.com", "glassdoor.", "indeed.", "ziprecruiter.", "monster.com",
    "greenhouse.io", "lever.co", "ashbyhq.com", "workable.com", "smartrecruiters.com",
    "bamboohr.com", "workday.com", "myworkdayjobs.com", "icims.com", "jobvite.com",
    "recruitee.com", "personio.", "breezy.hr", "teamtailor.com", "jazz.co",
    "google.com", "bing.com", "yahoo.com",
)

# Subdomains to try on company domain
SUBDOMAIN_PREFIXES = ["careers", "jobs"]

# Reject event/news-style pages that merely mention "career" (false positives)
EVENT_RE = re.compile(
    r"(career[-_]?(connect|fair|day|week|month|night|expo|event|forum|series|talk|chat|webinar)|"
    r"job[-_]?(fair|day|event|workshop)|hiring[-_]?event|college[-_]?(career|recruiting)|"
    r"(spring|fall|winter|summer)[-_ ]?(career|job)[-_ ]?(fair|day|event)|"
    r"20\d\d[-_ ]?(career|job)|"
    r"(internship|student)[-_]?(housing|dorm|residence|life|services?|portal|accommodation)|"
    r"conference[-_]?services?|event[-_]?services?|"
    r"career[-_]?services?(?!\s*(job|position|opening|employ))|"
    r"/about/conference|/housing|/residence[-_]?life|/student[-_]?life)",
    re.I,
)

# Paths that typically hold the actual job listings (deeper than careers landing)
JOBS_LIST_PATH_RE = re.compile(
    r"(open[-_]?(position|role|job|vacanc)|"
    r"job[-_]?(opportunit|opening|vacanc|listing|search|board|available)|"
    r"current[-_]?(opening|vacanc|job)|"
    r"search[-_]?job|view[-_]?job|see[-_]?(our[-_]?)?(job|position|opening)|"
    r"available[-_]?(position|job|role)|"
    r"browse[-_]?job|explore[-_]?(job|role|position|opportunit)|"
    r"/jobs?/|/vacanc|/offre|/stelle|/empleo|/vaga|/posizion|"
    r"(career|job)s?/(search|list|openings?|opportunities?|positions?)|"
    r"job[-_]?opportunit|careers?/open|careers?/job|"
    r"role[s]?/|position[s]?/| openings?/|"
    r"openings?(/|$)|"
    r"/search(/|$)|"
    r"/find[-_]?job|/job[-_]?search|/job[-_]?list)",
    re.I,
)

# Anchor/button text that points to the real listings page (140+ CTA labels).
JOBS_LIST_TEXT_RE = re.compile(
    r"(?:"
    r"open[-_ ]?(position|role|job|vacanc|ing)s?|"
    r"view[-_ ]?(job|position|role|opening)s?|"
    r"view[-_ ]?(our|all|current|available|latest|new|featured)[-_ ]?(opening|job|position|role|vacanc|opportunit)s?|"
    r"search[-_ ]?(job|opening|position|role|vacanc|opportunit|career)s?|"
    r"see[-_ ]?(all[-_ ]?)?(job|position|opening|available|role|vacanc|opportunit)s?|"
    r"see[-_ ]?(our|all|current|available|open)[-_ ]?(opening|job|position|role|vacanc|opportunit)s?|"
    r"current[-_ ]?(opening|vacanc|job|opportunit|position|role)s?|"
    r"available[-_ ]?(job|role|position|opening|vacanc|opportunit)s?|"
    r"latest[-_ ]?(job|opening|role|position|vacanc)s?|"
    r"new[-_ ]?(job|opening|role|position|opportunit|vacanc)s?|"
    r"featured[-_ ]?(job|role|position|opening)s?|"
    r"recently[-_ ]?posted[-_ ]?(job|role|position|opening)s?|"
    r"all[-_ ]?(job|opening|role|position|vacanc|opportunit)s?|"
    r"browse[-_ ]?(job|opening|position|role|vacanc|opportunit|career)s?|"
    r"explore[-_ ]?(job|role|position|opening|opportunit|career|available|open)s?|"
    r"discover[-_ ]?(job|role|position|opening|opportunit|career|vacanc)s?|"
    r"view[-_ ]?opportunit|discover[-_ ]?opportunit|"
    r"find[-_ ]?(a[-_ ]?)?(job|role|position|opening|next[-_ ]?role)|"
    r"find[-_ ]?(your[-_ ]?)?(role|future|position|job)|"
    r"job[-_ ]?(opportunit|opening|vacanc|listing|search|available|portal|board|detail)s?|"
    r"career[-_ ]?(opportunit|search|portal|detail)s?|"
    r"employment[-_ ]?(opportunit|s)?|"
    r"work[-_ ]?(opportunit|s)?|"
    r"recruitment([-_ ]?opportunit)?s?|"
    r"vacanc(y|ies)|"
    r"position[s]?|"
    r"\broles?\b|"
    r"(explore|discover|view|browse|search|go[-_ ]?to|visit)[-_ ]?careers?|"
    r"careers?\s+at\b|"
    r"life\s+at\b|"
    r"careers?|"
    r"career[-_ ]?portal|job[-_ ]?portal|applicant[-_ ]?portal|candidate[-_ ]?portal|"
    r"external[-_ ]?careers?|visit[-_ ]?(careers?|job)[-_ ]?site|"
    r"go[-_ ]?to[-_ ]?(careers?|jobs?)|"
    r"join[-_ ]?(our[-_ ]?)?(team|us|talent|network|community)|"
    r"work[-_ ]?(with|for|at)[-_ ]?us|"
    r"build[-_ ]?your[-_ ]?career|start[-_ ]?your[-_ ]?career|grow[-_ ]?with[-_ ]?us|"
    r"make[-_ ]?an[-_ ]?impact|your[-_ ]?career[-_ ]?starts[-_ ]?here|"
    r"meet[-_ ]?our[-_ ]?team|"
    r"we['’]?re[-_ ]?hiring|we[-_ ]?are[-_ ]?hiring|now[-_ ]?hiring|hiring[-_ ]?now|"
    r"teams?[-_ ]?hiring|departments?[-_ ]?hiring|"
    r"apply[-_ ]?(now|here|today|online|for[-_ ]?(this[-_ ]?)?job|for[-_ ]?position)|"
    r"submit[-_ ]?(application|your[-_ ]?resume|application)|"
    r"view[-_ ]?(job[-_ ]?)?details?|read[-_ ]?more|learn[-_ ]?more|"
    r"i[-_ ]?m[-_ ]?interested|"
    r"upload[-_ ]?resume|register[-_ ]?your[-_ ]?interest|"
    r"(sign[-_ ]?up|create|get|start)[-_ ]?for[-_ ]?job[-_ ]?alerts?|"
    r"job[-_ ]?alerts?|"
    r"talent[-_ ]?community|talent[-_ ]?network|"
    r"connect[-_ ]?with[-_ ]?recruiters?|"
    r"jobs?[-_ ]?by[-_ ]?(location|department|team)|"
    r"locations?\\b|"
    r"(engineering|software[-_ ]?engineering|technology|tech|backend|developer|it)[-_ ]?(jobs?|careers?|opportunit|roles?)|"
    r"(internship|graduate|early[-_ ]?careers?|university[-_ ]?recruiting|campus[-_ ]?recruiting|student)[-_ ]?(opportunit|job|program|s)?|"
    r"entry[-_ ]?level[-_ ]?jobs?|"
    r"experienced[-_ ]?professionals?|professional[-_ ]?careers?|"
    r"remote[-_ ]?jobs?|work[-_ ]?from[-_ ]?home[-_ ]?jobs?|"
    r"contract[-_ ]?opportunit|full[-_ ]?time[-_ ]?jobs?|part[-_ ]?time[-_ ]?jobs?|"
    r"join[-_ ]?our[-_ ]?(engineering|tech)[-_ ]?team|"
    r"^\s*(jobs?|careers?|positions?|roles?|openings?|vacanc\w*|opportunit\w*|internships?|graduates?)\s*$|"
    r"offene[-_ ]?stellen|stellenangebot|"
    r"carri[eè]res?|emploi|offres?[-_ ]?d[-_ ]?emploi|recrutement|nos[-_ ]?offres|"
    r"empleo|ofertas?[-_ ]?de[-_ ]?empleo|trabaja[-_ ]?con[-_ ]?nosotros|"
    r"vacatures|werken[-_ ]?bij|"
    r"vagas|trabalhe[-_ ]?conosco|"
    r"carriera|lavora[-_ ]?con[-_ ]?noi|posizioni[-_ ]?aperte|"
    r"lediga[-_ ]?jobb|jobba[-_ ]?hos[-_ ]?oss|"
    r"kariera|oferty[-_ ]?pracy"
    r")",
    re.I,
)

# Generic CTA text — weaker signal, only used when path also looks jobs-related
GENERIC_CTA_TEXT_RE = re.compile(
    r"(check[-_ ]?(it|this|them)?[-_ ]?(out)?|"
    r"learn[-_ ]?more|read[-_ ]?more|see[-_ ]?more|"
    r"click[-_ ]?here|more[-_ ]?info|details?|"
    r"explore|discover|get[-_ ]?started|go|"
    r"continue|proceed|next|view[-_ ]?more)",
    re.I,
)

# Signals that a page actually lists jobs (not just careers marketing copy)
JOB_LISTING_SIGNALS_RE = re.compile(
    r"(apply now|apply online|job description|full[-_ ]?time|part[-_ ]?time|"
    r"remote|on[-_ ]?site|hybrid|department|location|requisition|"
    r"\b\d+\s+(open|job|position)|openings?\b|we.?re hiring|"
    r"equal opportunity|benefits?\b|salary|compensation)",
    re.I,
)

JOB_POSTING_JSONLD_RE = re.compile(r'"@type"\s*:\s*"JobPosting"', re.I)

MAX_PATH_PROBES = 20
HOMEPAGE_LINK_LIMIT = 10
INNER_PROBE_WORKERS = 8
MAX_REDIRECTS = 5


# --------------------------------------------------------------------------
# domain helpers
# --------------------------------------------------------------------------


def normalize_domain(d: Any) -> str | None:
    """`example.com` / `https://example.com/about` / `www.example.com` → host.

    Keeps an explicit port (fixture/testing) but drops the scheme, path,
    query and fragment.
    """
    d = str(d or "").strip()
    if not d or d.lower() in ("nan", "none", "null", ""):
        return None
    d = re.sub(r"^https?://", "", d, flags=re.I).strip("/")
    d = d.split("/")[0].split("?")[0].split("#")[0]
    if not d or "." not in d.split(":")[0]:
        return None
    return d.lower()


def home_url(raw: Any, domain: str) -> str:
    """Scheme from the user's input (http:// kept as-is), else https."""
    if str(raw or "").lower().startswith("http://"):
        return "http://" + domain
    return "https://" + domain


def ensure_url(base: str, path: str) -> str:
    if not base.startswith(("http://", "https://")):
        base = "https://" + base
    return base.rstrip("/") + path


def domain_matches(url: str, base_domain: str) -> bool:
    """True if url host is base_domain or its subdomain (same site only)."""
    host = urlparse(url).netloc.lower().replace("www.", "")
    base = base_domain.lower().replace("www.", "")
    if not host or not base:
        return False
    return host == base or host.endswith("." + base)


def is_external(url: str, base_domain: str) -> bool:
    if any(e in urlparse(url).netloc.lower() for e in EXTERNAL_HOSTS):
        return True
    return not domain_matches(url, base_domain)


# --------------------------------------------------------------------------
# page classification
# --------------------------------------------------------------------------


def looks_like_careers(url: str, text: str = "") -> bool:
    if BAD_EXT.search(url):
        return False
    if any(e in urlparse(url).netloc.lower() for e in EXTERNAL_HOSTS):
        return False
    path_q = urlparse(url).path + "?" + (urlparse(url).query or "")
    if EVENT_RE.search(path_q) or EVENT_RE.search(text):
        return False
    return bool(CAREER_LINK_RE.search(url + " " + text))


def page_is_careers(html: str, url: str) -> bool:
    """Validate fetched page really is a careers/jobs page (reduce false positives)."""
    soup = BeautifulSoup(html, "html.parser")
    title = soup.title.get_text(" ").lower() if soup.title else ""
    h1s = " ".join(h.get_text(" ").lower() for h in soup.find_all("h1")[:3])
    meta = ""
    m = soup.find("meta", attrs={"name": "description"})
    if m and m.get("content"):
        meta = m["content"].lower()
    path = urlparse(url).path.lower()
    hay = title + " " + h1s + " " + meta + " " + path
    if EVENT_RE.search(hay):
        return False
    strong = re.search(
        r"(career|job|we are hiring|join (us|our team)|open (roles|positions)|"
        r"current (openings|vacancies)|karriere|carri[eè]res?|empleo|vacatures|vagas)",
        hay,
    )
    if strong:
        return True
    # Weak: body has multiple job-listing signals
    body = soup.get_text(" ").lower()
    signals = sum(
        k in body
        for k in (
            "apply now", "open position", "job description", "requirements",
            "what you'll do", "location", "full-time", "department",
        )
    )
    return signals >= 3


def extract_career_links(page_url: str, html: str, base_domain: str) -> list[str]:
    """Same-domain career links from a page's anchors."""
    soup = BeautifulSoup(html, "html.parser")
    found: list[str] = []
    for a in soup.find_all("a", href=True):
        href = a["href"].strip()
        if not href or href.startswith(("#", "mailto:", "tel:", "javascript:")):
            continue
        full = urljoin(page_url, href).split("#")[0]
        if not full.startswith(("http://", "https://")):
            continue
        if BAD_EXT.search(full):
            continue
        text = " ".join(a.get_text(" ").split())
        if not looks_like_careers(full, text):
            continue
        if is_external(full, base_domain):
            continue
        if full.rstrip("/") == page_url.rstrip("/"):
            continue
        found.append(full)
    seen: set[str] = set()
    uniq: list[str] = []
    for u in found:
        k = u.rstrip("/").lower()
        if k not in seen:
            seen.add(k)
            uniq.append(u)
    return uniq


def looks_like_jobs_list_page(html: str, url: str) -> bool:
    """Heuristic: does this page actually list individual job openings?"""
    if JOB_POSTING_JSONLD_RE.search(html):
        return True
    soup = BeautifulSoup(html, "html.parser")
    text = soup.get_text(" ").lower()
    if len(JOB_LISTING_SIGNALS_RE.findall(text)) >= 2:
        return True
    job_links = 0
    for a in soup.find_all("a", href=True):
        href = a["href"].lower()
        atext = a.get_text(" ").lower()
        if re.search(r"(/job[s]?/|job[-_]?id=|/position/|/opening/|requisition)", href) or (
            re.search(r"apply", atext) and len(atext) < 60
        ):
            job_links += 1
    return job_links >= 3


def looks_like_url_jobsish(url: str) -> bool:
    parsed = urlparse(url)
    host = parsed.netloc.lower()
    if re.search(r"^(careers?|jobs?|talent|hr)\.", host) or re.search(
        r"\.(careers?|jobs)\.", host
    ):
        return True
    return bool(
        re.search(
            r"(job|position|role|opening|vacanc|opportunit|career|hire|apply|talent|search)",
            parsed.path,
            re.I,
        )
    )


# --------------------------------------------------------------------------
# SSRF-safe fetch (per-hop validation, manual redirect loop)
# --------------------------------------------------------------------------


def fetch(
    url: str, timeout: float, session: requests.Session
) -> tuple[int, str, str] | None:
    """GET with per-hop SSRF validation.

    Returns (status_code, final_url, body) — body is only filled for
    HTML-ish 2xx responses. `None` = network failure / bad content.
    403/429 are returned so the caller can report `blocked`.
    """
    tmo = (min(4.0, timeout), timeout)
    current = url
    for _ in range(MAX_REDIRECTS + 1):
        assert_safe_url(current)  # raises UnsafeURLError (caller reports it)
        try:
            r = session.get(
                current, headers=HEADERS, timeout=tmo,
                allow_redirects=False, verify=True,
            )
        except requests.exceptions.SSLError:
            try:
                r = session.get(
                    current, headers=HEADERS, timeout=tmo,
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
            if not re.match(r"^https?://", current, re.I):
                return None
            continue
        if r.status_code in (403, 429):
            return (r.status_code, r.url or current, "")
        if r.status_code >= 400:
            return (r.status_code, r.url or current, "")
        ctype = r.headers.get("Content-Type", "")
        if ctype and not any(k in ctype for k in ("html", "xml", "text")):
            return (r.status_code, r.url or current, "")
        return (r.status_code, r.url or current, r.text)
    return None


# --------------------------------------------------------------------------
# stage 1: direct path probe (parallel)
# --------------------------------------------------------------------------


def probe_one_path(
    url: str, base_domain: str, timeout: float, session: requests.Session
) -> tuple[int, str | None, str | None]:
    """Probe a single URL → (priority, result_url, how) or (999+, None, None).

    Priority: lower = better (common paths first).
    """
    if is_external(url, base_domain):
        return (999, None, None)
    try:
        got = fetch(url, timeout, session)
    except UnsafeURLError:
        return (999, None, None)
    except Exception:  # noqa: BLE001 - isolate one probe
        return (998, None, None)
    if got is None:
        return (998, None, None)
    status, final, body = got
    if status == 200 and body:
        if is_external(final, base_domain):
            return (999, None, None)
        if page_is_careers(body, final):
            return (0, final, "direct path")
        return (50, None, None)  # 200 but not careers-like — soft signal
    if status in (403, 429):
        path_part = urlparse(url).path.lower()
        if re.search(
            r"(career|job|hiring|vacanc|karriere|carri[eè]re|empleo|vacature|vaga)",
            path_part,
        ):
            return (10, url, f"blocked (HTTP {status})")
    return (998, None, None)


def probe_direct_paths(
    home: str,
    base_domain: str,
    timeout: float,
    session: requests.Session,
    max_probes: int,
    deadline: float,
) -> tuple[str | None, str | None]:
    """Probe common careers paths + subdomains in parallel (same domain only)."""
    candidates: list[tuple[int, str]] = []
    for i, path in enumerate(CAREER_PATHS[:max_probes]):
        candidates.append((i, ensure_url(home, path)))
    base_no_www = base_domain.replace("www.", "")
    idx = len(candidates)
    for prefix in SUBDOMAIN_PREFIXES:
        candidates.append((idx, f"https://{prefix}.{base_no_www}/careers"))
        candidates.append((idx + 1, f"https://{prefix}.{base_no_www}/"))
        idx += 2
    if not candidates or time.time() > deadline:
        return None, None

    results: list[tuple[int, str, str]] = []
    with ThreadPoolExecutor(max_workers=min(INNER_PROBE_WORKERS, len(candidates))) as pex:
        futs = {
            pex.submit(probe_one_path, url, base_domain, timeout, session): prio
            for prio, url in candidates
        }
        for fut in as_completed(futs):
            prio_base = futs[fut]
            try:
                _prio, rurl, how = fut.result()
            except Exception:  # noqa: BLE001
                continue
            if rurl and how:
                results.append((prio_base, rurl, how))

    if results:
        results.sort(key=lambda x: x[0])
        _p, rurl, how = results[0]
        return rurl, how
    return None, None


# --------------------------------------------------------------------------
# stage 2: homepage link scan
# --------------------------------------------------------------------------


def scan_homepage_links(
    home: str,
    base_domain: str,
    timeout: float,
    session: requests.Session,
    deadline: float,
) -> tuple[str | None, str | None]:
    """Scan homepage for same-domain career links; validate candidates in parallel."""
    home_page: tuple[str, str, str] | None = None
    for scheme in ("https://", "http://"):
        target = home if home.startswith(scheme) else scheme + base_domain
        try:
            got = fetch(target, timeout, session)
        except UnsafeURLError:
            return None, "blocked (unsafe URL)"
        except Exception:  # noqa: BLE001
            continue
        if got and got[0] < 400 and got[2]:
            home_page = got
            break
    if not home_page:
        return None, "site unreachable"
    if time.time() > deadline:
        return None, "site unreachable"

    links = extract_career_links(home_page[1], home_page[2], base_domain)
    if not links:
        return None, "not found"

    def _check(cand: str) -> str | None:
        try:
            got = fetch(cand, timeout, session)
        except Exception:  # noqa: BLE001
            return None
        if got and got[0] < 400 and not is_external(got[1], base_domain):
            if page_is_careers(got[2], got[1]):
                return got[1]
        return None

    checked = links[:HOMEPAGE_LINK_LIMIT]
    with ThreadPoolExecutor(max_workers=min(INNER_PROBE_WORKERS, len(checked))) as pex:
        futs = [pex.submit(_check, c) for c in checked]
        for fut in as_completed(futs):
            hit = fut.result()
            if hit:
                return hit, "homepage link"

    # Fallback: first candidate without deep validation
    return links[0], "homepage link (unverified)"


# --------------------------------------------------------------------------
# stage 3: CTA drill-down to the real job-listings page
# --------------------------------------------------------------------------


def score_candidate(url: str, text: str = "") -> int:
    """0 = not a listings CTA; higher = stronger match."""
    path_q = urlparse(url).path + "?" + (urlparse(url).query or "")
    if EVENT_RE.search(path_q) or EVENT_RE.search(text):
        return 0
    s = 0
    if re.search(r"\b(jobs?|openings?|vacanc\w*|positions?|roles?)\b", text, re.I):
        s += 4
    if JOBS_LIST_PATH_RE.search(path_q):
        s += 3
    if JOBS_LIST_TEXT_RE.search(text):
        s += 3
    elif GENERIC_CTA_TEXT_RE.search(text) and re.search(
        r"(job|position|role|opening|vacanc|opportunit|career|hire)", path_q, re.I
    ):
        s += 1
    elif re.fullmatch(
        r"(jobs?|careers?|positions?|roles?|openings?|vacanc\w*|opportunit\w*|hiring|join us)",
        text.strip(),
        re.I,
    ):
        s += 2
    if s and looks_like_url_jobsish(url):
        s += 1
    return s


def drill_to_jobs_page(
    careers_url: str,
    base_domain: str,
    timeout: float,
    session: requests.Session,
    max_hops: int,
    deadline: float,
) -> tuple[str, str]:
    """From a careers landing page, follow links to the actual job-listings page.

    Returns (jobs_url, how). Falls back to the original careers_url.
    """
    best = careers_url
    best_how = "careers landing"
    visited: set[str] = set()
    frontier = [careers_url]
    candidates: list[tuple[float, str, str]] = []  # (score, url, how)

    for hop in range(max_hops):
        if time.time() > deadline:
            break
        next_frontier: list[str] = []
        for page_url in frontier:
            if time.time() > deadline:
                break
            try:
                got = fetch(page_url, timeout, session)
            except Exception:  # noqa: BLE001
                continue
            if not got or got[0] >= 400 or is_external(got[1], base_domain):
                continue
            status, final, html = got
            if not html:
                continue
            key = final.rstrip("/").lower()
            if key in visited:
                continue
            visited.add(key)

            # This page itself may be a real listings page (deeper = better)
            path = urlparse(final).path
            if path.strip("/") and looks_like_jobs_list_page(html, final):
                base_score = 5 + len([p for p in path.split("/") if p])
                if JOBS_LIST_PATH_RE.search(path):
                    base_score += 3
                candidates.append((base_score, final, f"jobs list (hop {hop + 1})"))

            soup = BeautifulSoup(html, "html.parser")

            # 1) <a href> links
            for a in soup.find_all("a", href=True):
                href = a["href"].strip()
                if not href or href.startswith(("#", "mailto:", "tel:", "javascript:")):
                    continue
                full = urljoin(final, href).split("#")[0]
                if not full.startswith(("http://", "https://")):
                    continue
                if BAD_EXT.search(full) or is_external(full, base_domain):
                    continue
                if full.rstrip("/").lower() in visited:
                    continue
                text = " ".join(a.get_text(" ").split())
                s = score_candidate(full, text)
                if s > 0:
                    depth = len([p for p in urlparse(full).path.split("/") if p])
                    candidates.append(
                        (s + depth * 0.1, full, f"link CTA hop {hop + 1}: {text[:40]!r}")
                    )
                    next_frontier.append(full)

            # 2) buttons/elements with data-href / onclick navigation
            for el in soup.find_all(["button", "a", "span", "div", "li"]):
                text = " ".join(el.get_text(" ").split())
                if not text or len(text) > 80:
                    continue
                if not re.search(
                    r"\b(jobs?|openings?|vacanc\w*|positions?|roles?|careers?)\b",
                    text,
                    re.I,
                ):
                    continue
                for attr in ("data-href", "data-url", "data-link", "data-target", "data-action-url"):
                    href = (el.get(attr) or "").strip()
                    if not href or not href.startswith(("http://", "https://", "/")):
                        continue
                    full = urljoin(final, href).split("#")[0]
                    if not full.startswith(("http://", "https://")):
                        continue
                    if BAD_EXT.search(full) or is_external(full, base_domain):
                        continue
                    if full.rstrip("/").lower() in visited:
                        continue
                    s = score_candidate(full, text)
                    if s > 0:
                        depth = len([p for p in urlparse(full).path.split("/") if p])
                        candidates.append(
                            (s + depth * 0.1, full, f"button attr hop {hop + 1}: {text[:40]!r}")
                        )
                        next_frontier.append(full)
                onclick = el.get("onclick") or ""
                m = re.search(
                    r"(?:location(?:\.href)?|window\.open)\s*[=(]\s*['\"]([^'\"]+)['\"]",
                    onclick,
                )
                if m:
                    href = m.group(1).strip()
                    if href.startswith(("/", "http://", "https://")):
                        full = urljoin(final, href).split("#")[0]
                        if (
                            full.startswith(("http://", "https://"))
                            and not is_external(full, base_domain)
                            and not BAD_EXT.search(full)
                            and full.rstrip("/").lower() not in visited
                        ):
                            s = score_candidate(full, text)
                            if s > 0:
                                candidates.append((s + 1, full, f"onclick hop {hop + 1}: {text[:40]!r}"))
                                next_frontier.append(full)

            next_frontier = list(dict.fromkeys(next_frontier))[:12]

        if not next_frontier:
            break
        frontier = next_frontier

    if candidates:
        candidates.sort(key=lambda x: x[0], reverse=True)
        for _score, cand_url, cand_how in candidates:
            if cand_url.rstrip("/").lower() == careers_url.rstrip("/").lower():
                continue  # not better than the landing page we already have
            if _score < 3:
                break
            # Prefer cleaner URL among near-equal scores (strip noisy query strings)
            clean = re.sub(
                r"[?&](createNewAlert|q|locationsearch|geolocation|optionsFacetsDD_\w+|searchby)=[^&]*",
                "",
                cand_url,
            )
            clean = re.sub(r"[?&]+$", "", clean).rstrip("?&")
            target = cand_url
            if (
                clean.startswith("http")
                and clean.rstrip("/").lower() != cand_url.rstrip("/").lower()
                and (JOBS_LIST_PATH_RE.search(urlparse(clean).path) or looks_like_url_jobsish(clean))
            ):
                target = clean
            # Resolve redirects + drop dead candidates (a CTA pointing at a
            # 404 must never win over a validated listings page).
            try:
                got = fetch(target, timeout, session)
            except Exception:  # noqa: BLE001
                continue
            if got and got[0] < 400 and got[2] and not is_external(got[1], base_domain):
                return got[1], cand_how

    return best, best_how


# --------------------------------------------------------------------------
# orchestration
# --------------------------------------------------------------------------


def check_company(
    domain: str,
    home: str,
    timeout: float,
    max_secs: float,
    max_path_probes: int,
    drill_hops: int,
    session: requests.Session,
) -> tuple[str | None, str]:
    """Run the 3 stages for one domain → (careers_url, status_detail)."""
    d = normalize_domain(domain)
    if not d:
        return None, "invalid domain"

    base_domain = d
    deadline = time.time() + max_secs

    careers_url: str | None = None
    how: str | None = None

    # 1) Direct path + subdomain probes
    url, how1 = probe_direct_paths(
        home, base_domain, timeout, session, max_path_probes, deadline
    )
    if url:
        careers_url, how = url, how1

    # 2) Homepage link scan
    how2: str | None = None
    if not careers_url and time.time() < deadline:
        url, how2 = scan_homepage_links(home, base_domain, timeout, session, deadline)
        if url and not is_external(url, base_domain):
            careers_url, how = url, how2

    if not careers_url:
        if how2 in ("site unreachable", "blocked (unsafe URL)"):
            return None, how2
        return None, "not found"

    # 3) Drill down to the actual job-listings page
    if time.time() < deadline:
        jobs_url, jobs_how = drill_to_jobs_page(
            careers_url, base_domain, timeout, session, drill_hops, deadline
        )
        if jobs_url and not is_external(jobs_url, base_domain):
            if jobs_url.rstrip("/").lower() != careers_url.rstrip("/").lower():
                return jobs_url, f"{how} -> {jobs_how}"
            return careers_url, how  # type: ignore[return-value]

    return careers_url, how  # type: ignore[return-value]


# --------------------------------------------------------------------------
# processor entry point
# --------------------------------------------------------------------------


def _clamp(v: Any, lo: float, hi: float, default: float) -> float:
    try:
        val = float(v)
    except (TypeError, ValueError):
        return default
    return max(lo, min(hi, val))


@register_processor("careers_page_finder")
def process_careers_page(row: dict[str, Any], config: dict[str, Any]) -> dict[str, Any]:
    """One record = one company domain. Returns the output row."""
    input_column = config.get("input_column", "web_domain")
    raw = row.get(input_column)
    # Fall back to the first column so plain-text input works too.
    if raw in (None, "") and row:
        raw = next(iter(row.values()))

    timeout = _clamp(config.get("timeout", 6.0), 2.0, 30.0, 6.0)
    max_secs = _clamp(config.get("max_secs", 40.0), 5.0, 120.0, 40.0)
    max_path_probes = int(_clamp(config.get("max_path_probes", 20), 1, 50, 20))
    drill_hops = int(_clamp(config.get("drill_hops", 2), 0, 4, 2))
    delay = _clamp(config.get("delay_ms", 500), 0.0, 5000.0, 500) / 1000.0

    out = dict(row)
    domain = normalize_domain(raw)
    if not domain:
        out.update(
            domain="", company_url="", careers_url="", status="INVALID DOMAIN"
        )
        _polite(delay)
        return out

    home = home_url(raw, domain)
    session = requests.Session()
    session.headers.update(HEADERS)
    try:
        careers_url, detail = check_company(
            domain, home, timeout, max_secs,
            max_path_probes, drill_hops, session,
        )
    except UnsafeURLError:
        out.update(
            domain=domain,
            company_url=home,
            careers_url="",
            status="BLOCKED (unsafe URL)",
        )
        _polite(delay)
        return out
    except Exception as exc:  # noqa: BLE001 - isolate one record
        out.update(
            domain=domain,
            company_url=home,
            careers_url="",
            status=f"ERROR: {type(exc).__name__}",
        )
        _polite(delay)
        return out
    finally:
        session.close()

    # Final safety: same-domain rule (mirrors the reference's last check)
    if careers_url and is_external(careers_url, domain):
        careers_url, detail = None, "external rejected"

    if careers_url and detail.startswith("blocked"):
        status = f"BLOCKED ({detail.partition('(')[2].rstrip(')')}) - best guess"
    elif careers_url:
        status = f"FOUND ({detail})"
    elif detail == "site unreachable":
        status = "UNREACHABLE"
    elif detail == "not found":
        status = "NOT FOUND"
    elif detail == "external rejected":
        status = "EXTERNAL REJECTED"
    else:
        status = detail.upper()

    out.update(
        domain=domain,
        company_url=home,
        careers_url=careers_url or "",
        status=status,
    )
    _polite(delay)
    return out


def _polite(delay: float) -> None:
    if delay > 0:
        time.sleep(random.uniform(delay * 0.6, delay * 1.4))
