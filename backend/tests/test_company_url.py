"""Company URL Finder: scoring units, Bing lookups (fixture), API E2E.

Reference: vinut007/Bing-Company-url-finder (newenrich.py) — no-browser mode
(Bing Maps overlay API + Bing web search top-3, no Playwright).
"""
from __future__ import annotations

import base64
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

import pytest
from fastapi.testclient import TestClient

from app.engine.processors import company_url_finder as cuf
from app.engine.processors import get_processor
from app.engine.processors.company_url_finder import (
    decode_bing_href,
    extract_core_domain,
    name_ratio,
    ok_domain,
    pick_best_url,
    process_company_url,
    score_domain,
    tokenize_company,
    truncate_to_base_domain,
)

# --------------------------------------------------------------------------
# scoring units
# --------------------------------------------------------------------------


def test_score_domain_high_match():
    assert score_domain("Acme Industries", "https://www.acme-industries.com/") >= 0.85
    assert score_domain("Acme Industries Pvt Ltd", "https://acmeindustries.com/") >= 0.85
    # initials domain: IBM -> ibm.com
    assert score_domain("International Business Machines", "https://www.ibm.com/") >= 0.85


def test_score_domain_low_for_unrelated():
    # far below the 0.55 acceptance threshold — never picked by pick_best_url
    assert score_domain("Acme Industries", "https://random-shop.example/") < 0.55
    assert score_domain("", "https://acme.com/") == 0.0


def test_pick_best_url_filters_and_thresholds():
    urls = [
        "https://www.facebook.com/acmeindustries",   # BAD_DOMAINS -> filtered
        "https://www.acme-industries.com/about",     # best match
        "https://totally-unrelated-site.net/",       # below threshold
    ]
    best, score = pick_best_url("Acme Industries", urls, threshold=0.55)
    assert best == "https://www.acme-industries.com/"
    assert score >= 0.55

    none, low = pick_best_url(
        "Quantum BioPharma Ltd", ["https://totally-unrelated-site.net/"], 0.55
    )
    assert none is None


def test_ok_domain_blocks_directories_and_social():
    assert not ok_domain("https://www.wikipedia.org/wiki/Acme")
    assert not ok_domain("https://www.linkedin.com/company/acme")
    assert not ok_domain("https://opencorporates.com/companies/123")
    assert ok_domain("https://www.acme-industries.com/")
    assert ok_domain("https://sub.acme.com/x")


def test_extract_core_domain_and_tokenize():
    assert extract_core_domain("www.acme.co.uk") == "acme"
    assert extract_core_domain("sub.example.com") == "example"
    assert extract_core_domain("example.com") == "example"
    assert tokenize_company("Acme Industries Ltd.") == ["acme", "industries"]
    assert tokenize_company("3M Company") == ["3m"]


def test_decode_bing_href():
    plain = "https://acme-industries.com/about"
    assert decode_bing_href(plain) == plain

    target = "https://www.acme-industries.com/"
    b64 = base64.b64encode(target.encode()).decode().rstrip("=")
    wrapped = f"https://www.bing.com/ck/a?u=a1{b64}&amp;w=123"
    assert decode_bing_href(wrapped) == target


def test_truncate_to_base_domain():
    assert truncate_to_base_domain("https://x.com/path?q=1#frag") == "https://x.com/"


def test_name_ratio_strips_legal_suffix():
    """\"Reliance Industries\" must match its Wikidata label \"Reliance Industries Limited\"."""
    assert name_ratio("Reliance Industries", "Reliance Industries Limited") >= 0.85
    assert name_ratio("Acme Industries", "Acme Corporation") < 0.85
    assert name_ratio("Wipro", "Wipro") == pytest.approx(1.0)


def test_processor_registered():
    assert get_processor("company_url_finder") is process_company_url


# --------------------------------------------------------------------------
# fixture "Bing" server (overlay + search endpoints)
# --------------------------------------------------------------------------


def _make_handler(pages: dict[str, tuple[int, str, str]]):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802 - http.server API
            parsed = urlparse(self.path)
            entry = pages.get(parsed.path)
            if callable(entry):
                from urllib.parse import parse_qs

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
def bing(monkeypatch):
    """Local stand-in for bing.com + wikidata.org: /overlaybfpr, /search, /wikidata."""
    pages: dict[str, tuple[int, str, str]] = {}
    server = ThreadingHTTPServer(("127.0.0.1", 0), _make_handler(pages))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    monkeypatch.setattr(cuf, "OVERLAY_URL", base + "/overlaybfpr?q={q}")
    monkeypatch.setattr(cuf, "SEARCH_URL", base + "/search?q={q}")
    monkeypatch.setattr(cuf, "WIKIDATA_API", base + "/wikidata")
    monkeypatch.setattr(cuf, "_RETRY_WAIT", (0.01, 0.01))
    # default: no Wikidata entity (tests override per-case)
    pages["/wikidata"] = (200, "application/json", '{"search": []}')
    yield base, pages
    server.shutdown()
    server.server_close()


HTML = "text/html; charset=utf-8"

OVERLAY_HIT = (
    '<div class="pl" data-entity="{&quot;entity&quot;:{&quot;title&quot;:'
    '&quot;Acme Industries&quot;,&quot;website&quot;:'
    '&quot;https://www.acme-industries.com/&quot;}}"></div>'
)
OVERLAY_MISS = '<div class="overlay-container error">couldn&#39;t find</div>'

CK_TARGET = "https://www.acme-industries.com/"
CK_B64 = base64.b64encode(CK_TARGET.encode()).decode().rstrip("=")
SEARCH_HIT = f"""
<li class="b_algo"><div class="b_caption"><h2>
<a href="https://www.bing.com/ck/a?u=a1{CK_B64}&amp;w=1">Acme Industries - Official Site</a>
</h2></div></li>
<li class="b_algo"><div class="b_caption"><h2>
<a href="https://www.facebook.com/acmeindustries">Acme Industries | Facebook</a>
</h2></div></li>
<li class="b_algo"><div class="b_caption"><h2>
<a href="https://totally-unrelated-site.net/">News and gossip</a>
</h2></div></li>
"""


def test_overlay_hit_returns_maps_source(bing):
    _, pages = bing
    pages["/overlaybfpr"] = (200, HTML, OVERLAY_HIT)
    out = process_company_url(
        {"company_name": "Acme Industries"},
        {"delay_ms": 0, "timeout": 5, "use_search_fallback": True},
    )
    assert out["status"] == "OK"
    assert out["source"] == "bing_maps"
    assert out["url"] == "https://www.acme-industries.com/"
    assert out["match"] == "high"
    assert out["score"] >= 0.7
    assert out["company_name"] == "Acme Industries"  # input preserved


def test_maps_miss_falls_back_to_search(bing):
    _, pages = bing
    pages["/overlaybfpr"] = (200, HTML, OVERLAY_MISS)
    pages["/search"] = (200, HTML, SEARCH_HIT)
    out = process_company_url(
        {"company_name": "Acme Industries"},
        {"delay_ms": 0, "timeout": 5, "use_search_fallback": True},
    )
    assert out["status"] == "OK"
    assert out["source"] == "bing_search"
    # ck/a redirect decoded, facebook filtered, low-score site rejected
    assert out["url"] == "https://www.acme-industries.com/"
    assert out["match"] == "high"
    assert out["score"] >= 0.7


def test_search_rejects_low_score_and_returns_no_result(bing):
    _, pages = bing
    pages["/overlaybfpr"] = (200, HTML, OVERLAY_MISS)
    pages["/search"] = (
        200,
        HTML,
        '<li class="b_algo"><a href="https://totally-unrelated-site.net/">x</a></li>',
    )
    out = process_company_url(
        {"company_name": "Quantum BioPharma Ltd"},
        {"delay_ms": 0, "timeout": 5, "use_search_fallback": True},
    )
    assert out["status"] == "NO RESULT"
    assert out["url"] == ""


def test_rate_limited_status(bing):
    _, pages = bing
    pages["/overlaybfpr"] = (429, HTML, "too many requests")
    out = process_company_url(
        {"company_name": "Acme Industries"},
        {"delay_ms": 0, "timeout": 5, "use_search_fallback": False},
    )
    assert out["status"] == "RATE LIMITED"
    assert out["url"] == ""


def test_no_company_name():
    out = process_company_url({"company_name": "  "}, {"delay_ms": 0})
    assert out["status"] == "NO COMPANY NAME"
    out2 = process_company_url({"company_name": "NULL"}, {"delay_ms": 0})
    assert out2["status"] == "NO COMPANY NAME"


def test_search_disabled_skips_fallback(bing):
    _, pages = bing
    pages["/overlaybfpr"] = (200, HTML, OVERLAY_MISS)
    pages["/search"] = (500, HTML, "boom")
    out = process_company_url(
        {"company_name": "Acme Industries"},
        {"delay_ms": 0, "timeout": 5, "use_search_fallback": False},
    )
    assert out["status"] == "NO RESULT"


def test_process_batch_keeps_input_order_and_is_concurrent(bing):
    """The batch entry point must return one row per input row, in order."""
    _, pages = bing
    pages["/overlaybfpr"] = (200, HTML, OVERLAY_HIT)

    rows = [{"company_name": f"Company {i}"} for i in range(12)]
    out = cuf.process_batch(rows, {"delay_ms": 0, "timeout": 5, "workers": 6})
    assert len(out) == 12
    assert [r["company_name"] for r in out] == [r["company_name"] for r in rows]
    assert all(r["status"] == "OK" for r in out)
    # The engine reaches it through the registered processor's attribute.
    assert get_processor("company_url_finder").process_batch is cuf.process_batch


def test_process_batch_respects_worker_cap(bing):
    _, pages = bing
    pages["/overlaybfpr"] = (200, HTML, OVERLAY_HIT)
    rows = [{"company_name": f"C{i}"} for i in range(4)]
    # A nonsense worker count is clamped instead of raising.
    out = cuf.process_batch(rows, {"delay_ms": 0, "timeout": 5, "workers": 0})
    assert len(out) == 4
    out2 = cuf.process_batch(rows, {"delay_ms": 0, "timeout": 5, "workers": 9999})
    assert len(out2) == 4


# --------------------------------------------------------------------------
# query escalation + Wikidata fallback
# --------------------------------------------------------------------------

WIKIDATA_HIT = (
    '{"entities": {"Q123": {'
    '"labels": {"en": {"value": "Reliance Industries"}}, '
    '"claims": {"P856": [{"mainsnak": {"datavalue": {"type": "string", '
    '"value": "https://www.ril.com/"}}}]}}}}'
)

DECOY_SEARCH = (
    '<li class="b_algo"><a href="https://zhihu.com/question/1905682194673955993">x</a></li>'
)


def test_search_escalation_uses_official_website_query(bing):
    """First search gets a decoy; the escalated query must be used instead."""
    _, pages = bing
    pages["/overlaybfpr"] = (200, HTML, OVERLAY_MISS)

    def search(qs):
        q = (qs.get("q") or [""])[0]
        if "official website" in q:
            return (200, HTML, SEARCH_HIT)
        return (200, HTML, DECOY_SEARCH)

    pages["/search"] = search
    out = process_company_url(
        {"company_name": "Acme Industries"},
        {"delay_ms": 0, "timeout": 5},
    )
    assert out["status"] == "OK"
    assert out["source"] == "bing_search"
    assert out["url"] == "https://www.acme-industries.com/"


def test_wikidata_saves_the_decoy_case(bing):
    """Reliance-style case: Bing only offers decoys / low-score domains;
    the Wikidata official website (label match) must win."""
    _, pages = bing
    pages["/overlaybfpr"] = (200, HTML, OVERLAY_MISS)
    pages["/search"] = (200, HTML, DECOY_SEARCH)

    def wikidata(qs):
        action = (qs.get("action") or [""])[0]
        if action == "wbsearchentities":
            return (
                200,
                "application/json",
                '{"search": [{"id": "Q123", "label": "Reliance Industries"}]}',
            )
        return (200, "application/json", WIKIDATA_HIT)

    pages["/wikidata"] = wikidata
    out = process_company_url(
        {"company_name": "Reliance Industries"},
        {"delay_ms": 0, "timeout": 5},
    )
    assert out["status"] == "OK"
    assert out["source"] == "wikidata"
    assert out["url"] == "https://www.ril.com/"
    assert out["match"] == "high"   # entity label == query
    assert out["score"] < 0.55      # domain score stays informational


def test_wikidata_rejects_wrong_entity(bing):
    """A fuzzy Wikidata hit whose label and domain both mismatch must not ship."""
    _, pages = bing
    pages["/overlaybfpr"] = (200, HTML, OVERLAY_MISS)
    pages["/search"] = (200, HTML, DECOY_SEARCH)

    def wikidata(qs):
        action = (qs.get("action") or [""])[0]
        if action == "wbsearchentities":
            return (
                200,
                "application/json",
                '{"search": [{"id": "Q9", "label": "Mercury"}]}',
            )
        return (
            200,
            "application/json",
            '{"entities": {"Q9": {'
            '"labels": {"en": {"value": "Mercury"}}, '
            '"claims": {"P856": [{"mainsnak": {"datavalue": {"type": "string", '
            '"value": "https://www.mercury.com/"}}}]}}}}',
        )

    pages["/wikidata"] = wikidata
    out = process_company_url(
        {"company_name": "Acme Industries"},
        {"delay_ms": 0, "timeout": 5},
    )
    assert out["status"] == "NO RESULT"
    assert out["url"] == ""


def test_wikidata_near_exact_label_beats_search(bing):
    """Reliance-style case: search finds a high-scoring subsidiary page,
    but the exact-label Wikidata corporate site must win."""
    _, pages = bing
    pages["/overlaybfpr"] = (200, HTML, OVERLAY_MISS)
    pages["/search"] = (200, HTML, SEARCH_HIT)  # acme-industries.com (0.93)

    def wikidata(qs):
        action = (qs.get("action") or [""])[0]
        if action == "wbsearchentities":
            return (
                200,
                "application/json",
                '{"search": [{"id": "Q123", "label": "Acme Industries"}]}',
            )
        return (
            200,
            "application/json",
            '{"entities": {"Q123": {'
            '"labels": {"en": {"value": "Acme Industries"}}, '
            '"claims": {"P856": [{"mainsnak": {"datavalue": {"type": "string", '
            '"value": "https://www.acme.example/"}}}]}}}}',
        )

    pages["/wikidata"] = wikidata
    out = process_company_url(
        {"company_name": "Acme Industries"},
        {"delay_ms": 0, "timeout": 5},
    )
    assert out["status"] == "OK"
    assert out["source"] == "wikidata"
    assert out["url"] == "https://www.acme.example/"
    assert out["match"] == "high"


# --------------------------------------------------------------------------
# API end-to-end
# --------------------------------------------------------------------------


def test_company_url_finder_tool_e2e(auth_client: TestClient, bing):
    _, pages = bing
    pages["/overlaybfpr"] = (200, HTML, OVERLAY_HIT)
    pages["/search"] = (200, HTML, SEARCH_HIT)

    modules = auth_client.get("/api/v1/modules").json()
    bi = next(m for m in modules if m["id"] == "business-intelligence")
    assert bi["available_tool_count"] == 3
    assert any(t["id"] == "company-url-finder" and t["available"] for t in bi["tools"])

    res = auth_client.post(
        "/api/v1/tools/company-url-finder/run",
        data={
            "input_text": "Acme Industries\nGlobex Corporation",
            "config": '{"delay_ms": 0, "timeout": 5}',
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
        time.sleep(0.2)
    assert detail["status"] == "completed", detail.get("error")
    assert detail["processed_records"] == 2

    results = auth_client.get(f"/api/v1/jobs/{job['id']}/results").json()
    for col in ("url", "score", "match", "source", "status"):
        assert col in results["columns"]
    by_name = {r["company_name"]: r for r in results["items"]}
    assert by_name["Acme Industries"]["url"] == "https://www.acme-industries.com/"
    assert by_name["Acme Industries"]["status"] == "OK"
    assert by_name["Globex Corporation"]["status"] in ("OK", "NO RESULT")

    csv_res = auth_client.get(f"/api/v1/jobs/{job['id']}/download?format=csv")
    assert csv_res.status_code == 200
    body = csv_res.content.decode("utf-8-sig")
    assert "acme-industries.com" in body
    assert "url" in body.splitlines()[0]

    usage = auth_client.get("/api/v1/billing/usage").json()
    assert usage["consumed"] >= 2
