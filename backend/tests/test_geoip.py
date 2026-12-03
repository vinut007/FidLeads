"""Login-location feature: geoip resolution + admin exposure.

The geo lookup must never hit the network for loopback/private/test
addresses (also what keeps the test suite offline) and the admin users
payload must carry the resolved location.
"""
from __future__ import annotations

from sqlalchemy import select

from app.models import User
from app.services.geoip import lookup_location


def test_private_and_invalid_ips_resolve_locally_without_network():
    assert lookup_location(None) is None
    assert lookup_location("") is None
    assert lookup_location("testclient") is None          # TestClient peer
    assert lookup_location("127.0.0.1") is None           # loopback
    assert lookup_location("192.168.1.10") is None        # private
    assert lookup_location("10.0.0.1") is None
    assert lookup_location("not-an-ip") is None


def test_admin_users_payload_includes_last_login_location(auth_client, db_session):
    # Promote the test user to admin.
    user = db_session.execute(
        select(User).where(User.email == auth_client.user_email)
    ).scalar_one()
    user.is_admin = True
    db_session.commit()

    # Re-login so the serializer has a fresh last_login_at to work with.
    res_login = auth_client.post(
        "/api/v1/auth/login",
        json={"email": auth_client.user_email, "password": "supersecret1"},
    )
    assert res_login.status_code == 200, res_login.text
    auth_client.headers.update(
        {"Authorization": f"Bearer {res_login.json()['access_token']}"}
    )

    res = auth_client.get("/api/v1/admin/users")
    assert res.status_code == 200, res.text
    me = next(u for u in res.json()["items"] if u["email"] == auth_client.user_email)
    assert "last_login_location" in me
    # TestClient's IP is not a public address, so nothing could resolve.
    assert me["last_login_location"] is None


def test_login_still_succeeds_with_location_task_attached(auth_client):
    """The post-login geo task must not affect the login response."""
    res = auth_client.post(
        "/api/v1/auth/login",
        json={"email": auth_client.user_email, "password": "supersecret1"},
    )
    assert res.status_code == 200, res.text
    assert "access_token" in res.json()
