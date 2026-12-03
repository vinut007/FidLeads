"""Authentication flow tests."""
from __future__ import annotations

from fastapi.testclient import TestClient


def test_register_login_me(client: TestClient):
    res = client.post(
        "/api/v1/auth/register",
        json={
            "email": "founder@example.com",
            "password": "password123",
            "full_name": "Ada Founder",
            "organization_name": "Ada Labs",
        },
    )
    assert res.status_code == 201, res.text
    tokens = res.json()
    assert tokens["access_token"]
    assert tokens["refresh_token"]

    headers = {"Authorization": f"Bearer {tokens['access_token']}"}
    me = client.get("/api/v1/auth/me", headers=headers)
    assert me.status_code == 200, me.text
    body = me.json()
    assert body["user"]["email"] == "founder@example.com"
    assert body["organization"]["name"] == "Ada Labs"
    assert body["role"] == "owner"
    assert body["subscription"]["plan_code"] == "free"
    assert body["credits"]["granted"] > 0
    assert body["credits"]["available"] == body["credits"]["granted"]

    # Login again and confirm it works
    login = client.post(
        "/api/v1/auth/login",
        json={"email": "founder@example.com", "password": "password123"},
    )
    assert login.status_code == 200

    # Wrong password must fail
    bad = client.post(
        "/api/v1/auth/login",
        json={"email": "founder@example.com", "password": "wrongpass1"},
    )
    assert bad.status_code == 401

    # Duplicate registration must fail
    dup = client.post(
        "/api/v1/auth/register",
        json={
            "email": "founder@example.com",
            "password": "password123",
            "full_name": "Ada Founder",
        },
    )
    assert dup.status_code == 409


def test_unauthenticated_requests_rejected(client: TestClient):
    assert client.get("/api/v1/auth/me").status_code == 401
    assert client.get("/api/v1/dashboard/summary").status_code == 401


def test_refresh_and_logout(client: TestClient):
    res = client.post(
        "/api/v1/auth/register",
        json={
            "email": "refresh@example.com",
            "password": "password123",
            "full_name": "Refresh User",
        },
    )
    tokens = res.json()
    refresh = client.post("/api/v1/auth/refresh", json={"refresh_token": tokens["refresh_token"]})
    assert refresh.status_code == 200
    new_tokens = refresh.json()

    # Old refresh token is revoked after rotation
    reuse = client.post("/api/v1/auth/refresh", json={"refresh_token": tokens["refresh_token"]})
    assert reuse.status_code == 401

    # New token works
    ok = client.post("/api/v1/auth/refresh", json={"refresh_token": new_tokens["refresh_token"]})
    assert ok.status_code == 200

    # Logout invalidates the current refresh token
    out = client.post("/api/v1/auth/logout", json={"refresh_token": ok.json()["refresh_token"]})
    assert out.status_code == 200
    after = client.post(
        "/api/v1/auth/refresh", json={"refresh_token": ok.json()["refresh_token"]}
    )
    assert after.status_code == 401
