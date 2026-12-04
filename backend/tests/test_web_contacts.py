"""Website Contact Finder: extraction units, SSRF guard, crawl + API E2E.

Reference: vinut007/Companies-email-phone-number-social-link-finder-based-on-web-url
(no-browser / plain-HTTP mode).
"""
from __future__ import annotations

import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

import pytest
from fastapi.testclient import TestClient

from app.core.config import settings
from app.core.net_safety import UnsafeURLError, assert_safe_url
from app.engine.processors import get_processor
from app.engine.processors.web_contacts import (
    clean_email,
    extract_contact_links,
    extract_emails,
    extract_phones,
    extract_socials,
    norm_site,
    process_web_contacts,
    scan_emails,
    _make_soup,
)

# --------------------------------------------------------------------------
# fixture pages
# --------------------------------------------------------------------------

INDEX_HTML = """<!doctype html>
<html><head><meta charset="utf-8"><title>Acme Industries</title></head><body>
<nav><a href="/about">About us</a> <a href="/contact">Contact Us</a></nav>
<h1>Acme Industries Pvt Ltd</h1>
<p>We have manufactured industrial pumps and valves since 1998-2001 and
ship to more than forty countries worldwide. Our quality management
system is certified to ISO 9001 and our support team answers within one
business day. Call our main line below or use the contact form.</p>
<p>Phone: +1 (415) 555-2671</p>
<a href="tel:+919876543210">Call sales desk</a>
<a href="https://www.facebook.com/acme-industries">Facebook</a>
<a href="https://www.linkedin.com/company/acme-industries">LinkedIn</a>
<a href="https://x.com/acmeindustries">X / Twitter</a>
<a href="https://www.youtube.com/@acmeindustries">YouTube</a>
<a href="https://www.instagram.com/acmeindustries/">Instagram</a>
<footer>Acme Industries, 42 Mission Street, San Francisco. Est. 1998.</footer>
</body></html>
"""

ABOUT_HTML = """<!doctype html>
<html><head><meta charset="utf-8"><title>About Acme</title></head><body>
<h1>About Acme Industries</h1>
<p>Founded in 1998, Acme Industries designs and builds industrial pumps
for the oil, gas and water sectors. Our engineering centre in San
Francisco employs more than two hundred people, and our products are
distributed through a network of certified partners across Asia, Europe
and North America. For press enquiries please write to our media desk.</p>
<p>Press office email: press@acme-industries.com</p>
<a href="/">Home</a> <a href="/contact">Contact page</a>
</body></html>
"""

CONTACT_HTML = """<!doctype html>
<html><head><meta charset="utf-8"><title>Contact Acme</title></head><body>
<h1>Contact Us</h1>
<p>Sales enquiries: sales@acme-industries.com</p>
<p>For support write to support [at] acme-industries [dot] com</p>
<a href="mailto:info@acme-industries.com">info@acme-industries.com</a>
<p>Head office: 42 Mission Street, San Francisco, CA 94105</p>
<p>Mobile: +1 415-555-9900</p>
<p>Chat with us on
<a href="https://www.facebook.com/acme-industries">Facebook</a> or
<a href="https://wa.me/14155559900">WhatsApp</a>.</p>
</body></html>
"""

PLAIN_HTML = """<!doctype html>
<html><head><meta charset="utf-8"><title>Quiet Site</title></head><body>
<h1>Quiet corporate site</h1>
<p>This page has no contact details at all. It exists only so the crawler
has something substantial to download before it starts guessing common
contact paths such as contact, contact-us and about/contact endpoints
on the same domain. The text below pads the document past the minimum
size threshold used by the fetcher so the page counts as real content.</p>
<p>Copyright Quiet Site. All rights reserved. Nothing to see here.</p>
</body></html>
"""

ROBOTS_TXT = "User-agent: *\nDisallow: /\n"


def _make_handler(pages: dict[str, str]):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802 - http.server API
            path = urlparse(self.path).path
            body = pages.get(path)
            if body is None:
                self.send_response(404)
                self.end_headers()
                return
            data = body.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *args):  # silence test output
            pass

    return Handler


@pytest.fixture()
def site():
    """Local fixture website: /, /about, /contact (+ robots variants)."""
    pages = {
        "/": INDEX_HTML,
        "/about": ABOUT_HTML,
        "/contact": CONTACT_HTML,
    }
    server = ThreadingHTTPServer(("127.0.0.1", 0), _make_handler(pages))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    yield base, pages
    server.shutdown()
    server.server_close()


# --------------------------------------------------------------------------
# extraction units (no network)
# --------------------------------------------------------------------------

def test_scan_and_clean_emails():
    html = "Reach us at sales@acme-industries.com or press@acme-industries.com."
    found = {clean_email(m) for m in scan_emails(html)}
    assert found == {"sales@acme-industries.com", "press@acme-industries.com"}
    # blocklist / junk domains are dropped
    assert clean_email("admin@gmail.com") is None
    assert clean_email("info@example.com") is None
    assert clean_email("noreply@acme-industries.com") is None
    assert clean_email("not-an-email") is None


def test_obfuscated_and_mailto_emails():
    soup = _make_soup(
        '<a href="mailto:info@acme-industries.com">mail us</a>'
        "<p>support [at] acme-industries [dot] com</p>"
    )
    html = str(soup)
    found = extract_emails(html, soup, "acme-industries.com")
    assert "info@acme-industries.com" in found
    assert "support@acme-industries.com" in found
    # site-domain addresses sort first
    assert found[0].endswith("@acme-industries.com")


def test_phone_extraction_confidence_levels():
    soup = _make_soup(
        '<a href="tel:+919876543210">call</a>'
        "<p>Phone: +1 (415) 555-2671</p>"
        "<p>1998-2001 2024-05-12 11008753-1</p>"
    )
    phones = extract_phones(str(soup), soup)
    assert "+919876543210" in phones          # tel: link (confidence 3)
    assert "+1 (415) 555-2671" in phones      # labelled (confidence 2)
    # years / dates / id-like blobs rejected
    assert not any("1998" in p and "2001" in p for p in phones)
    assert not any("2024" in p for p in phones)


def test_phone_rejects_unbalanced_paren_junk():
    # seen live on python.org: digit-span widgets produce junk like
    # "1000)011235813" / "(1000)011235813" — never valid phones.
    soup = _make_soup(
        "<p>1000)011235813</p><p>(1000)011235813</p>"
        "<p>Phone: (415) 555-2671</p>"
    )
    phones = extract_phones(str(soup), soup)
    assert not any("011235813" in p for p in phones)
    assert any("415" in p and "555" in p and "2671" in p for p in phones)


def test_social_extraction_dedupes_and_normalizes():
    soup = _make_soup(
        '<a href="https://www.facebook.com/acme">FB</a>'
        '<a href="https://www.facebook.com/acme/posts">FB posts</a>'
        '<a href="https://www.linkedin.com/company/acme">LI</a>'
        '<a href="/about">not social</a>'
    )
    socials = extract_socials(soup, "https://acme.example/")
    assert socials["Facebook"] == ["https://www.facebook.com/acme"]
    assert socials["LinkedIn"] == ["https://www.linkedin.com/company/acme"]
    assert len(socials) == 2


def test_contact_links_are_same_domain_and_contactish():
    soup = _make_soup(
        '<a href="/contact">Get in touch</a>'
        '<a href="https://acme.example/about">About us</a>'
        '<a href="https://other.example/contact">Elsewhere</a>'
        '<a href="mailto:x@y.example">mail</a>'
    )
    links = extract_contact_links(soup, "https://acme.example/")
    assert "https://acme.example/contact" in links
    assert "https://acme.example/about" in links
    assert all("other.example" not in l for l in links)


def test_norm_site_and_clean_url():
    assert norm_site("acme.example") == "https://acme.example"
    assert norm_site("  https://acme.example ") == "https://acme.example"
    assert norm_site("null") is None
    assert norm_site("") is None
    assert norm_site(None) is None


# --------------------------------------------------------------------------
# SSRF guard
# --------------------------------------------------------------------------

def test_ssrf_guard_blocks_private_and_bad_schemes():
    original = settings.ALLOW_PRIVATE_FETCH
    settings.ALLOW_PRIVATE_FETCH = False
    try:
        for bad in (
            "http://127.0.0.1/",
            "http://localhost:8000/",
            "http://169.254.169.254/latest/meta-data/",
            "http://10.0.0.5/internal",
            "http://192.168.1.1/",
            "file:///etc/passwd",
            "ftp://acme.example/",
            "gopher://acme.example/",
        ):
            with pytest.raises(UnsafeURLError):
                assert_safe_url(bad)
        # a normal public host is allowed (DNS permitting)
        assert_safe_url("https://example.com/")
    finally:
        settings.ALLOW_PRIVATE_FETCH = original


# --------------------------------------------------------------------------
# crawl (local fixture site, plain HTTP / no-browser)
# --------------------------------------------------------------------------

def test_crawl_finds_contacts_across_pages(site):
    base, _ = site
    cfg = {"max_pages": 3, "timeout": 5, "max_secs": 20, "guess": True}
    out = process_web_contacts({"website": base + "/"}, cfg)

    assert out["status"] == "OK", out
    emails = out["emails"].split(" | ")
    assert "sales@acme-industries.com" in emails
    assert "info@acme-industries.com" in emails
    assert "press@acme-industries.com" in emails        # found on /about
    assert "support@acme-industries.com" in emails      # obfuscated [at]/[dot]
    phones = out["phones"].split(" | ")
    assert "+919876543210" in phones
    assert "+1 (415) 555-2671" in phones
    assert "+1 415-555-9900" in phones
    socials = out["socials"]
    assert "Facebook:" in socials and "LinkedIn:" in socials
    assert "WhatsApp:" in socials
    assert base + "/contact" in out["pages_scraped"]
    # original input column is preserved
    assert out["website"] == base + "/"


def test_crawl_guesses_contact_path_when_nothing_found(site):
    base, pages = site
    # A site with no contact links anywhere: the guess probe must find
    # /contact by itself.
    pages["/"] = PLAIN_HTML
    pages.pop("/about", None)
    cfg = {"max_pages": 3, "timeout": 5, "max_secs": 20, "guess": True}
    out = process_web_contacts({"website": base + "/"}, cfg)
    assert out["status"] == "OK", out
    assert "sales@acme-industries.com" in out["emails"]


def test_crawl_respects_robots_txt(site):
    base, pages = site
    pages["/robots.txt"] = ROBOTS_TXT
    cfg = {"max_pages": 3, "timeout": 5, "max_secs": 20, "respect_robots": True}
    out = process_web_contacts({"website": base + "/"}, cfg)
    assert out["status"] == "BLOCKED (robots.txt)"
    assert out["emails"] == "" and out["phones"] == ""


def test_crawl_no_website_and_unreachable():
    out = process_web_contacts({"website": "null"}, {})
    assert out["status"] == "NO WEBSITE"

    # grab a port with nothing listening
    probe = ThreadingHTTPServer(("127.0.0.1", 0), _make_handler({}))
    dead_port = probe.server_address[1]
    probe.server_close()
    out = process_web_contacts(
        {"website": f"http://127.0.0.1:{dead_port}/"},
        {"timeout": 2, "max_secs": 5},
    )
    assert out["status"] == "UNREACHABLE"


def test_split_social_columns(site):
    base, _ = site
    cfg = {"max_pages": 1, "timeout": 5, "max_secs": 15, "split_social_columns": True}
    out = process_web_contacts({"website": base + "/"}, cfg)
    assert out["status"] == "OK"
    assert out["Facebook"] == "https://www.facebook.com/acme-industries"
    assert out["Twitter/X"] == "https://x.com/acmeindustries"
    assert "socials" not in out  # split mode replaces the combined column


# --------------------------------------------------------------------------
# API end-to-end
# --------------------------------------------------------------------------

def test_website_contacts_tool_e2e(auth_client: TestClient, site):
    base, _ = site
    modules = auth_client.get("/api/v1/modules").json()
    bi = next(m for m in modules if m["id"] == "business-intelligence")
    assert bi["available_tool_count"] == 3
    assert any(t["id"] == "website-contacts" and t["available"] for t in bi["tools"])

    res = auth_client.post(
        "/api/v1/tools/website-contacts/run",
        data={"input_text": base + "/", "config": '{"max_pages": 3, "timeout": 5}'},
    )
    assert res.status_code == 202, res.text
    job = res.json()["job"]
    assert job["total_records"] == 1

    detail = job
    for _ in range(60):
        detail = auth_client.get(f"/api/v1/jobs/{job['id']}").json()
        if detail["status"] in ("completed", "failed", "canceled"):
            break
        time.sleep(0.2)
    assert detail["status"] == "completed", detail.get("error")
    assert detail["processed_records"] == 1

    results = auth_client.get(f"/api/v1/jobs/{job['id']}/results").json()
    assert results["total"] == 1
    row = results["items"][0]
    for col in ("emails", "phones", "socials", "pages_scraped", "status"):
        assert col in results["columns"]
    assert row["status"] == "OK"
    assert "sales@acme-industries.com" in row["emails"]
    assert "+919876543210" in row["phones"]

    csv_res = auth_client.get(f"/api/v1/jobs/{job['id']}/download?format=csv")
    assert csv_res.status_code == 200
    body = csv_res.content.decode("utf-8-sig")
    assert "sales@acme-industries.com" in body
    assert "emails" in body.splitlines()[0]

    # credits + dashboard reflect the run
    usage = auth_client.get("/api/v1/billing/usage").json()
    assert usage["consumed"] >= 1
    summary = auth_client.get("/api/v1/dashboard/summary").json()
    assert any(h["tool"] == "website-contacts" for h in summary["processing_history"])


def test_website_contacts_rejects_empty_input(auth_client: TestClient):
    res = auth_client.post(
        "/api/v1/tools/website-contacts/run", data={"input_text": "  \n "}
    )
    assert res.status_code == 400


def test_processor_is_registered():
    assert get_processor("web_contacts") is process_web_contacts


def test_batch_scrapes_concurrently_and_keeps_order(monkeypatch):
    """A 10-URL batch must overlap its network waits, not run one by one.

    Every scrape blocks on a barrier sized to the worker pool, so this can
    only pass if the whole batch is genuinely in flight at the same time.
    """
    from app.engine.processors import web_contacts as wc

    n = wc.WEB_BATCH_WORKERS
    barrier = threading.Barrier(n, timeout=5)
    seen: list[str] = []
    lock = threading.Lock()

    def fake_scrape(url, cfg, session):
        with lock:
            seen.append(url)
        barrier.wait()
        return {
            "emails": [f"info@{urlparse(url).netloc}"],
            "phones": [],
            "socials": {},
            "pages": [url],
            "status": "OK",
        }

    monkeypatch.setattr(wc, "scrape_url", fake_scrape)

    rows = [{"website": f"https://site{i}.example"} for i in range(n)]
    t0 = time.perf_counter()
    out = wc.process_batch(rows, {"max_pages": 1})
    elapsed = time.perf_counter() - t0

    assert sorted(seen) == sorted(r["website"] for r in rows)
    assert [r["website"] for r in out] == [r["website"] for r in rows]
    assert all(r["status"] == "OK" for r in out)
    assert elapsed < 3
    # The engine discovers the batch hook through this attribute.
    assert callable(get_processor("web_contacts").process_batch)

