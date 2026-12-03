"""Guest login: admin-issued one-time access codes."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from app.models import User


def _make_admin(auth_client, db_session):
    user = db_session.execute(
        select(User).where(User.email == auth_client.user_email)
    ).scalar_one()
    user.is_admin = True
    db_session.commit()
    return user


def _future(days: int = 7) -> str:
    return (datetime.now(timezone.utc) + timedelta(days=days)).isoformat()


def test_guest_redeem_creates_temp_account_with_credits(auth_client, client, db_session):
    _make_admin(auth_client, db_session)

    # Admin creates a one-time code with a custom credit grant.
    res = auth_client.post(
        "/api/v1/admin/guest-codes",
        json={"label": "Trial", "expires_at": _future(), "credits": 12345},
    )
    assert res.status_code == 201, res.text
    code = res.json()["code"]
    assert code and res.json()["credits"] == 12345

    # Guest redeems it on a clean (unauthenticated) client.
    res = client.post("/api/v1/auth/guest-redeem", json={"code": code.lower()})
    assert res.status_code == 200, res.text
    tokens = res.json()
    assert tokens["access_token"]

    guest_headers = {"Authorization": f"Bearer {tokens['access_token']}"}
    me = client.get("/api/v1/auth/me", headers=guest_headers)
    assert me.status_code == 200, me.text
    body = me.json()
    assert body["user"]["is_guest"] is True
    assert body["credits"]["granted"] == 12345
    assert body["credits"]["available"] == 12345

    # One-time: second redemption of the same code is rejected.
    res = client.post("/api/v1/auth/guest-redeem", json={"code": code})
    assert res.status_code == 409, res.text


def test_guest_redeem_unlimited_and_plan(auth_client, client, db_session):
    _make_admin(auth_client, db_session)

    res = auth_client.post(
        "/api/v1/admin/guest-codes",
        json={"expires_at": _future(), "unlimited_credits": True, "code": "UNLIMITED1"},
    )
    assert res.status_code == 201, res.text
    assert res.json()["unlimited_credits"] is True

    res = client.post("/api/v1/auth/guest-redeem", json={"code": "UNLIMITED1"})
    assert res.status_code == 200, res.text
    me = client.get(
        "/api/v1/auth/me", headers={"Authorization": f"Bearer {res.json()['access_token']}"}
    ).json()
    assert me["credits"]["available"] >= 1_000_000_000


def test_guest_redeem_rejects_expired_and_unknown(auth_client, client, db_session):
    _make_admin(auth_client, db_session)

    res = client.post("/api/v1/auth/guest-redeem", json={"code": "NOSUCHCODE"})
    assert res.status_code == 401, res.text

    # Admin cannot create an already-expired code...
    res = auth_client.post(
        "/api/v1/admin/guest-codes",
        json={"expires_at": (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()},
    )
    assert res.status_code == 400, res.text


def test_guest_access_blocked_after_expiry(auth_client, client, db_session):
    _make_admin(auth_client, db_session)
    res = auth_client.post(
        "/api/v1/admin/guest-codes",
        json={"expires_at": _future(7), "code": "SHORTLIVED"},
    )
    assert res.status_code == 201, res.text

    res = client.post("/api/v1/auth/guest-redeem", json={"code": "SHORTLIVED"})
    assert res.status_code == 200, res.text
    token = res.json()["access_token"]

    # Force THIS test's guest expiry into the past.
    me_now = client.get(
        "/api/v1/auth/me", headers={"Authorization": f"Bearer {token}"}
    ).json()
    guest = db_session.execute(
        select(User).where(User.email == me_now["user"]["email"])
    ).scalar_one()
    guest.expires_at = datetime.now(timezone.utc) - timedelta(minutes=1)
    db_session.commit()

    me = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert me.status_code == 401, me.text


def test_revoked_guest_code_cannot_be_redeemed(auth_client, client, db_session):
    _make_admin(auth_client, db_session)
    res = auth_client.post(
        "/api/v1/admin/guest-codes",
        json={"expires_at": _future(), "code": "REVOKEME1"},
    )
    code_id = res.json()["id"]
    assert auth_client.delete(f"/api/v1/admin/guest-codes/{code_id}").status_code == 200

    res = client.post("/api/v1/auth/guest-redeem", json={"code": "REVOKEME1"})
    assert res.status_code == 401, res.text
