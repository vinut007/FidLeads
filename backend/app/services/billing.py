"""Plan seeding and subscription/credit helpers."""
from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models import Plan, Subscription, UsageCredit


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


PLAN_DEFINITIONS = [
    {
        "code": "free",
        "name": "Free",
        "description": "Explore FIDLEADS with a monthly credit allowance.",
        "price_inr": 0,
        "gst_percent": 0,
        "monthly_credits_attr": "FREE_MONTHLY_CREDITS",
        "features": [
            "100 credits / month",
            "1 project",
            "Text Cleaner tool",
            "Community support",
        ],
        "sort_order": 0,
    },
    {
        "code": "starter",
        "name": "Starter",
        "description": "For individuals validating leads and small datasets.",
        "price_inr": 999,
        "gst_percent": 18,
        "monthly_credits_attr": "STARTER_MONTHLY_CREDITS",
        "features": [
            "5,000 credits / month",
            "3 projects",
            "Email & phone validation",
            "File conversion",
            "Email support",
        ],
        "sort_order": 1,
    },
    {
        "code": "pro",
        "name": "Pro",
        "description": "The full data intelligence stack for growing teams.",
        "price_inr": 4599,
        "gst_percent": 18,
        "monthly_credits_attr": "PRO_MONTHLY_CREDITS",
        "features": [
            "30,000 credits / month",
            "Unlimited projects",
            "All intelligence modules",
            "Workflow automation",
            "API access",
            "Priority support",
        ],
        "sort_order": 2,
    },
    {
        "code": "business",
        "name": "Business",
        "description": "High-volume processing with team controls.",
        "price_inr": 9999,
        "gst_percent": 18,
        "monthly_credits_attr": "BUSINESS_MONTHLY_CREDITS",
        "features": [
            "80,000 credits / month",
            "Team roles & audit logs",
            "Distributed processing",
            "Webhooks",
            "Dedicated support",
        ],
        "sort_order": 3,
    },
    {
        "code": "enterprise",
        "name": "Enterprise",
        "description": "Custom limits, deployment and compliance needs.",
        "price_inr": 0,
        "gst_percent": 18,
        "monthly_credits_attr": None,
        "features": [
            "Custom credits",
            "Custom SLA",
            "SSO & advanced RBAC",
            "On-prem / VPC options",
        ],
        "sort_order": 4,
    },
]


def seed_plans(db: Session) -> None:
    """Idempotently create the pricing plans."""
    for definition in PLAN_DEFINITIONS:
        existing = db.execute(select(Plan).where(Plan.code == definition["code"])).scalar_one_or_none()
        credits = (
            getattr(settings, definition["monthly_credits_attr"])
            if definition["monthly_credits_attr"]
            else 0
        )
        if existing:
            existing.monthly_credits = credits
            continue
        db.add(
            Plan(
                code=definition["code"],
                name=definition["name"],
                description=definition["description"],
                price_inr=definition["price_inr"],
                gst_percent=definition["gst_percent"],
                monthly_credits=credits,
                features=json.dumps(definition["features"]),
                sort_order=definition["sort_order"],
            )
        )
    db.commit()


def current_period() -> tuple[date, date]:
    today = utcnow().date()
    next_month = (today.replace(day=1) + timedelta(days=32)).replace(day=1)
    return today, next_month - timedelta(days=1)


def ensure_credits(db: Session, organization_id: str, plan: Plan | None = None) -> UsageCredit:
    """Return (creating if needed) the credit bucket for the current period."""
    start, end = current_period()
    credit = db.execute(
        select(UsageCredit).where(
            UsageCredit.organization_id == organization_id,
            UsageCredit.period_start == start,
        )
    ).scalar_one_or_none()
    if credit:
        _apply_unlimited_topup(db, credit)
        return credit
    if plan is None:
        plan = get_plan(db, "free") or _fallback_free_plan()
    credit = UsageCredit(
        organization_id=organization_id,
        period_start=start,
        period_end=end,
        granted=plan.monthly_credits,
        consumed=0,
        reserved=0,
    )
    db.add(credit)
    db.commit()
    db.refresh(credit)
    _apply_unlimited_topup(db, credit)
    return credit


def _apply_unlimited_topup(db: Session, credit: UsageCredit) -> None:
    """Test mode: keep `available` at (or above) the configured floor.

    Consumption is still tracked for dashboards and history — the pool is
    simply refilled so no feature is ever blocked by plan limits.
    """
    if not settings.UNLIMITED_CREDITS:
        return
    target = credit.consumed + credit.reserved + settings.UNLIMITED_CREDITS_FLOOR
    if credit.granted < target:
        credit.granted = target
        db.commit()
        db.refresh(credit)


def _fallback_free_plan() -> Plan:
    return Plan(code="free", name="Free", monthly_credits=settings.FREE_MONTHLY_CREDITS)


def get_plan(db: Session, code: str) -> Plan | None:
    return db.execute(select(Plan).where(Plan.code == code)).scalar_one_or_none()


def active_subscription(db: Session, organization_id: str) -> Subscription | None:
    return db.execute(
        select(Subscription)
        .where(
            Subscription.organization_id == organization_id,
            Subscription.status.in_(["active", "trialing", "past_due"]),
        )
        .order_by(Subscription.created_at.desc())
    ).scalars().first()


def grant_plan(db: Session, organization_id: str, plan_code: str) -> Subscription:
    """Activate (or replace with) a subscription and top up credits."""
    plan = get_plan(db, plan_code)
    if not plan:
        raise ValueError(f"Unknown plan: {plan_code}")
    now = utcnow()
    sub = active_subscription(db, organization_id)
    if not sub:
        sub = Subscription(
            organization_id=organization_id,
            plan_id=plan.id,
            status="active",
            current_period_start=now,
            current_period_end=now + timedelta(days=30),
        )
        db.add(sub)
    else:
        sub.plan_id = plan.id
        sub.status = "active"
        sub.current_period_start = now
        sub.current_period_end = now + timedelta(days=30)
        sub.canceled_at = None
        sub.cancel_at_period_end = False
    db.commit()

    # Top up the credit bucket to at least the plan's monthly allowance.
    start, end = current_period()
    credit = db.execute(
        select(UsageCredit).where(
            UsageCredit.organization_id == organization_id,
            UsageCredit.period_start == start,
        )
    ).scalar_one_or_none()
    if not credit:
        credit = UsageCredit(
            organization_id=organization_id,
            period_start=start,
            period_end=end,
            granted=plan.monthly_credits,
        )
        db.add(credit)
    elif credit.granted < plan.monthly_credits:
        credit.granted = plan.monthly_credits
    db.commit()
    db.refresh(sub)
    return sub
