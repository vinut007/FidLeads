"""Test fixtures: isolated SQLite database + authenticated test client."""
from __future__ import annotations

import os
import sys

# Environment must be configured BEFORE any app import.
os.environ.setdefault("DATABASE_URL", "sqlite:///./test_fidleads.db")
os.environ.setdefault("SECRET_KEY", "test-secret-key-0123456789abcdef-test")
os.environ.setdefault("ENV", "test")
os.environ.setdefault("CORS_ORIGINS", "http://localhost:5173")
# .env (test-mode toggle) must never leak into the test suite.
os.environ["UNLIMITED_CREDITS"] = "false"
# Static SPA serving must stay off in tests (see test_static_frontend).
os.environ["FRONTEND_DIST"] = ""
# The web-contacts tests crawl a local fixture HTTP server on 127.0.0.1.
os.environ["ALLOW_PRIVATE_FETCH"] = "true"

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Base  # noqa: E402


@pytest.fixture(scope="session", autouse=True)
def _database():
    if os.path.exists("test_fidleads.db"):
        os.remove("test_fidleads.db")
    Base.metadata.create_all(engine)
    yield
    Base.metadata.drop_all(engine)
    engine.dispose()
    try:
        if os.path.exists("test_fidleads.db"):
            os.remove("test_fidleads.db")
    except PermissionError:
        pass  # Windows file lock; harmless in test runs


@pytest.fixture()
def client():
    with TestClient(app) as c:
        yield c


@pytest.fixture()
def auth_client(client: TestClient):
    """Registered + logged-in client with Authorization headers."""
    email = f"user_{os.urandom(4).hex()}@example.com"
    res = client.post(
        "/api/v1/auth/register",
        json={
            "email": email,
            "password": "supersecret1",
            "full_name": "Test User",
            "organization_name": "Test Workspace",
        },
    )
    assert res.status_code == 201, res.text
    tokens = res.json()
    client.headers.update({"Authorization": f"Bearer {tokens['access_token']}"})
    client.refresh_token = tokens["refresh_token"]
    client.user_email = email
    return client


@pytest.fixture()
def db_session():
    session = SessionLocal()
    yield session
    session.close()
