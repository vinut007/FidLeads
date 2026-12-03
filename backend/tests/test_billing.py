"""Billing, plans, credits and payment verification tests."""
from __future__ import annotations

from fastapi.testclient import TestClient


def test_plans_are_seeded_with_correct_pricing(client: TestClient):
    res = client.get("/api/v1/billing/plans")
    assert res.status_code == 200
    plans = {p["code"]: p for p in res.json()}
    assert set(plans) >= {"free", "starter", "pro", "business", "enterprise"}
    assert plans["pro"]["price_inr"] == 4599
    assert plans["starter"]["price_inr"] == 999
    assert plans["business"]["price_inr"] == 9999
    assert plans["free"]["price_inr"] == 0
    assert plans["pro"]["features"]


def test_new_workspace_starts_on_free_plan(auth_client: TestClient):
    res = auth_client.get("/api/v1/billing/subscription")
    assert res.status_code == 200
    body = res.json()
    assert body["plan"]["code"] == "free"
    assert body["credits"]["granted"] > 0
    assert body["credits"]["available"] == body["credits"]["granted"]


def test_checkout_requires_payment_configuration(auth_client: TestClient):
    res = auth_client.post("/api/v1/billing/checkout", json={"plan_code": "pro"})
    # In test env Razorpay keys are absent -> clear, honest error (never fake success).
    assert res.status_code == 400
    assert res.json()["error"]["code"] == "payments_not_configured"


def test_verify_rejects_invalid_signature(auth_client: TestClient):
    res = auth_client.post(
        "/api/v1/billing/verify",
        json={"order_id": "order_x", "payment_id": "pay_x", "signature": "bogus"},
    )
    assert res.status_code in (400, 401)
    assert res.json()["error"]["code"] in ("invalid_signature", "payments_not_configured")


def test_usage_endpoint(auth_client: TestClient):
    res = auth_client.get("/api/v1/billing/usage")
    assert res.status_code == 200
    body = res.json()
    assert body["plan_code"] == "free"
    assert body["available"] == body["granted"] - body["consumed"]
    assert body["jobs_this_month"] == 0


def test_unlimited_credits_test_mode(auth_client: TestClient, db_session):
    """UNLIMITED_CREDITS=true tops the pool up to the floor and flags the API.

    This is a local test toggle only — the default (false) path must keep
    normal plan enforcement, which the other tests in this file verify.
    """
    from app.core.config import settings
    from app.models import UsageCredit
    from app.services import billing as billing_service

    # --- off (default): flag is false, no top-up happens -----------------
    res = auth_client.get("/api/v1/auth/me")
    assert res.status_code == 200
    assert res.json()["credits"]["unlimited"] is False

    # --- on: pool refills to the floor, API reports unlimited ------------
    settings.UNLIMITED_CREDITS = True
    try:
        _, org = _org_of(auth_client, db_session)
        credit = billing_service.ensure_credits(db_session, org.id)
        # Drain the pool below the floor, then ensure_credits refills it.
        credit.consumed = credit.granted - 5
        db_session.commit()

        credit = billing_service.ensure_credits(db_session, org.id)
        assert credit.available >= settings.UNLIMITED_CREDITS_FLOOR

        res = auth_client.get("/api/v1/auth/me")
        assert res.json()["credits"]["unlimited"] is True
        res = auth_client.get("/api/v1/billing/usage")
        assert res.json()["unlimited"] is True
        res = auth_client.get("/api/v1/dashboard/summary")
        assert res.json()["credits_unlimited"] is True
        res = auth_client.get("/api/v1/billing/subscription")
        assert res.json()["credits"]["unlimited"] is True
    finally:
        settings.UNLIMITED_CREDITS = False

    # --- back off: enforcement restored ----------------------------------
    res = auth_client.get("/api/v1/auth/me")
    assert res.json()["credits"]["unlimited"] is False


def _org_of(auth_client: TestClient, db_session):
    from sqlalchemy import select

    from app.models import Membership, Organization

    email = auth_client.user_email
    from app.models import User

    user = db_session.execute(select(User).where(User.email == email)).scalar_one()
    member = db_session.execute(
        select(Membership).where(Membership.user_id == user.id)
    ).scalar_one()
    org = db_session.get(Organization, member.organization_id)
    return member, org
