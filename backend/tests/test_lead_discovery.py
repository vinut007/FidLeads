"""Lead Discovery: Prospect Finder, Decision-Maker Extractor, Company
Prospect List and Audience Scorer.

Everything runs against a local fixture HTTP server standing in for the
public web (Bing SERP + a company site); the LinkedIn public-profile
fetch is stubbed at the ``fetch_page`` boundary so no test ever talks to
LinkedIn. Production behaviour for a refused anonymous request is
covered: the row must say BLOCKED / RATE LIMITED / PARTIAL — never a
guessed person.
"""
from __future__ import annotations

import base64
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

import pytest
from fastapi.testclient import TestClient

from app.engine.processors import get_processor
from app.engine.processors import lead_discovery as proc
from app.services import lead_discovery as ld
from app.services import tools_catalog

# --------------------------------------------------------------------------
# fixture pages
# --------------------------------------------------------------------------

PROFILE_NITIN = """<!DOCTYPE html><html lang="en"><head>
<meta charset="UTF-8">
<title>Nitin Sharma - Data Engineer at Google | LinkedIn</title>
<meta property="og:title" content="Nitin Sharma - Data Engineer at Google | LinkedIn">
<meta name="description" content="Data Engineer at Google · Building streaming pipelines · Experience: Google · Education: IIT Bombay · Location: Bengaluru · 500 connections on LinkedIn. View Nitin Sharma's profile on LinkedIn, a professional community of 1 billion members.">
<script type="application/ld+json">
{"@context":"http://schema.org","@graph":[{"@type":"Person","name":"Nitin Sharma",
"jobTitle":"Data Engineer","worksFor":{"@type":"Organization","name":"Google"},
"address":{"@type":"PostalAddress","addressLocality":"Bengaluru","addressCountry":"IN"},
"description":"Streaming pipelines and analytics."}]}
</script></head><body>
<h1 class="top-card-layout__title">Nitin Sharma</h1></body></html>"""

PROFILE_RITU = """<!DOCTYPE html><html lang="en"><head>
<title>Ritu Verma - HR Manager - Infosys | LinkedIn</title>
<meta property="og:title" content="Ritu Verma - HR Manager - Infosys | LinkedIn">
<meta name="description" content="HR Manager at Infosys · Experience: Infosys · Location: Pune · 300 connections on LinkedIn.">
<script type="application/ld+json">
{"@context":"http://schema.org","@type":"Person","name":"Ritu Verma",
"jobTitle":"HR Manager","worksFor":{"@type":"Organization","name":"Infosys"},
"address":{"@type":"PostalAddress","addressLocality":"Pune","addressCountry":"IN"}}
</script></head><body><h1>Ritu Verma</h1></body></html>"""

PROFILE_JANE = """<!DOCTYPE html><html lang="en"><head>
<title>Jane Doe - Chief Executive Officer - Acme Industries | LinkedIn</title>
<meta property="og:title" content="Jane Doe - Chief Executive Officer - Acme Industries | LinkedIn">
<script type="application/ld+json">
{"@context":"http://schema.org","@type":"Person","name":"Jane Doe",
"jobTitle":"Chief Executive Officer","worksFor":{"@type":"Organization","name":"Acme Industries"},
"address":{"@type":"PostalAddress","addressLocality":"London","addressCountry":"GB"}}
</script></head><body><h1>Jane Doe</h1></body></html>"""

GATED_BODY = """<!DOCTYPE html><html><head><title>LinkedIn</title></head>
<body><p>Please sign in to view this profile.</p>
<a href="https://www.linkedin.com/authwall?fromSignIn=true">Sign in</a>
</body></html>"""

ACME_HOME = """<!DOCTYPE html><html><head>
<title>Acme Industries | Building things that last</title>
<meta property="og:site_name" content="Acme Industries">
<script type="application/ld+json">
{"@context":"http://schema.org","@type":"Organization","name":"Acme Industries",
"url":"https://www.acme-industries.com/"}
</script></head><body>
<nav><a href="/team">Our Team</a><a href="/about">About us</a></nav>
</body></html>"""

ACME_TEAM = """<!DOCTYPE html><html><head>
<title>Our Team - Acme Industries</title></head><body>
<h2>Leadership</h2>
<section><h3>Jane Doe</h3><p>Chief Executive Officer</p></section>
<section><h3>John Roe</h3><p>Head of Human Resources</p></section>
<section><h3>Sam Lee</h3><p>Account Executive</p></section>
</body></html>"""


def serp(*results: tuple[str, str, str]) -> str:
    """Minimal but structurally real Bing SERP (``b_algo`` blocks)."""
    blocks = []
    for url, title, snippet in results:
        blocks.append(
            '<li class="b_algo"><h2>'
            f'<a href="{url}">{title}</a></h2>'
            f'<div class="b_caption"><p>{snippet}</p></div></li>'
        )
    return (
        "<html><head><title>Bing</title></head><body><ol id=\"b_results\">"
        + "".join(blocks)
        + "</ol></body></html>"
    )


PROFILE_HITS = [
    (
        "https://www.linkedin.com/in/nitin-sharma-data?trk=public",
        "Nitin Sharma - Data Engineer - Google | LinkedIn",
        "Nitin Sharma - Data Engineer at Google · Location: Bengaluru · "
        "500+ connections on LinkedIn.",
    ),
    (
        "https://www.linkedin.com/in/ritu-verma-hr",
        "Ritu Verma - HR Manager - Infosys | LinkedIn",
        "Ritu Verma - HR Manager at Infosys · Location: Pune · "
        "300+ connections on LinkedIn.",
    ),
]

# slug -> (status, final_url, body) for the stubbed LinkedIn fetch.
PROFILES = {
    "nitin-sharma-data": (200, "https://www.linkedin.com/in/nitin-sharma-data", PROFILE_NITIN),
    "ritu-verma-hr": (200, "https://www.linkedin.com/in/ritu-verma-hr", PROFILE_RITU),
    "jane-doe-ceo": (200, "https://www.linkedin.com/in/jane-doe-ceo", PROFILE_JANE),
    "gated-person": (
        200,
        "https://www.linkedin.com/authwall?fromSignIn=true",
        GATED_BODY,
    ),
    "throttled-person": (429, "https://www.linkedin.com/in/throttled-person", ""),
    "gone-person": (404, "https://www.linkedin.com/in/gone-person", ""),
}


def _make_handler(pages: dict[str, object]):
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
def web(monkeypatch):
    """Local stand-in for the public web: /search + a company site."""
    pages: dict[str, object] = {
        "/search": (200, "text/html", serp(*PROFILE_HITS)),
        "/": (200, "text/html", ACME_HOME),
        "/team": (200, "text/html", ACME_TEAM),
    }
    server = ThreadingHTTPServer(("127.0.0.1", 0), _make_handler(pages))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    monkeypatch.setattr(ld, "SEARCH_URL", base + "/search?q={q}")
    yield base, pages
    server.shutdown()
    server.server_close()


@pytest.fixture()
def profiles(monkeypatch):
    """Stub the LinkedIn public-profile fetch (no network, no login)."""
    monkeypatch.setattr(ld, "MIN_LINKEDIN_INTERVAL", 0.0)
    real_fetch = ld.fetch_page

    def fake_fetch(url, timeout, session, headers=None):
        if "linkedin.com" in str(url):
            slug = ld.profile_url(url).rstrip("/").rsplit("/", 1)[-1]
            status, final, body = PROFILES.get(slug, (404, url, ""))
            return (status, final, body)
        return real_fetch(url, timeout, session, headers)

    monkeypatch.setattr(ld, "fetch_page", fake_fetch)


@pytest.fixture(autouse=True)
def clean_state(monkeypatch):
    """No LinkedIn throttle/cooldown leaks between tests."""
    monkeypatch.setattr(ld, "MIN_LINKEDIN_INTERVAL", 0.0)
    ld.reset_state()
    yield
    ld.reset_state()


# --------------------------------------------------------------------------
# units: parsing, matching, domain rules
# --------------------------------------------------------------------------


def test_processors_registered():
    assert get_processor("prospect_finder") is proc.process_prospect_finder
    assert get_processor("decision_maker") is proc.process_decision_maker
    assert get_processor("company_prospect") is proc.process_company_prospect
    assert get_processor("audience_scorer") is proc.process_audience_scorer
    for fn in (
        proc.process_prospect_finder,
        proc.process_decision_maker,
        proc.process_company_prospect,
        proc.process_audience_scorer,
    ):
        assert hasattr(fn, "process_batch")


def test_catalog_declares_four_available_tools_billed_per_input():
    tools = tools_catalog.list_tools("lead-discovery")
    assert len(tools) == 4
    assert all(t["available"] for t in tools)
    assert all(t["bill_per_input"] for t in tools)
    assert all(t["credits_per_record"] == 1 for t in tools)
    assert {t["id"] for t in tools} == {
        "prospect-finder",
        "decision-maker-extractor",
        "company-prospect-list",
        "audience-scorer",
    }
    module = next(m for m in tools_catalog.list_modules() if m["id"] == "lead-discovery")
    assert module["available_tool_count"] == 4


def test_parse_profile_page_reads_jsonld_and_meta():
    fields = ld.parse_profile_page(PROFILE_NITIN)
    assert fields["name"] == "Nitin Sharma"
    assert fields["headline"] == "Data Engineer"
    assert fields["current_company"] == "Google"
    assert "Bengaluru" in fields["location"]
    assert fields["about"] == "Streaming pipelines and analytics."


def test_parse_profile_page_of_empty_body_returns_blanks():
    assert ld.parse_profile_page("")["name"] == ""
    assert ld.parse_profile_page("<html><body>nothing here</body></html>")["name"] == ""


def test_profile_url_normalises_wrappers():
    assert (
        ld.profile_url("https://uk.linkedin.com/in/nitin-sharma-data?trk=x")
        == "https://www.linkedin.com/in/nitin-sharma-data"
    )
    assert ld.profile_url("https://www.linkedin.com/company/acme") == ""
    assert ld.profile_url("https://www.acme.com/in/x") == ""


def test_ok_company_domain_filters_directories_and_social():
    assert ld.ok_company_domain("https://www.acme-industries.com/about")
    assert ld.ok_company_domain("https://sub.acme.com/")
    assert not ld.ok_company_domain("https://www.linkedin.com/company/acme")
    assert not ld.ok_company_domain("https://www.g2.com/products/acme/reviews")
    assert not ld.ok_company_domain("https://www.glassdoor.com/Reviews/acme")
    assert not ld.ok_company_domain("https://www.google.com/search?q=acme")


def test_site_base_keeps_http_and_drops_paths():
    assert ld.site_base("acme.com") == "https://acme.com"
    assert ld.site_base("https://acme.com/about?x=1") == "https://acme.com"
    assert ld.site_base("http://127.0.0.1:8080/team") == "http://127.0.0.1:8080"
    assert ld.site_base("") == ""


def test_decode_bing_href_wrapped_url():
    target = "https://www.linkedin.com/in/nitin-sharma-data"
    b64 = base64.b64encode(target.encode()).decode().rstrip("=")
    wrapped = f"https://www.bing.com/ck/a?u=a1{b64}&amp;w=1"
    assert ld.decode_bing_href(wrapped) == target
    assert ld.decode_bing_href(target) == target


def test_extract_persons_from_team_page():
    persons = ld.extract_persons(ACME_TEAM)
    by_name = {p["name"]: p["title"] for p in persons}
    assert by_name["Jane Doe"] == "Chief Executive Officer"
    assert by_name["John Roe"] == "Head of Human Resources"
    # "Account Executive" carries no decision-maker keyword: the heading
    # heuristic only keeps people whose role text looks like a real role.
    assert "Sam Lee" not in by_name


def test_extract_persons_ignores_section_headings():
    html = "<html><body><h3>Our Leadership Team</h3><p>Meet the people</p></body></html>"
    assert ld.extract_persons(html) == []


def test_role_matches_by_meaning_not_wording():
    assert ld.role_matches("CEO", "Chief Executive Officer")
    assert ld.role_matches("CEO", "Founder & CEO")
    assert ld.role_matches("HR Manager", "Head of Human Resources")
    assert ld.role_matches("IT Manager", "Director of Engineering")
    assert ld.role_matches("Sales Manager", "Head of Business Development")
    assert not ld.role_matches("Sales Manager", "Chief Executive Officer")
    assert not ld.role_matches("CEO", "Office Manager")


def test_split_terms_accepts_commas_pipes_and_newlines():
    assert ld.split_terms("CEO, HR Manager | Sales Manager\nCTO") == [
        "CEO",
        "HR Manager",
        "Sales Manager",
        "CTO",
    ]
    assert ld.split_terms("") == []


# --------------------------------------------------------------------------
# 1 · Prospect Finder
# --------------------------------------------------------------------------


def test_prospect_queries_scope_free_text_to_public_profiles():
    """A pasted line must search profile pages, not the open web.

    Bing ranks Wikipedia/YouTube for a bare "Name Company linkedin" query
    and returns no profile at all — the raw-line path has to scope to
    ``site:linkedin.com/in`` exactly like the structured path does.
    """
    raw = proc.build_prospect_queries("", "", "", "", "Sundar Pichai Google")
    assert raw == ["Sundar Pichai Google site:linkedin.com/in"]

    # An explicit site: scope the user already wrote is kept as-is.
    custom = proc.build_prospect_queries("", "", "", "", "foo site:github.com")
    assert custom == ["foo site:github.com"]

    # Structured columns stay scoped and keep their order.
    structured = proc.build_prospect_queries(
        "Nitin Sharma", "Google", "Data Engineer", "Bengaluru", ""
    )
    assert structured == [
        '"Nitin Sharma" "Google" site:linkedin.com/in',
        '"Data Engineer" "Google" site:linkedin.com/in',
    ]
    assert len(structured) <= 2  # at most two searches per record


def test_prospect_finder_returns_public_profile_fields(web, profiles):
    rows = [{"query": "Nitin Sharma Google"}]
    out = proc.process_batch_prospect(
        rows, {"delay_ms": 0, "timeout": 5, "workers": 2, "max_prospects": 5}
    )
    assert len(out) == 2
    by_url = {r["profile_url"]: r for r in out}

    nitin = by_url["https://www.linkedin.com/in/nitin-sharma-data"]
    assert nitin["status"] == ld.STATUS_OK
    assert nitin["source"] == ld.SOURCE_PROFILE
    assert nitin["name"] == "Nitin Sharma"
    assert nitin["headline"] == "Data Engineer"
    assert nitin["current_company"] == "Google"
    assert "Bengaluru" in nitin["location"]
    assert nitin["search_company"] == ""
    assert nitin["note"] == ""

    ritu = by_url["https://www.linkedin.com/in/ritu-verma-hr"]
    assert ritu["name"] == "Ritu Verma"
    assert ritu["current_company"] == "Infosys"


def test_prospect_finder_reads_structured_columns(web, profiles):
    rows = [{"name": "Ritu Verma", "company": "Infosys", "title": "HR Manager"}]
    out = proc.process_batch_prospect(
        rows, {"delay_ms": 0, "timeout": 5, "workers": 1, "max_prospects": 5}
    )
    assert len(out) == 2
    assert {r["name"] for r in out} == {"Nitin Sharma", "Ritu Verma"}
    assert all(r["search_company"] == "Infosys" for r in out)


def test_prospect_finder_reports_search_rate_limit_honestly(web, profiles, monkeypatch):
    pages = web[1]
    pages["/search"] = (429, "text/html", "too many requests")
    rows = [{"query": "anyone at all"}]
    out = proc.process_batch_prospect(
        rows, {"delay_ms": 0, "timeout": 5, "workers": 1}
    )
    assert len(out) == 1
    assert out[0]["status"] == ld.STATUS_RATE_LIMITED
    assert "throttled" in out[0]["note"]
    assert out[0]["profile_url"] == ""
    assert out[0]["name"] == ""


def test_search_200_without_a_serp_is_not_reported_as_no_result(web):
    """HTTP 200 with no result container means the query was not answered.

    A consent shell / degraded page must read as throttled — saying
    "no public profile matched" would be a guess dressed as a fact.
    """
    pages = web[1]
    pages["/search"] = (200, "text/html", "<html><body>consent wall</body></html>")
    session = ld.checkout_session()
    try:
        hits, rate_limited = ld.search(session, "anything", 5.0)
        assert hits == []
        assert rate_limited is True

        # A real SERP that simply has no organic results is a genuine miss.
        pages["/search"] = (200, "text/html", serp())
        hits, rate_limited = ld.search(session, "anything", 5.0)
        assert hits == []
        assert rate_limited is False
    finally:
        ld.checkin_session(session)


def test_site_ignored_direct_answer_is_retried_through_the_worker(
    web, profiles, monkeypatch
):
    """Render's IP gets a Bing answer that ignores site: — retry elsewhere.

    The direct answer carries unrelated social pages (the operator was
    silently dropped); the Worker retry returns the real site-scoped
    results, and the row ends up with the actual profiles.
    """
    base, pages = web
    pages["/search"] = (
        200,
        "text/html",
        serp(
            (
                "https://www.instagram.com/sundar.pichai/",
                "Sundar Pichai (@sundar.pichai) • Instagram",
                "Profile photos and posts.",
            )
        ),
    )
    # The Worker's neutral egress gets the real, site-scoped SERP.
    pages["/internal/search"] = (200, "text/html", serp(*PROFILE_HITS))
    monkeypatch.setattr(ld.settings, "LINKEDIN_PROXY_URL", base)
    monkeypatch.setattr(ld.settings, "LINKEDIN_PROXY_SECRET", "test-secret")

    out = proc.process_batch_prospect(
        [{"query": "Nitin Sharma Google"}],
        {"delay_ms": 0, "timeout": 5, "workers": 1, "max_prospects": 5},
    )
    assert len(out) == 2
    assert {r["name"] for r in out} == {"Nitin Sharma", "Ritu Verma"}
    assert all(r["status"] == ld.STATUS_OK for r in out)


def test_worker_retry_reports_rate_limited_when_it_is_also_refused(
    web, profiles, monkeypatch
):
    """Direct refused AND proxy refused -> honest RATE LIMITED, no guessing."""
    base, pages = web
    pages["/search"] = (429, "text/html", "slow down")
    pages["/internal/search"] = (429, "text/html", "slow down too")
    monkeypatch.setattr(ld.settings, "LINKEDIN_PROXY_URL", base)
    monkeypatch.setattr(ld.settings, "LINKEDIN_PROXY_SECRET", "test-secret")

    out = proc.process_batch_prospect(
        [{"query": "anyone at all"}],
        {"delay_ms": 0, "timeout": 5, "workers": 1},
    )[0]
    assert out["status"] == ld.STATUS_RATE_LIMITED
    assert out["profile_url"] == ""
    assert out["name"] == ""


def test_site_missed_detects_ignored_operator():
    good = [{"url": "https://www.linkedin.com/in/someone"}]
    assert ld._site_missed('"x" site:linkedin.com/in', good) is False
    assert ld._site_missed('"x" site:linkedin.com/in', []) is True
    junk = [{"url": "https://www.instagram.com/someone/"}]
    assert ld._site_missed('"x" site:linkedin.com/in', junk) is True
    # Subdomains and path prefixes still count as on-site.
    regional = [{"url": "https://uk.linkedin.com/in/someone"}]
    assert ld._site_missed('"x" site:linkedin.com/in', regional) is False
    # /in must be a path segment, not a prefix of /industries.
    industries = [{"url": "https://www.linkedin.com/industries/x"}]
    assert ld._site_missed('"x" site:linkedin.com/in', industries) is True
    # No site: scope -> nothing to miss.
    assert ld._site_missed("plain query", junk) is False


def test_no_result_note_says_which_miss_it_was(web, profiles):
    """'No results' and 'results, but no profiles' are different facts."""
    pages = web[1]

    # Empty SERP -> the engine found nothing at all.
    pages["/search"] = (200, "text/html", serp())
    out = proc.process_batch_prospect(
        [{"query": "nobody special"}],
        {"delay_ms": 0, "timeout": 5, "workers": 1},
    )[0]
    assert out["status"] == ld.STATUS_NO_RESULT
    assert "no results" in out["note"].lower()

    # Results exist, but none is a public profile page -> say exactly that.
    pages["/search"] = (
        200,
        "text/html",
        serp(
            (
                "https://en.wikipedia.org/wiki/Nobody",
                "Nobody - Wikipedia",
                "Nobody is a placeholder.",
            )
        ),
    )
    out = proc.process_batch_prospect(
        [{"query": "nobody special"}],
        {"delay_ms": 0, "timeout": 5, "workers": 1},
    )[0]
    assert out["status"] == ld.STATUS_NO_RESULT
    assert "1 web results" in out["note"]
    assert "public profile" in out["note"]


def test_prospect_finder_marks_gated_profile_partial_not_faked(web, profiles, monkeypatch):
    pages = web[1]
    pages["/search"] = (
        200,
        "text/html",
        serp(
            (
                "https://www.linkedin.com/in/gated-person",
                "Hidden Person - Operations Manager - Acme | LinkedIn",
                "Hidden Person - Operations Manager at Acme · Location: Berlin",
            )
        ),
    )
    out = proc.process_batch_prospect(
        [{"query": "hidden person acme"}],
        {"delay_ms": 0, "timeout": 5, "workers": 1, "fetch_profiles": True},
    )
    assert len(out) == 1
    row = out[0]
    assert row["status"] == ld.STATUS_PARTIAL
    assert row["source"] == ld.SOURCE_SEARCH
    assert row["name"] == "Hidden Person"  # from the public search result
    assert "sign-in" in row["note"].lower()
    assert row["profile_url"] == "https://www.linkedin.com/in/gated-person"


def test_prospect_finder_reports_rate_limited_profile(web, profiles, monkeypatch):
    pages = web[1]
    pages["/search"] = (
        200,
        "text/html",
        serp(
            (
                "https://www.linkedin.com/in/throttled-person",
                "Busy Person - Sales Manager - Acme | LinkedIn",
                "Busy Person - Sales Manager at Acme · Location: Madrid",
            )
        ),
    )
    out = proc.process_batch_prospect(
        [{"query": "busy person acme"}],
        {"delay_ms": 0, "timeout": 5, "workers": 1, "fetch_profiles": True},
    )
    assert out[0]["status"] == ld.STATUS_PARTIAL_RATE_LIMITED
    assert out[0]["name"] == "Busy Person"  # search index only, labelled as such
    assert out[0]["source"] == ld.SOURCE_SEARCH
    assert "429" in out[0]["note"]


def test_prospect_finder_without_profile_fetch_uses_search_index(web, profiles):
    out = proc.process_batch_prospect(
        [{"query": "Nitin Sharma Google"}],
        {"delay_ms": 0, "timeout": 5, "workers": 1, "fetch_profiles": False},
    )
    assert len(out) == 2
    assert all(r["source"] == ld.SOURCE_SEARCH for r in out)
    assert all(r["status"] == ld.STATUS_OK for r in out)
    assert {r["name"] for r in out} == {"Nitin Sharma", "Ritu Verma"}


def test_prospect_finder_missing_query_is_not_invented(web, profiles):
    out = proc.process_batch_prospect([{"notes": ""}], {"delay_ms": 0})
    assert len(out) == 1
    assert out[0]["status"] == ld.STATUS_NO_QUERY
    assert out[0]["profile_url"] == ""


def test_prospect_finder_no_result_when_index_has_no_profiles(web, profiles, monkeypatch):
    web[1]["/search"] = (200, "text/html", serp())
    out = proc.process_batch_prospect(
        [{"query": "ghost person"}], {"delay_ms": 0, "timeout": 5, "workers": 1}
    )
    assert len(out) == 1
    assert out[0]["status"] == ld.STATUS_NO_RESULT
    assert out[0]["profile_url"] == ""


def test_prospect_finder_isolates_one_bad_record(web, profiles, monkeypatch):
    real_search = ld.search

    def exploding_search(session, query, timeout=10.0, limit=20):
        if "boom" in query:
            raise RuntimeError("search exploded")
        return real_search(session, query, timeout, limit)

    monkeypatch.setattr(ld, "search", exploding_search)
    rows = [{"query": "boom"}, {"query": "Nitin Sharma Google"}]
    out = proc.process_batch_prospect(
        rows, {"delay_ms": 0, "timeout": 5, "workers": 2, "max_prospects": 3}
    )
    assert out[0]["status"].startswith(ld.STATUS_ERROR)
    assert out[1]["name"] == "Nitin Sharma"  # input order is preserved


# --------------------------------------------------------------------------
# 2 · Decision-Maker Extractor
# --------------------------------------------------------------------------


def test_decision_maker_covers_every_requested_role(web, profiles, monkeypatch):
    base, pages = web

    def role_search(qs):
        query = (qs.get("q") or [""])[0]
        if "CEO" in query:
            return (
                200,
                "text/html",
                serp(
                    (
                        "https://www.linkedin.com/in/jane-doe-ceo",
                        "Jane Doe - Chief Executive Officer - Acme Industries | LinkedIn",
                        "Jane Doe - Chief Executive Officer · Location: London",
                    )
                ),
            )
        return (200, "text/html", serp())

    pages["/search"] = role_search

    rows = [
        {
            "company": "Acme Industries",
            "domain": f"{base}",
        }
    ]
    out = proc.process_batch_decision(
        rows,
        {
            "roles": "CEO, HR Manager, Sales Manager",
            "delay_ms": 0,
            "timeout": 5,
            "workers": 1,
        },
    )
    assert len(out) == 3
    assert [r["role"] for r in out] == ["CEO", "HR Manager", "Sales Manager"]
    assert all(r["search_company"] == "Acme Industries" for r in out)

    ceo = out[0]
    assert ceo["status"] == ld.STATUS_OK
    assert ceo["source"] == ld.SOURCE_PROFILE
    assert ceo["name"] == "Jane Doe"
    assert ceo["profile_url"].endswith("/jane-doe-ceo")

    hr = out[1]
    assert hr["status"] == ld.STATUS_OK
    assert hr["source"] == ld.SOURCE_COMPANY_PAGE
    assert hr["name"] == "John Roe"
    assert hr["headline"] == "Head of Human Resources"
    assert hr["page_url"].endswith("/team")

    sales = out[2]
    assert sales["status"] == proc.STATUS_NOT_FOUND
    assert sales["name"] == ""


def test_decision_maker_reports_rate_limited_search(web, profiles, monkeypatch):
    base, pages = web
    pages["/search"] = (429, "text/html", "slow down")
    out = proc.process_batch_decision(
        [{"company": "Acme Industries", "domain": base}],
        {
            "roles": "CEO",
            "use_company_pages": False,
            "delay_ms": 0,
            "timeout": 5,
            "workers": 1,
        },
    )
    assert len(out) == 1
    assert out[0]["status"] == ld.STATUS_RATE_LIMITED
    assert out[0]["name"] == ""


def test_decision_maker_needs_a_company(web, profiles):
    out = proc.process_batch_decision([{"notes": ""}], {"delay_ms": 0})
    assert len(out) == 1
    assert out[0]["status"] == ld.STATUS_NO_QUERY


def test_decision_maker_resolves_the_domain_when_only_a_name_is_given(
    web, profiles, monkeypatch
):
    base, pages = web

    def search_handler(qs):
        query = (qs.get("q") or [""])[0]
        if "official website" in query:
            return (
                200,
                "text/html",
                serp(
                    (
                        f"{base}/about",
                        "Acme Industries - official site",
                        "Acme Industries home page",
                    )
                ),
            )
        return (200, "text/html", serp())

    pages["/search"] = search_handler
    out = proc.process_batch_decision(
        [{"company": "Acme Industries"}],
        {
            "roles": "HR Manager",
            "delay_ms": 0,
            "timeout": 5,
            "workers": 1,
        },
    )
    assert len(out) == 1
    row = out[0]
    assert row["search_domain"] == f"127.0.0.1:{base.rsplit(':', 1)[1]}"
    assert row["status"] == ld.STATUS_OK
    assert row["source"] == ld.SOURCE_COMPANY_PAGE
    assert row["name"] == "John Roe"


# --------------------------------------------------------------------------
# 3 · Company Prospect List
# --------------------------------------------------------------------------


def _dead_server() -> tuple[ThreadingHTTPServer, str]:
    class NotFound(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            self.send_response(404)
            self.end_headers()

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), NotFound)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f"http://127.0.0.1:{server.server_address[1]}"


def test_company_prospect_list_returns_verified_company_sites(web, monkeypatch):
    base, pages = web
    dead, dead_base = _dead_server()
    try:
        pages["/search"] = (
            200,
            "text/html",
            serp(
                (f"{base}/acme", "Acme Industries - official site", "Acme Industries"),
                ("https://www.linkedin.com/company/acme", "Acme | LinkedIn", ""),
                ("https://www.g2.com/products/acme/reviews", "Acme Reviews", ""),
                (f"{dead_base}/ghost", "Ghost Corp - Home", "Ghost Corp"),
            ),
        )
        out = proc.process_batch_company(
            [{"industry": "HR software", "location": "India"}],
            {"delay_ms": 0, "timeout": 5, "workers": 1, "verify_website": True},
        )
    finally:
        dead.shutdown()
        dead.server_close()

    assert len(out) == 2  # linkedin + g2 filtered out as directories/social
    ok = out[0]
    assert ok["company"] == "Acme Industries"  # name the site publishes itself
    assert ok["domain"] == f"127.0.0.1:{base.rsplit(':', 1)[1]}"
    assert ok["site_title"].startswith("Acme Industries")
    assert ok["status"] == ld.STATUS_OK
    assert ok["search_industry"] == "HR software"
    assert ok["search_location"] == "India"

    partial = out[1]
    assert partial["status"] == ld.STATUS_PARTIAL
    assert "not reachable" in partial["note"]


def test_company_prospect_list_reports_rate_limit(web, monkeypatch):
    web[1]["/search"] = (403, "text/html", "forbidden")
    out = proc.process_batch_company(
        [{"industry": "dentists", "location": "Berlin"}],
        {"delay_ms": 0, "timeout": 5, "workers": 1},
    )
    assert len(out) == 1
    assert out[0]["status"] == ld.STATUS_RATE_LIMITED
    assert out[0]["url"] == ""


def test_company_prospect_list_needs_an_audience(web):
    out = proc.process_batch_company([{"notes": ""}], {"delay_ms": 0})
    assert out[0]["status"] == ld.STATUS_NO_QUERY


def test_company_prospect_list_uses_free_text_input(web, monkeypatch):
    base, pages = web
    pages["/search"] = (
        200,
        "text/html",
        serp((f"{base}/acme", "Acme Industries", "Acme Industries")),
    )
    out = proc.process_batch_company(
        [{"query": "coffee roasters in London"}],
        {"delay_ms": 0, "timeout": 5, "workers": 1, "verify_website": False},
    )
    assert len(out) == 1
    assert out[0]["status"] == ld.STATUS_OK
    assert out[0]["note"] == "Not verified (verification off)."
    assert out[0]["url"].startswith("http://127.0.0.1:")


# --------------------------------------------------------------------------
# 4 · Audience Scorer (offline)
# --------------------------------------------------------------------------


def test_audience_scorer_qualifies_a_matching_row():
    row = {
        "title": "Senior Data Engineer",
        "industry": "IT services",
        "location": "Bengaluru, India",
    }
    out = proc.process_audience_scorer(
        row,
        {
            "target_titles": "Data Engineer, Software Engineer",
            "target_industries": "IT services",
            "target_locations": "Bengaluru",
            "min_score": 60,
        },
    )[0]
    assert out["audience_score"] == 100
    assert out["audience_segment"] == "A"
    assert out["status"] == "QUALIFIED"
    assert "title: Data Engineer" in out["matched_signals"]
    assert "location: Bengaluru" in out["matched_signals"]
    assert "title=40" in out["score_breakdown"]


def test_audience_scorer_rejects_an_off_audience_row():
    row = {"title": "Accountant", "industry": "Banking", "location": "Mumbai"}
    out = proc.process_audience_scorer(
        row,
        {
            "target_titles": "Data Engineer",
            "target_industries": "IT services",
            "target_locations": "Bengaluru",
            "min_score": 60,
        },
    )[0]
    assert out["audience_score"] == 0
    assert out["audience_segment"] == "D"
    assert out["status"] == "BELOW THRESHOLD"
    assert out["matched_signals"] == ""


def test_audience_scorer_ignores_signals_the_row_does_not_have():
    """A file without an industry column must not be penalised for it."""
    out = proc.process_audience_scorer(
        {"title": "Data Engineer"},
        {"target_titles": "Data Engineer", "target_industries": "Pharma"},
    )[0]
    assert out["audience_score"] == 100
    assert out["status"] == "QUALIFIED"
    assert "industry" not in out["score_breakdown"]


def test_audience_scorer_reads_column_aliases():
    out = proc.process_audience_scorer(
        {"headline": "HR Manager at Globex", "city": "Pune"},
        {"target_titles": "HR Manager", "target_locations": "Pune"},
    )[0]
    assert out["audience_score"] == 100
    assert out["status"] == "QUALIFIED"


def test_audience_scorer_requires_criteria():
    out = proc.process_audience_scorer({"title": "CEO"}, {})[0]
    assert out["status"] == "NO TARGET CRITERIA"
    assert out["audience_score"] == ""


def test_audience_scorer_requires_data():
    # Two columns, neither of them a title/industry/location column:
    # there is nothing to match the target titles against.
    out = proc.process_audience_scorer(
        {"email": "someone@example.com", "phone": "+1 555 0100"},
        {"target_titles": "CEO"},
    )[0]
    assert out["status"] == "NO DATA"
    assert out["audience_score"] == ""


def test_audience_scorer_is_deterministic():
    row = {"title": "Data Engineer", "location": "Pune"}
    cfg = {"target_titles": "Data Engineer", "target_locations": "Pune"}
    first = proc.process_audience_scorer(row, cfg)[0]
    second = proc.process_audience_scorer(row, cfg)[0]
    assert first == second


# --------------------------------------------------------------------------
# end-to-end through the job engine (billing per submitted search)
# --------------------------------------------------------------------------


def test_prospect_finder_end_to_end(auth_client: TestClient, web, profiles):
    res = auth_client.post(
        "/api/v1/tools/prospect-finder/run",
        data={
            "input_text": "Nitin Sharma Google\nRitu Verma Infosys",
            "config": '{"delay_ms": 0, "timeout": 5, "max_prospects": 3}',
        },
    )
    assert res.status_code == 202, res.text
    job = res.json()["job"]
    assert job["total_records"] == 2

    detail = job
    for _ in range(60):
        detail = auth_client.get(f"/api/v1/jobs/{job['id']}").json()
        if detail["status"] in ("completed", "failed", "canceled"):
            break
        import time

        time.sleep(0.2)
    assert detail["status"] == "completed", detail.get("error")
    # 2 submitted searches, each returning both public profiles -> 4 rows
    # out; billing stays per submitted search (2 credits).
    assert detail["processed_records"] == 4

    results = auth_client.get(f"/api/v1/jobs/{job['id']}/results").json()
    for column in ("name", "headline", "profile_url", "source", "status", "note"):
        assert column in results["columns"], results["columns"]
    names = {r["name"] for r in results["items"]}
    assert names == {"Nitin Sharma", "Ritu Verma"}

    csv_body = auth_client.get(
        f"/api/v1/jobs/{job['id']}/download?format=csv"
    ).content.decode("utf-8-sig")
    assert "linkedin.com/in/nitin-sharma-data" in csv_body

    usage = auth_client.get("/api/v1/billing/usage").json()
    assert usage["consumed"] >= 2  # one credit per submitted search


def test_audience_scorer_end_to_end(auth_client: TestClient):
    res = auth_client.post(
        "/api/v1/tools/audience-scorer/run",
        data={
            "input_text": "Data Engineer at Acme | Bengaluru\nAccountant at Bank | Mumbai",
            "config": '{"target_titles": "Data Engineer", '
                      '"target_locations": "Bengaluru", "min_score": 60}',
        },
    )
    assert res.status_code == 202, res.text
    job = res.json()["job"]

    detail = job
    for _ in range(40):
        detail = auth_client.get(f"/api/v1/jobs/{job['id']}").json()
        if detail["status"] in ("completed", "failed", "canceled"):
            break
        import time

        time.sleep(0.1)
    assert detail["status"] == "completed", detail.get("error")

    results = auth_client.get(f"/api/v1/jobs/{job['id']}/results").json()
    for column in ("audience_score", "audience_segment", "status"):
        assert column in results["columns"]
    items = {r["value"]: r for r in results["items"]}
    assert items["Data Engineer at Acme | Bengaluru"]["status"] == "QUALIFIED"
    assert items["Accountant at Bank | Mumbai"]["status"] == "BELOW THRESHOLD"
