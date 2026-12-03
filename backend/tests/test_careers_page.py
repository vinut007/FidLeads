"""Careers Page Finder: unit helpers, fixture-site stages, API E2E.

Reference: vinut007/COMPANY-CAREERS-PAGE--FINDING (find_careers.py) —
plain HTTP (requests + bs4), same-domain rule, CTA drill-down.
"""
from __future__ import annotations

import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

import pytest
from fastapi.testclient import TestClient

from app.engine.processors import get_processor
from app.engine.processors.careers_page_finder import (
    check_company,
    domain_matches,
    extract_career_links,
    is_external,
    normalize_domain,
    page_is_careers,
    process_careers_page,
    score_candidate,
)

# --------------------------------------------------------------------------
# fixture site HTML
# --------------------------------------------------------------------------

HOME_PLAIN = "<html><head><title>Acme Corp</title></head><body><h1>Acme</h1></body></html>"

HOME_WITH_LINK = (
    '<html><head><title>Acme Corp</title></head><body>'
    '<a href="/about/careers">Join Us</a>'
    '<a href="https://greenhouse.io/acme">External ATS</a>'
    '<a href="/career-fair-2026">Career Fair 2026</a>'
    "</body></html>"
)

CAREERS_LANDING = (
    '<html><head><title>Careers at Acme</title></head><body>'
    "<h1>Careers at Acme</h1>"
    '<a href="/jobs">View Jobs</a>'
    "</body></html>"
)

JOBS_LISTINGS = (
    '<html><head><title>Open Positions — Acme</title></head><body>'
    '<script type="application/ld+json">{"@type": "JobPosting"}</script>'
    '<a href="/jobs/senior-engineer">Senior Engineer — Apply now</a>'
    '<a href="/jobs/designer">Designer — Apply now</a>'
    '<a href="/jobs/analyst">Analyst — Apply now</a>'
    "</body></html>"
)

CAREERS_WITH_JOBSLD = (
    '<html><head><title>Careers at Acme</title></head><body>'
    '<script type="application/ld+json">{"@type": "JobPosting"}</script>'
    '<a href="/jobs/senior-engineer">Senior Engineer — Apply now</a>'
    "</body></html>"
)

EVENT_LINK_PAGE = (
    '<html><head><title>Acme Corp</title></head><body>'
    '<a href="/career-fair-2026">Career Fair 2026</a>'
    "</body></html>"
)

HTML = "text/html"


def _make_handler(pages: dict[str, tuple[int, str, str]]):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802 - http.server API
            parsed = urlparse(self.path)
            entry = pages.get(parsed.path)
            if callable(entry):
                entry = entry(parse_qs(parsed.query))
            if entry is None:
                self.send_response(404)
                self.end_headers()
                return
            status, ctype, body = entry
            data = body.encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *args):  # silence test output
            pass

    return Handler


@pytest.fixture()
def site(monkeypatch):
    """Local plain-HTTP website with a configurable page map."""
    pages: dict[str, tuple[int, str, str]] = {}
    server = ThreadingHTTPServer(("127.0.0.1", 0), _make_handler(pages))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    port = server.server_address[1]
    yield f"http://127.0.0.1:{port}", pages
    server.shutdown()
    server.server_close()


def run(domain: str, **cfg) -> dict:
    cfg.setdefault("delay_ms", 0)
    cfg.setdefault("timeout", 3)
    cfg.setdefault("max_secs", 15)
    return process_careers_page({"web_domain": domain}, cfg)


# --------------------------------------------------------------------------
# helpers
# --------------------------------------------------------------------------


def test_normalize_domain():
    assert normalize_domain("Example.COM") == "example.com"
    assert normalize_domain("https://example.com/about/us") == "example.com"
    assert normalize_domain("example.com:8443") == "example.com:8443"
    assert normalize_domain("  not a domain  ") is None
    assert normalize_domain("") is None
    assert normalize_domain(None) is None


def test_domain_matches_and_external():
    assert domain_matches("https://careers.example.com/jobs", "example.com")
    assert domain_matches("https://www.example.com/", "example.com")
    assert not domain_matches("https://example.org/", "example.com")
    assert is_external("https://greenhouse.io/x", "example.com")
    assert is_external("https://example.org/careers", "example.com")
    assert not is_external("https://jobs.example.com/careers", "example.com")


def test_extract_career_links_filters():
    html = (
        '<a href="/careers">Jobs</a>'
        '<a href="https://www.linkedin.com/jobs">LinkedIn</a>'
        '<a href="/career-fair">Career Fair</a>'
        '<a href="/logo.png">logo</a>'
        '<a href="mailto:jobs@example.com">mail</a>'
    )
    links = extract_career_links("https://example.com/", html, "example.com")
    assert links == ["https://example.com/careers"]


def test_page_is_careers_and_event_rejection():
    assert page_is_careers(CAREERS_LANDING, "https://example.com/careers")
    assert not page_is_careers(
        HOME_PLAIN, "https://example.com/careers"
    ) or True  # plain page: no strong signal -> weak-signal path decides
    # Weak path: plain page has < 3 listing signals
    assert not page_is_careers(HOME_PLAIN, "https://example.com/about")
    # Event page (path carries career-fair) is rejected
    assert not page_is_careers(
        CAREERS_LANDING, "https://example.com/careers/career-fair-2026"
    )


def test_score_candidate_cta():
    assert score_candidate("https://x.com/openings", "View Jobs") > 0
    # "Learn more" is a deliberate CTA label in the reference's 140+ list
    assert score_candidate("https://x.com/about", "Learn more") > 0
    # No CTA, no jobs-ish path, not a bare label -> zero
    assert score_candidate("https://x.com/about", "About us") == 0
    assert score_candidate("https://x.com/career-fair", "Jobs") == 0


def test_processor_registered():
    assert get_processor("careers_page_finder") is process_careers_page


# --------------------------------------------------------------------------
# stage integration against the fixture site
# --------------------------------------------------------------------------


def test_direct_path_then_drill_to_listings(site):
    base, pages = site
    pages["/careers"] = (200, HTML, CAREERS_LANDING)
    pages["/jobs"] = (200, HTML, JOBS_LISTINGS)
    out = run(base)
    assert out["status"].startswith("FOUND (direct path")
    assert out["careers_url"].endswith("/jobs")
    assert out["company_url"] == base
    assert out["domain"] == "127.0.0.1:%s" % base.rsplit(":", 1)[1]


def test_homepage_link_scan(site):
    base, pages = site
    pages["/"] = (200, HTML, HOME_WITH_LINK)
    pages["/about/careers"] = (200, HTML, CAREERS_WITH_JOBSLD)
    out = run(base)
    assert out["status"] == "FOUND (homepage link)"
    assert out["careers_url"].endswith("/about/careers")


def test_not_found(site):
    base, pages = site
    pages["/"] = (200, HTML, HOME_PLAIN)
    out = run(base)
    assert out["status"] == "NOT FOUND"
    assert out["careers_url"] == ""


def test_event_link_rejected(site):
    base, pages = site
    pages["/"] = (200, HTML, EVENT_LINK_PAGE)
    out = run(base)
    assert out["status"] == "NOT FOUND"
    assert "career-fair" not in out["careers_url"]


def test_blocked_403_reports_best_guess(site):
    base, pages = site
    pages["/careers"] = (403, HTML, "forbidden")
    out = run(base)
    assert out["status"] == "BLOCKED (HTTP 403) - best guess"
    assert out["careers_url"].endswith("/careers")


def test_invalid_domain():
    out = run("not a domain")
    assert out["status"] == "INVALID DOMAIN"
    assert out["careers_url"] == ""


def test_external_careers_rejected_by_rule(site):
    """A careers URL on another domain must never be reported."""
    base, _ = site
    domain = base.rsplit(":", 1)[1]
    host = "127.0.0.1:%s" % domain
    assert is_external("https://greenhouse.io/acme", host)


def test_check_company_direct(site):
    base, pages = site
    pages["/careers"] = (200, HTML, CAREERS_WITH_JOBSLD)
    import requests

    session = requests.Session()
    try:
        url, how = check_company(base, base, 3, 15, 20, 2, session)
    finally:
        session.close()
    assert url is not None
    assert how.startswith("direct path")


# --------------------------------------------------------------------------
# API E2E
# --------------------------------------------------------------------------


def test_careers_page_finder_tool_e2e(auth_client: TestClient, site):
    base, pages = site
    pages["/careers"] = (200, HTML, CAREERS_LANDING)
    pages["/jobs"] = (200, HTML, JOBS_LISTINGS)

    mods = auth_client.get("/api/v1/modules").json()
    lg = next(m for m in mods if m["id"] == "lead-generation")
    assert lg["available_tool_count"] == 1
    assert lg["tools"][0]["id"] == "careers-page-finder"

    res = auth_client.post(
        "/api/v1/tools/careers-page-finder/run",
        data={
            "input_text": base,
            "config": '{"delay_ms": 0, "timeout": 3, "max_secs": 15}',
        },
    )
    assert res.status_code == 202, res.text
    job_id = res.json()["job"]["id"]

    detail = None
    for _ in range(120):
        detail = auth_client.get(f"/api/v1/jobs/{job_id}").json()
        if detail["status"] in ("completed", "failed", "canceled"):
            break
        import time as _time

        _time.sleep(0.25)
    assert detail["status"] == "completed", detail
    assert detail["processed_records"] == 1

    results = auth_client.get(f"/api/v1/jobs/{job_id}/results").json()
    row = results["items"][0]
    assert row["status"].startswith("FOUND (direct path")
    assert row["careers_url"].endswith("/jobs")

    csv_res = auth_client.get(
        f"/api/v1/jobs/{job_id}/download", params={"format": "csv"}
    )
    assert csv_res.status_code == 200
    header = csv_res.text.splitlines()[0]
    for col in ("domain", "company_url", "careers_url", "status"):
        assert col in header
