"""Website Contact Finder processor (Phase 2 · Business Intelligence).

Port of the reference implementation
`vinut007/Companies-email-phone-number-social-link-finder-based-on-web-url`
(`scrape_contacts.py`), adapted for FIDLEADS:

* **No browser by default** — plain HTTP requests only (the reference's
  `--no-js` / no-browser mode). An optional headless-browser
  fallback exists behind `browser_fallback: true` and only activates
  when Playwright is installed; otherwise it degrades to plain HTTP.
* Every fetch passes the SSRF guard (`app.core.net_safety`), including
  each redirect hop.
* One record = one website URL → one output row with emails, phones,
  social links, pages scraped and a status — processed through the
  shared job engine (batching, retries, credits, history).
"""
from __future__ import annotations

import atexit
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any
from urllib.parse import parse_qsl, urlencode, urljoin, urlparse, urlunparse

import requests
from bs4 import BeautifulSoup

from app.core.net_safety import UnsafeURLError, assert_safe_url
from app.engine.processors import register_processor

# --------------------------------------------------------------------------
# patterns (ported from scrape_contacts.py)
# --------------------------------------------------------------------------

EMAIL_RE = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,24}", re.I)

_LOCAL_CH = set("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789._%+-")
_DOMAIN_CH = set("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789.-")


def scan_emails(s: str) -> list[str]:
    """Linear-time email finder: anchor on '@', expand outward.

    (A naive [\\w.+-]+@[\\w.-]+ regex is O(n^2) on long JS/base64 blobs.)
    """
    out: list[str] = []
    if not s:
        return out
    for m in re.finditer(r"@", s):
        at = m.start()
        i = at - 1
        while i >= 0 and s[i] in _LOCAL_CH and (at - i) <= 65:
            i -= 1
        local = s[i + 1 : at]
        if not local or local[0] in ".-+%" or ".." in local:
            continue
        j = at + 1
        while j < len(s) and s[j] in _DOMAIN_CH and (j - at) <= 70:
            j += 1
        dom = s[at + 1 : j].rstrip(".-")
        if "." not in dom:
            continue
        tld = dom.rsplit(".", 1)[1]
        if 2 <= len(tld) <= 24 and tld.isalpha():
            out.append(local + "@" + dom)
    return out


def deobfuscated_copy(s: str) -> str:
    # Swallow surrounding whitespace too, so "info [at] acme [dot] com"
    # becomes "info@acme.com" (the reference only handled tight brackets).
    s = re.sub(r"\s*[\(\[]\s*at\s*[\)\]]\s*", "@", s, flags=re.I)
    return re.sub(r"\s*[\(\[]\s*dot\s*[\)\]]\s*", ".", s, flags=re.I)


PHONE_CAND_RE = re.compile(
    r"(?:\(\s*)?(?:\+?\d{1,3}[\s\-\(\)]?)?(?:\d[\d\s\-\(\)]{6,18}\d)"
)

PHONE_LABELED_RE = re.compile(
    r"(?:tel(?:ephone)?|phone|mobile|fax|hotline|whatsapp|call\s*us|whatsapp|"
    r"电话|電話|热线|熱線|傳真|传真|联系电话|全国免费|全国服务热线)\s*[:：]?\s*"
    r"((?:\+?\d[\d\s\-\(\)]{5,20}\d))",
    re.I,
)

TEL_HREF_RE = re.compile(r"""tel:([+0-9][\d\s\-().]{4,25}\d)""", re.I)
WA_ME_RE = re.compile(r"""wa\.me/(\+?\d{7,15})""", re.I)

IMAGE_EXT = re.compile(
    r"\.(png|jpe?g|gif|svg|webp|ico|bmp|css|js|woff2?|ttf|eot|mp4|mp3|"
    r"pdf|zip|gz|xml|json)$",
    re.I,
)

DATEISH_RE = re.compile(
    r"^\d{4}[-/.]\d{1,2}[-/.]\d{1,2}$|^\d{1,2}[-/.]\d{1,2}[-/.]\d{4}$"
)

EMAIL_BLOCK = {
    "example.com", "example.org", "example.net", "domain.com", "email.com",
    "yourdomain.com", "company.com", "sentry.io", "wixpress.com",
    "sendgrid.net", "mailchimp.com", "googleusercontent.com", "schema.org",
    "w3.org", "jquery.com", "cloudflare.com", "github.io", "wordpress.com",
    "gmail.com", "yahoo.com", "hotmail.com", "outlook.com", "qq.com",
    "163.com", "126.com", "sina.com", "test.com", "test.local",
    "email-protect.com", "emailprotect.com", "antispam.de", "blockly.de",
}

SOCIAL_PATTERNS = [
    ("Twitter/X", ["twitter.com", "x.com"]),
    ("Facebook", ["facebook.com", "fb.com", "fb.me"]),
    ("YouTube", ["youtube.com", "youtu.be"]),
    ("LinkedIn", ["linkedin.com", "lnkd.in"]),
    ("Instagram", ["instagram.com", "instagr.am"]),
    ("TikTok", ["tiktok.com"]),
    ("Weibo", ["weibo.com", "weibo.cn"]),
    ("WeChat", ["wechat.com", "weixin.qq.com"]),
    ("Douyin", ["douyin.com"]),
    ("Kuaishou", ["kuaishou.com", "ksurl.cn"]),
    ("Xiaohongshu", ["xiaohongshu.com", "xhslink.com"]),
    ("Zhihu", ["zhihu.com"]),
    ("Bilibili", ["bilibili.com", "b23.tv"]),
    ("Pinterest", ["pinterest.com", "pin.it"]),
    ("Reddit", ["reddit.com", "redd.it"]),
    ("Telegram", ["t.me", "telegram.me", "telegram.org"]),
    ("WhatsApp", ["wa.me", "whatsapp.com"]),
    ("Discord", ["discord.com", "discord.gg", "discordapp.com"]),
    ("VK", ["vk.com", "vk.ru"]),
    ("Tumblr", ["tumblr.com"]),
    ("Flickr", ["flickr.com"]),
    ("Spotify", ["spotify.com"]),
    ("Snapchat", ["snapchat.com"]),
    ("Threads", ["threads.net"]),
    ("Quora", ["quora.com"]),
    ("Medium", ["medium.com"]),
    ("GitHub", ["github.com"]),
    ("Vimeo", ["vimeo.com"]),
    ("Twitch", ["twitch.tv"]),
    ("Douban", ["douban.com"]),
]

SOCIAL_COLUMNS = [
    "Twitter/X", "Facebook", "YouTube", "LinkedIn", "Instagram",
    "TikTok", "Weibo", "WeChat", "Douyin", "Xiaohongshu",
    "Telegram", "WhatsApp", "Pinterest", "Reddit", "Others",
]

CONTACT_WORDS = re.compile(
    r"contact|about|investor|\bir\b|impressum|imprint|support|enquiry|"
    r"inquiry|feedback|reach|connect|media|press|address|location|office|"
    r"branch|customer[- ]?service|call[- ]?us|getting[- ]?here|"
    r"联系|聯絡|关于|關於|投资者|投資者|服务|服務|地址|客服",
    re.I,
)

SKIP_EXT = re.compile(
    r"\.(pdf|zip|rar|7z|docx?|xlsx?|pptx?|jpg|jpeg|png|gif|svg|mp4|avi|"
    r"mov|mp3|wav|exe|dmg|apk|css|js)$",
    re.I,
)

GUESS_PATHS = [
    "/contact", "/contact-us", "/contactus", "/about/contact",
    "/en/contact", "/en/contact-us", "/connect",
]

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
)

HEADERS = {
    "User-Agent": UA,
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9,zh-CN;q=0.8,zh;q=0.7",
    "Connection": "keep-alive",
    "Upgrade-Insecure-Requests": "1",
}


# --------------------------------------------------------------------------
# url / text helpers
# --------------------------------------------------------------------------

def norm_site(raw: Any) -> str | None:
    raw = str(raw or "").strip()
    if not raw or raw.lower() in {"none", "nan", "null"}:
        return None
    if not re.match(r"^https?://", raw, re.I):
        raw = "https://" + raw
    return raw


def same_domain(a: str, b: str) -> bool:
    def core(h: str) -> str:
        h = (h or "").lower()
        return h[4:] if h.startswith("www.") else h

    return core(urlparse(a).netloc) == core(urlparse(b).netloc)


def clean_url(u: str | None, base: str | None = None) -> str | None:
    if not u:
        return None
    u = u.strip()
    if u.startswith("//"):
        u = "https:" + u
    if base:
        u = urljoin(base, u)
    if not re.match(r"^https?://", u, re.I):
        return None
    p = urlparse(u)
    if SKIP_EXT.search(p.path):
        return None
    keep = [
        (k, v)
        for k, v in parse_qsl(p.query)
        if not re.match(r"^(utm_|fbclid|gclid|ref|source|spm|from|lang)", k, re.I)
    ]
    q = urlencode(keep)
    path = p.path.rstrip("/") or "/"
    return urlunparse((p.scheme, p.netloc.lower(), path, "", q, ""))


def fix_encoding(resp: requests.Response) -> str:
    if resp.encoding in (None, "ISO-8859-1") and resp.content:
        m = re.search(rb"charset=[\"']?([\w\-]+)", resp.content[:4000], re.I)
        if m:
            resp.encoding = m.group(1).decode("ascii", "ignore")
        else:
            resp.encoding = resp.apparent_encoding or "utf-8"
    return resp.text


def strip_tags_text(soup: BeautifulSoup) -> str:
    for t in soup(["script", "style", "noscript", "template"]):
        t.decompose()
    return soup.get_text(" ", strip=True)


def _make_soup(html: str) -> BeautifulSoup:
    try:
        return BeautifulSoup(html, "lxml")
    except Exception:  # noqa: BLE001 - lxml optional at runtime
        return BeautifulSoup(html, "html.parser")


# --------------------------------------------------------------------------
# extraction
# --------------------------------------------------------------------------

def clean_email(e: str | None) -> str | None:
    if not e:
        return None
    e = e.strip().strip(".,;:<>[]()\"'{}`")
    e = e.replace("mailto:", "")
    if "?" in e:
        e = e.split("?")[0]
    if not EMAIL_RE.fullmatch(e):
        return None
    local, _, domain = e.rpartition("@")
    domain = domain.lower().rstrip(".")
    if domain in EMAIL_BLOCK:
        return None
    if IMAGE_EXT.search(domain):
        return None
    if len(local) < 1 or len(local) > 64:
        return None
    if local.lower() in {
        "test", "null", "none", "nobody", "noreply",
        "no-reply", "donotreply", "postmaster", "abuse",
    }:
        return None
    if len(domain.split(".")) < 2 or len(domain.split(".")[-1]) < 2:
        return None
    return f"{local}@{domain}"


def extract_emails(html: str, soup: BeautifulSoup, site_host: str) -> list[str]:
    found: set[str] = set()

    for m in scan_emails(html or ""):
        e = clean_email(m)
        if e:
            found.add(e)

    text = strip_tags_text(soup)
    for m in scan_emails(text):
        e = clean_email(m)
        if e:
            found.add(e)

    # obfuscated: info [at] company [dot] com
    for m in scan_emails(deobfuscated_copy(text)):
        e = clean_email(m)
        if e:
            found.add(e)

    for a in soup.find_all("a", href=True):
        if a["href"].lower().startswith("mailto:"):
            e = clean_email(a["href"][7:])
            if e:
                found.add(e)

    core = site_host.lower().removeprefix("www.")

    def score(e: str) -> int:
        d = e.rpartition("@")[2]
        return 0 if (d == core or d.endswith("." + core)) else 1

    return sorted(found, key=lambda e: (score(e), e))


def _phone_ok(raw: str | None, confidence: int) -> str | None:
    """confidence: 3 = tel:/wa.me link, 2 = labelled, 1 = bare text"""
    raw = (raw or "").strip()
    if not raw:
        return None
    raw = re.sub(r"(?i)\s*(?:ext\.?|extension|x|转|分机)\s*\d+\s*$", "", raw)
    if re.search(r"[A-Za-z!=<>{}\[\]@#$%&*\"'^~]", raw):
        return None
    raw = raw.strip(" .,:;#/|")
    raw = re.sub(r"\s+", " ", raw)
    if not raw or DATEISH_RE.match(raw):
        return None
    # unbalanced parentheses ("1000)011235813") are almost always junk
    if raw.count("(") != raw.count(")"):
        return None

    digits = re.sub(r"\D", "", raw)
    if not (7 <= len(digits) <= 15):
        return None
    if len(set(digits)) == 1:
        return None

    plus = raw.startswith("+")
    paren_groups = re.findall(r"\(([^)]*)\)", raw)
    if any(not (2 <= len(re.sub(r"\D", "", g)) <= 4) for g in paren_groups):
        return None
    has_paren = bool(paren_groups)
    groups = [g for g in re.split(r"[\s\-().]+", raw) if g]

    # A year glued on by text flattening ("… 555-2671 1998") — drop it
    # when what remains still looks like a phone number.
    if len(groups) >= 2 and re.fullmatch(r"(19|20)\d{2}", groups[-1]):
        trimmed = raw.rsplit(groups[-1], 1)[0].strip(" .,:;#/|-")
        if len(re.sub(r"\D", "", trimmed)) >= 7:
            raw = trimmed
            groups = [g for g in re.split(r"[\s\-().]+", raw) if g]
            digits = re.sub(r"\D", "", raw)

    # ID-like: long digit blob without a country code. 13+ digits without a
    # leading '+' is never a normal phone (seen live: "(1000)011235813"
    # from a digit-span widget on python.org).
    if not plus and len(digits) >= 13:
        return None
    # year / year-range (1998-2001, 2019 2020, 2019/2020)
    if len(groups) >= 2 and all(re.fullmatch(r"(19|20)\d{2}", g) for g in groups):
        return None
    # leading year (2025-1208, 2019(002950)
    if not plus and groups and re.fullmatch(r"(19|20)\d{2}", groups[0]) and len(digits) <= 12:
        return None
    # single separator with a tiny tail group (11008753-1)
    if not plus and len(groups) == 2 and min(len(g) for g in groups) <= 2:
        return None

    if confidence == 1:
        if len(digits) < 8:
            return None
        shaped = bool(re.search(r"[\s\-]", raw)) or has_paren
        if not plus and not shaped:
            # unformatted blob: only accept a CN mobile (11 digits, starts with 1)
            if not (len(digits) == 11 and raw.startswith("1")):
                return None

    out = raw
    if not plus and re.fullmatch(r"[\d\s\-()]+", out):
        out = out.replace(" ", "")
    return out


def extract_phones(html: str, soup: BeautifulSoup) -> list[str]:
    loose: list[str] = []
    labelled: list[str] = []
    tight: list[str] = []

    for a in soup.find_all("a", href=True):
        h = a["href"]
        if h.lower().startswith("tel:"):
            p = _phone_ok(h[4:], 3)
            if p:
                tight.append(p)

    for m in TEL_HREF_RE.findall(html or ""):
        p = _phone_ok(m, 3)
        if p:
            tight.append(p)

    for m in WA_ME_RE.findall(html or ""):
        p = _phone_ok(m, 3)
        if p:
            tight.append(p)

    text = strip_tags_text(soup)
    for m in PHONE_LABELED_RE.findall(text):
        p = _phone_ok(m, 2)
        if p:
            labelled.append(p)
    for m in PHONE_CAND_RE.findall(text):
        p = _phone_ok(m, 1)
        if p:
            loose.append(p)

    out: list[str] = []
    for p in tight + labelled + loose:
        if p not in out:
            out.append(p)
    return out


def extract_socials(soup: BeautifulSoup, base_url: str) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    seen: set[tuple[str, str]] = set()
    for a in soup.find_all("a", href=True):
        u = clean_url(a["href"], base_url)
        if not u:
            continue
        try:
            host = urlparse(u).netloc.lower()
        except Exception:  # noqa: BLE001
            continue
        label = None
        for lab, hosts in SOCIAL_PATTERNS:
            for h in hosts:
                if host == h or host.endswith("." + h):
                    label = lab
                    break
            if label:
                break
        if not label:
            continue
        p = urlparse(u)
        path = p.path.rstrip("/")
        for junk in ("/admin", "/edit", "/posts", "/share"):
            if path.endswith(junk):
                path = path[: -len(junk)]
        url = urlunparse(("https", p.netloc, path, "", "", ""))
        key = (label, p.netloc.lower() + path)
        if key in seen:
            continue
        seen.add(key)
        out.setdefault(label, []).append(url)
    return out


def extract_contact_links(soup: BeautifulSoup, base_url: str) -> list[str]:
    links: list[str] = []
    seen: set[str] = set()
    for a in soup.find_all("a", href=True):
        href = a["href"]
        if href.startswith(("mailto:", "tel:", "javascript:", "#")):
            continue
        u = clean_url(href, base_url)
        if not u or not same_domain(u, base_url):
            continue
        hay = (a.get_text(" ", strip=True) or "") + " " + href
        if CONTACT_WORDS.search(hay) and u not in seen:
            seen.add(u)
            links.append(u)
    return links


# --------------------------------------------------------------------------
# fetch: plain HTTP with SSRF-safe redirects (no browser by default)
# --------------------------------------------------------------------------

_MAX_REDIRECTS = 5


def grab_page(url: str, timeout: float, session: requests.Session) -> requests.Response | None:
    """GET with per-hop SSRF validation and a manual redirect loop."""
    tmo = (min(4.0, timeout), timeout)
    current = url
    for _ in range(_MAX_REDIRECTS + 1):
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
        if r.status_code >= 400:
            return None
        ctype = r.headers.get("Content-Type", "")
        if ctype and not any(k in ctype for k in ("html", "xml", "text", "octet")):
            return None
        return r
    return None


def robots_allowed(url: str, timeout: float, session: requests.Session) -> bool:
    """Best-effort robots.txt check (fails open, as is conventional)."""
    p = urlparse(url)
    robots_url = urlunparse((p.scheme, p.netloc, "/robots.txt", "", "", ""))
    try:
        assert_safe_url(robots_url)
        r = session.get(
            robots_url, headers=HEADERS,
            timeout=(min(3.0, timeout), timeout), allow_redirects=False,
        )
    except Exception:  # noqa: BLE001 - network/guard failure => allow
        return True
    if r.status_code >= 400:
        return True
    try:
        from urllib.robotparser import RobotFileParser

        rp = RobotFileParser()
        rp.parse(r.text.splitlines())
        return rp.can_fetch(UA, url)
    except Exception:  # noqa: BLE001
        return True


# --- optional headless-browser fallback (OFF by default = --no-browser) ---
_browser_lock = threading.Lock()
_browser: dict[str, Any] = {"ctx": None, "pw": None, "failed": False}


def _browser_render(url: str, timeout: float) -> tuple[str, str] | None:
    """Render via Playwright if installed; returns (html, final_url)."""
    if _browser["failed"]:
        return None
    with _browser_lock:
        try:
            if _browser["ctx"] is None:
                from playwright.sync_api import sync_playwright  # optional dep

                _browser["pw"] = sync_playwright().start()
                br = _browser["pw"].chromium.launch(headless=True)
                _browser["ctx"] = br.new_context(
                    user_agent=UA, ignore_https_errors=True, locale="en-US",
                    viewport={"width": 1400, "height": 1000},
                )
        except Exception:  # noqa: BLE001 - playwright not installed
            _browser["failed"] = True
            return None
        page = _browser["ctx"].new_page()
        try:
            assert_safe_url(url)
            page.goto(url, timeout=int(timeout * 1000), wait_until="domcontentloaded")
            page.wait_for_timeout(800)
            return page.content(), page.url
        except Exception:  # noqa: BLE001
            return None
        finally:
            page.close()


def _close_browser() -> None:
    with _browser_lock:
        try:
            if _browser["pw"] is not None:
                _browser["pw"].stop()
        except Exception:  # noqa: BLE001
            pass
        _browser["pw"] = None
        _browser["ctx"] = None


atexit.register(_close_browser)


def _fetch_page(
    url: str, timeout: float, session: requests.Session, budget: dict[str, Any]
) -> tuple[str, str] | None:
    """Plain HTTP first; optional browser fallback when enabled."""
    force = budget.get("force_url") == url
    r = None

    if not force:
        r = grab_page(url, timeout, session)
        if r is not None:
            html = fix_encoding(r)
            if len(html.strip()) >= 300:
                return html, r.url

    if budget.get("browser") and budget["js"] > 0:
        budget["js"] -= 1
        out = _browser_render(url, min(12.0, timeout))
        if out and len(out[0].strip()) >= 300:
            return out

    if force and r is None:
        r = grab_page(url, timeout, session)
        if r is not None:
            html = fix_encoding(r)
            if len(html.strip()) >= 300:
                return html, r.url
    return None


# --------------------------------------------------------------------------
# per-URL worker
# --------------------------------------------------------------------------

def scrape_url(url: str, cfg: dict[str, Any], session: requests.Session) -> dict[str, Any]:
    """Crawl one website (homepage + contact pages) and collect contacts."""
    out: dict[str, Any] = {
        "emails": [], "phones": [], "socials": {}, "pages": [], "status": "",
    }
    max_pages = int(cfg.get("max_pages", 3))
    timeout = float(cfg.get("timeout", 8.0))
    max_secs = float(cfg.get("max_secs", 40.0))
    guess = bool(cfg.get("guess", True))
    respect_robots = bool(cfg.get("respect_robots", False))
    browser = bool(cfg.get("browser_fallback", False))
    deadline = time.time() + max_secs
    budget: dict[str, Any] = {"js": 3, "browser": browser}

    store = {"emails": [], "phones": [], "socials": {}}
    visited: set[str] = set()
    queue_: list[str] = [url]
    # (html, final_url, soup) — the soup is reused by collect() so each
    # page is parsed once; BeautifulSoup on a 0.1-CPU instance is the
    # second-largest cost after the network wait.
    html_pages: list[tuple[str, str, BeautifulSoup]] = []

    def collect(
        html: str, page_url: str, soup: BeautifulSoup | None = None
    ) -> None:
        if soup is None:
            soup = _make_soup(html)
        host = urlparse(page_url).netloc
        for e in extract_emails(html, soup, host):
            if e not in store["emails"]:
                store["emails"].append(e)
        for p in extract_phones(html, soup):
            if p not in store["phones"]:
                store["phones"].append(p)
        for label, urls in extract_socials(soup, page_url).items():
            bucket = store["socials"].setdefault(label, [])
            for u in urls:
                if u not in bucket:
                    bucket.append(u)

    try:
        while queue_ and len(visited) < max_pages:
            if time.time() > deadline:
                break
            target = queue_.pop(0)
            if target in visited:
                continue
            visited.add(target)
            if respect_robots and not robots_allowed(target, timeout, session):
                out["status"] = "BLOCKED (robots.txt)"
                continue

            fetched = _fetch_page(target, timeout, session, budget)
            if not fetched:
                continue
            html, final = fetched
            out["pages"].append(final)

            soup = _make_soup(html)
            for link in extract_contact_links(soup, final):
                if link not in visited and len(queue_) + len(visited) < max_pages:
                    queue_.append(link)
            html_pages.append((html, final, soup))

        for html, page_url, soup in html_pages:
            collect(html, page_url, soup)

        # nothing found -> probe a few standard contact URLs
        if guess and not store["emails"] and not store["phones"] and html_pages:
            base = url.rstrip("/")
            for path in GUESS_PATHS[:3]:
                if time.time() > deadline:
                    break
                if any(path in p for p in out["pages"]):
                    continue
                fetched = _fetch_page(base + path, timeout, session, budget)
                if not fetched:
                    continue
                html, final = fetched
                out["pages"].append(final)
                collect(html, final)
                if store["emails"] or store["phones"]:
                    break
    except UnsafeURLError:
        out["status"] = "BLOCKED (unsafe URL)"
        return out
    except Exception as exc:  # noqa: BLE001 - isolate one record
        out["status"] = f"ERROR: {type(exc).__name__}"
        return out

    if not out["pages"]:
        if not out["status"].startswith("BLOCKED"):
            out["status"] = "UNREACHABLE"
        return out

    out["emails"] = store["emails"]
    out["phones"] = store["phones"]
    out["socials"] = store["socials"]
    out["status"] = "OK" if (store["emails"] or store["phones"] or store["socials"]) else "NO DATA"
    return out


# --------------------------------------------------------------------------
# processor entry point
# --------------------------------------------------------------------------

def _clamp(v: Any, lo: float, hi: float, default: float) -> float:
    try:
        val = float(v)
    except (TypeError, ValueError):
        return default
    return max(lo, min(hi, val))


@register_processor("web_contacts")
def process_web_contacts(row: dict[str, Any], config: dict[str, Any]) -> dict[str, Any]:
    """One record = one website URL. Returns the output row."""
    input_column = config.get("input_column", "website")
    url = norm_site(row.get(input_column))

    cfg = {
        "max_pages": int(_clamp(config.get("max_pages", 3), 1, 10, 3)),
        "timeout": _clamp(config.get("timeout", 8.0), 3.0, 30.0, 8.0),
        "max_secs": _clamp(config.get("max_secs", 40.0), 5.0, 120.0, 40.0),
        "guess": bool(config.get("guess", True)),
        "respect_robots": bool(config.get("respect_robots", False)),
        "browser_fallback": bool(config.get("browser_fallback", False)),
    }

    result_row = dict(row)
    if not url:
        result_row.update(_format_output({"status": "NO WEBSITE"}, config))
        return result_row

    session = requests.Session()
    session.headers.update(HEADERS)
    try:
        scraped = scrape_url(url, cfg, session)
    finally:
        session.close()

    result_row.update(_format_output(scraped, config))
    return result_row


def _format_output(scraped: dict[str, Any], config: dict[str, Any]) -> dict[str, Any]:
    """Turn the scrape result into flat, export-friendly columns."""
    sep = " | "
    emails = scraped.get("emails", [])
    phones = scraped.get("phones", [])
    socials: dict[str, list[str]] = scraped.get("socials", {})
    pages = scraped.get("pages", [])
    status = scraped.get("status", "")

    out: dict[str, Any] = {
        "emails": sep.join(emails),
        "phones": sep.join(phones),
        "pages_scraped": sep.join(pages),
        "status": status,
    }

    if config.get("split_social_columns"):
        known = set(SOCIAL_COLUMNS)
        others: list[str] = []
        cells: dict[str, str] = {}
        for label, urls in socials.items():
            if label in known:
                cells[label] = sep.join(urls)
            else:
                others.extend(urls)
        for col in SOCIAL_COLUMNS:
            if col == "Others":
                cells[col] = sep.join(others)
            else:
                cells.setdefault(col, "")
        out.update(cells)
    else:
        out["socials"] = sep.join(f"{label}: {u}" for label, urls in socials.items() for u in urls)

    return out


# --------------------------------------------------------------------------
# batch entry point: overlap the network waits
# --------------------------------------------------------------------------

# Each site is an independent HTTP conversation that spends almost all of
# its time waiting (DNS, connect, TLS, response). Six in flight keeps the
# 0.1-CPU / 512 MB free instance inside its budget while cutting a
# 10-URL batch from minutes to tens of seconds. Sessions are per row, so
# there is no shared mutable state between workers.
WEB_BATCH_WORKERS = 6


def process_batch(
    rows: list[dict[str, Any]], config: dict[str, Any]
) -> list[dict[str, Any]]:
    """Scrape a whole batch concurrently (see WEB_BATCH_WORKERS)."""
    if len(rows) <= 1:
        return [process_web_contacts(row, config) for row in rows]

    def scrape(row: dict[str, Any]) -> dict[str, Any]:
        try:
            return process_web_contacts(row, config)
        except Exception:  # noqa: BLE001 - isolate one record
            fallback = dict(row)
            fallback.update(_format_output({"status": "ERROR"}, config))
            return fallback

    workers = min(WEB_BATCH_WORKERS, len(rows))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        return list(pool.map(scrape, rows))


# The engine looks for this attribute to batch a whole task payload.
process_web_contacts.process_batch = process_batch  # type: ignore[attr-defined]
