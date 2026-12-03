"""Bing Map Business Finder: discovery fan-out units, fixture REST E2E, API E2E.

The fixture server stands in for bing.com/maps (sessionKey page), the
dev.virtualearth.net REST endpoints (LocalSearch + Locations geocode)
and a discovered business website (stage-2 contact crawl).
"""
from __future__ import annotations

import base64
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

import pytest
import requests
from fastapi.testclient import TestClient

from app.engine.processors import bing_business_finder as bbf
from app.engine.processors import get_processor
from app.engine.processors.bing_business_finder import (
    OUTPUT_COLUMNS,
    _grid_views,
    _query_variants,
    _work_plan,
    discover_businesses,
    process_bing_business,
    session_key,
)

KEY = "fixture-session-key-0123456789abcdef"

HOMEPAGE = """
<html><head><title>Tea Stall Chennai</title></head><body>
<p>Welcome to the best tea stall in Chennai, serving filter tea, coffee and
snacks to the neighborhood since 1998. We open early every day and offer
fresh brews, quick service and a warm place to sit and talk with friends.</p>
<p>Call +91 44 4010 2000 or visit us on Gandhi Road, Chennai.</p>
<a href="tel:+914440102000">Call us</a>
<a href="/contact">Contact us</a>
<a href="https://www.facebook.com/teastallchennai">Facebook</a>
</body></html>
"""

CONTACT_PAGE = """
<html><body>
<h2>Contact Tea Stall Chennai</h2>
<p>Email us at hello@teastallchennai.com for bulk orders, catering and
feedback. We reply within one business day. Our address is 12, Gandhi Road,
Chennai, Tamil Nadu 600001 and we are open from 6am to 10pm every day of
the week, including public holidays.</p>
<a href="https://www.linkedin.com/company/teastallchennai">LinkedIn</a>
</body></html>
"""


def _ck_wrap(url: str) -> str:
    """The bing.com/ck/a base64 wrapper Bing ships as the Website field."""
    b64 = base64.urlsafe_b64encode(url.encode("utf-8")).decode("ascii").rstrip("=")
    return f"https://www.bing.com/ck/a?&u=a1{b64}&ntb=1"


def _entity(name: str, lat: float, lon: float, website: str) -> dict:
    return {
        "name": name,
        "Address": {
            "formattedAddress": f"12, {name} Road, Chennai, Tamil Nadu 600001",
            "locality": "Chennai",
            "adminDistrict": "Tamil Nadu",
            "countryRegion": "IN",
        },
        "PhoneNumber": "+91 44 4010 2000",
        "Website": website,
        "point": {"coordinates": [lat, lon]},
    }


def _resources(query: str, view: str, base: str) -> list[dict]:
    """5 entities per call: 2 shared with every other call (dedupe), 3
    query/view-specific (grid expansion), covering website variants:
    raw URL, ck-wrapped URL, none, and a directory domain."""
    out = [
        _entity("Common Tea Stall", 13.0850, 80.2700, base + "/"),
        _entity("No Site Tea Stall", 13.0900, 80.2750, ""),
    ]
    for i in range(3):
        name = f"{query} #{i} [{view or 'global'}]"
        if i == 1:
            site = "https://www.linkedin.com/company/teastallchennai"
        elif i == 2:
            # Bing's own link = listing without a real website.
            site = _ck_wrap("https://www.bing.com/search?q=tea+stall")
        else:
            site = _ck_wrap(base + "/")
        out.append(_entity(name, 13.10 + i * 0.01, 80.28 + i * 0.01, site))
    return out


@pytest.fixture()
def bing(monkeypatch):
    """Local stand-in: /maps/search, /REST/v1/*, plus a business website."""
    state = {"base": "", "maps_hits": 0, "ls_calls": [], "empty": False,
             "geo_shape": "array"}

    class Handler(BaseHTTPRequestHandler):
        def _send(self, status: int, ctype: str, body: str) -> None:
            data = body.encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):  # noqa: N802 - stdlib naming
            parsed = urlparse(self.path)
            path = parsed.path
            qs = parse_qs(parsed.query)

            if path == "/maps/search":
                state["maps_hits"] += 1
                self._send(
                    200,
                    "text/html; charset=utf-8",
                    f'<html><script>var cfg = {{"sessionKey": "{KEY}"}};</script></html>',
                )
                return

            if path == "/REST/v1/Locations":
                # Live Bing serves `bbox` as [south, west, north, east];
                # geo_shape="dict" switches to the boundingBox dict form.
                resource: dict = {
                    "name": "Chennai, India",
                    "point": {"type": "Point", "coordinates": [13.0827, 80.2707]},
                    "address": {"locality": "Chennai", "countryRegion": "IN"},
                }
                if state["geo_shape"] == "dict":
                    resource["boundingBox"] = {
                        "southLatitude": 12.85,
                        "westLongitude": 80.02,
                        "northLatitude": 13.24,
                        "eastLongitude": 80.34,
                    }
                else:
                    resource["bbox"] = [12.85, 80.02, 13.24, 80.34]
                body = {
                    "authenticationResultCode": "ValidCredentials",
                    "resourceSets": [{"resources": [resource]}],
                }
                self._send(200, "application/json", json.dumps(body))
                return

            if path == "/REST/v1/LocalSearch":
                query = (qs.get("query") or [""])[0]
                view = (qs.get("userMapView") or [""])[0]
                key = (qs.get("key") or [""])[0]
                state["ls_calls"].append((query, view, key))
                if key != KEY:
                    self._send(
                        200,
                        "application/json",
                        json.dumps({"authenticationResultCode": "InvalidCredentials"}),
                    )
                    return
                resources = (
                    [] if state["empty"] else _resources(query, view, state["base"])
                )
                self._send(
                    200,
                    "application/json",
                    json.dumps(
                        {
                            "authenticationResultCode": "ValidCredentials",
                            "resourceSets": [{"resources": resources}],
                        }
                    ),
                )
                return

            if path == "/":
                self._send(200, "text/html; charset=utf-8", HOMEPAGE)
                return
            if path == "/contact":
                self._send(200, "text/html; charset=utf-8", CONTACT_PAGE)
                return
            self._send(404, "text/plain", "not found")

        def log_message(self, *args):  # silence test output
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    state["base"] = f"http://127.0.0.1:{server.server_address[1]}"

    monkeypatch.setattr(bbf, "MAPS_PAGE_URL", state["base"] + "/maps/search?q={q}")
    monkeypatch.setattr(bbf, "LOCALSEARCH_URL", state["base"] + "/REST/v1/LocalSearch")
    monkeypatch.setattr(bbf, "GEOCODE_URL", state["base"] + "/REST/v1/Locations")
    # The sessionKey cache is module-global: start every test cold.
    bbf._KEY_CACHE["key"] = ""
    bbf._KEY_CACHE["at"] = 0.0

    yield state, state["base"]

    bbf._KEY_CACHE["key"] = ""
    bbf._KEY_CACHE["at"] = 0.0
    server.shutdown()
    server.server_close()


# --------------------------------------------------------------------------
# discovery units
# --------------------------------------------------------------------------


def test_query_variants():
    assert _query_variants("tea stall", "Chennai", True) == [
        "tea stall in Chennai",
        "tea stall Chennai",
        "tea stall",
    ]
    # Without a geocoded bbox the bare term would search the whole planet.
    assert _query_variants("tea stall", "Chennai", False) == [
        "tea stall in Chennai",
        "tea stall Chennai",
    ]
    assert _query_variants("tea stall", "", True) == ["tea stall"]
    assert _query_variants("", "Chennai", True) == ["Chennai"]
    assert _query_variants("", "", True) == []


def test_grid_views_cover_the_bbox():
    bbox = (12.85, 80.02, 13.24, 80.34)
    full, quads, sub = _grid_views(bbox)
    assert [float(x) for x in full.split(",")] == list(bbox)
    assert len(quads) == 4
    assert len(sub) == 16
    for cell in quads + sub:
        min_lat, min_lon, max_lat, max_lon = (float(x) for x in cell.split(","))
        assert 12.85 <= min_lat < max_lat <= 13.24
        assert 80.02 <= min_lon < max_lon <= 80.34


def test_work_plan_priority():
    # No bbox: only location-qualified queries, no view.
    assert _work_plan(["a", "b"], None) == [("a", None), ("b", None)]
    bbox = (12.85, 80.02, 13.24, 80.34)
    plan = _work_plan(["a", "b"], bbox)
    # Breadth first (every variant x full view), then quads x variants,
    # then the 16 sub-cells with the primary query.
    full = plan[0][1]
    assert plan[:2] == [("a", full), ("b", full)]
    assert len(plan) == 2 + 4 * 2 + 16


def test_geocode_bbox_supports_both_shapes(bing):
    """Live Bing serves `bbox` as an array; older responses use a dict."""
    state, _ = bing
    session = requests.Session()
    try:
        box = bbf.geocode_bbox(session, "Chennai", KEY, 5.0)
        assert box == (12.85, 80.02, 13.24, 80.34)  # [south, west, north, east]
        state["geo_shape"] = "dict"
        box = bbf.geocode_bbox(session, "Chennai", KEY, 5.0)
        assert box == (12.85, 80.02, 13.24, 80.34)  # boundingBox dict
    finally:
        session.close()


def test_session_key_extracted_and_cached(bing):
    state, _ = bing
    session = requests.Session()
    try:
        assert session_key(session) == KEY
        assert session_key(session) == KEY  # cached — no second page fetch
        assert state["maps_hits"] == 1
        assert session_key(session, force=True) == KEY
        assert state["maps_hits"] == 2
    finally:
        session.close()


def test_discover_fans_out_and_dedupes(bing):
    state, _ = bing
    session = requests.Session()
    try:
        entities, err = discover_businesses(
            session, "Chennai", "tea stall", max_results=10, delay=0.0, timeout=5.0
        )
    finally:
        session.close()
    assert err == ""
    names = [e["name"] for e in entities]
    assert len(names) == 10
    assert len(set(names)) == 10  # shared entities de-duplicated
    # variant fan-out really happened (several distinct queries, one key)
    queries = {q for q, _v, _k in state["ls_calls"]}
    assert len(queries) >= 2
    assert all(k == KEY for _q, _v, k in state["ls_calls"])


def test_discover_reports_no_results(bing):
    state, _ = bing
    state["empty"] = True
    session = requests.Session()
    try:
        entities, err = discover_businesses(
            session, "Chennai", "tea stall", max_results=5, delay=0.0, timeout=5.0
        )
    finally:
        session.close()
    assert err == ""
    assert entities == []


# --------------------------------------------------------------------------
# processor
# --------------------------------------------------------------------------


def test_processor_is_registered():
    assert get_processor("bing_business_finder") is process_bing_business


def test_process_expands_and_extracts_contacts(bing):
    rows = process_bing_business(
        {"location": "Chennai"},
        {
            "input_column": "location",
            "business_type": "tea stall",
            "max_results": 5,
            "delay_ms": 0,
            "timeout": 5,
            "extract_contacts": True,
            "max_pages": 2,
            "max_secs": 15,
        },
    )
    assert len(rows) == 5
    for row in rows:
        assert row["location"] == "Chennai"
        assert row["business_type"] == "tea stall"
        assert row["status"] == "OK"
        for col in OUTPUT_COLUMNS:
            assert col in row

    by_name = {r["business_name"]: r for r in rows}

    # ck-wrapped and raw Website fields both land on the fixture origin.
    assert by_name["Common Tea Stall"]["website"].startswith("http://127.0.0.1:")

    # no website -> honest status, empty contact columns
    no_site = by_name["No Site Tea Stall"]
    assert no_site["website"] == ""
    assert no_site["contacts_status"] == "NO WEBSITE"
    assert no_site["emails"] == "" and no_site["phones"] == ""

    # directory domain is never crawled
    skipped = [r for r in rows if "linkedin" in r["website"]]
    assert skipped and skipped[0]["contacts_status"] == "SKIPPED (non-company domain)"

    # Bing's own placeholder link means the listing has no real website
    placeholder = next(r for r in rows if " #2 " in r["business_name"])
    assert placeholder["website"] == ""
    assert placeholder["contacts_status"] == "NO WEBSITE"

    # stage 2 crawled the fixture site
    scraped = [r for r in rows if r["contacts_status"] == "OK"]
    assert scraped
    hit = scraped[0]
    assert "hello@teastallchennai.com" in hit["emails"]
    assert "4010" in hit["phones"]
    assert "Facebook:" in hit["social_links"]
    assert "/contact" in hit["pages_scraped"]


def test_process_without_contact_extraction(bing):
    rows = process_bing_business(
        {"location": "Chennai"},
        {
            "business_type": "tea stall",
            "max_results": 5,
            "delay_ms": 0,
            "timeout": 5,
            "extract_contacts": False,
        },
    )
    assert len(rows) == 5
    for row in rows:
        assert row["contacts_status"] == "SKIPPED (extract_contacts off)"
        assert row["emails"] == "" and row["phones"] == ""
    # discovery still reports the website even with extraction off
    assert any(row["website"] for row in rows)


def test_process_no_results_single_row(bing):
    state, _ = bing
    state["empty"] = True
    rows = process_bing_business(
        {"location": "Chennai"},
        {"business_type": "tea stall", "delay_ms": 0, "timeout": 5},
    )
    assert len(rows) == 1
    assert rows[0]["status"] == "NO RESULTS"
    assert rows[0]["location"] == "Chennai"
    for col in OUTPUT_COLUMNS:
        assert col in rows[0]


def test_process_empty_location_is_skipped():
    rows = process_bing_business({"location": "   "}, {"delay_ms": 0})
    assert len(rows) == 1
    assert rows[0]["status"] == "SKIPPED (empty location)"


# --------------------------------------------------------------------------
# API end-to-end
# --------------------------------------------------------------------------


def test_bing_business_finder_tool_e2e(auth_client: TestClient, bing):
    modules = auth_client.get("/api/v1/modules").json()
    bi = next(m for m in modules if m["id"] == "business-intelligence")
    assert bi["available_tool_count"] == 3
    assert any(t["id"] == "bing-business-finder" and t["available"] for t in bi["tools"])

    res = auth_client.post(
        "/api/v1/tools/bing-business-finder/run",
        data={
            "input_text": "Chennai",
            "config": (
                '{"business_type": "tea stall", "max_results": 5, '
                '"delay_ms": 0, "timeout": 5, "max_secs": 15}'
            ),
        },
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
    # one input location expands into five business rows
    assert detail["processed_records"] == 5

    results = auth_client.get(f"/api/v1/jobs/{job['id']}/results").json()
    for col in (
        "location",
        "business_name",
        "address",
        "phone",
        "website",
        "emails",
        "social_links",
        "contacts_status",
        "status",
    ):
        assert col in results["columns"]
    items = results["items"]
    assert len(items) == 5
    assert len({r["business_name"] for r in items}) == 5
    assert any(r["contacts_status"] == "OK" and r["emails"] for r in items)
