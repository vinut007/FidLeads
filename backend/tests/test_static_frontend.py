"""Static frontend serving: one origin for the React SPA + the API."""
from __future__ import annotations

from fastapi.testclient import TestClient

from app.core.config import settings
from app.main import create_app


def _make_dist(tmp_path):
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text(
        "<html><body>FIDLEADS-SHELL</body></html>", encoding="utf-8"
    )
    (dist / "assets" / "app-abc123.js").write_text(
        "console.log('app')", encoding="utf-8"
    )
    (dist / "favicon.svg").write_text("<svg/>", encoding="utf-8")
    return dist


def test_spa_served_with_api_priority(tmp_path, monkeypatch):
    dist = _make_dist(tmp_path)
    monkeypatch.setattr(settings, "FRONTEND_DIST", str(dist))

    with TestClient(create_app()) as client:
        # The React shell and its hashed assets are served directly.
        res = client.get("/")
        assert res.status_code == 200
        assert "FIDLEADS-SHELL" in res.text
        assert client.get("/assets/app-abc123.js").status_code == 200
        assert client.get("/favicon.svg").status_code == 200

        # Client-side routes fall back to the shell (BrowserRouter).
        res = client.get("/tools/english-translate")
        assert res.status_code == 200
        assert "FIDLEADS-SHELL" in res.text

        # API, docs and health keep priority over the SPA catch-all...
        assert client.get("/health").status_code == 200
        assert client.get("/docs").status_code == 200
        assert client.get("/openapi.json").status_code == 200
        # ...and unknown API paths stay honest 404s, never HTML.
        res = client.get("/api/v1/no-such-endpoint")
        assert res.status_code == 404
        assert "FIDLEADS-SHELL" not in res.text


def test_api_only_without_frontend_dist(client: TestClient):
    # Development default (FRONTEND_DIST empty): the API serves no SPA.
    assert settings.FRONTEND_DIST == ""
    res = client.get("/definitely-not-a-route")
    assert res.status_code == 404
    assert "FIDLEADS-SHELL" not in res.text
