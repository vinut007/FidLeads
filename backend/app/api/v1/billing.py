"""Billing: plans, checkout (Razorpay test mode), verification, invoices, usage."""
from __future__ import annotations

import hashlib
import hmac
import json
import secrets
from datetime import datetime, timezone
from decimal import Decimal

from fastapi import APIRouter, Request
from sqlalchemy import func, select

from app.core.config import settings
from app.core.deps import CurrentOrg, DbDep, audit, enforce_rate_limit
from app.core.errors import AppError, NotFound
from app.models import Invoice, Plan, ProcessingJob, Subscription, UsageCredit
from app.schemas.common import (
    CheckoutIn,
    CheckoutOut,
    MessageOut,
    PlanOut,
    UsageOut,
)
from app.services import billing as billing_service

router = APIRouter(prefix="/billing", tags=["Billing"])


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _plan_out(plan: Plan) -> PlanOut:
    try:
        features = json.loads(plan.features or "[]")
    except json.JSONDecodeError:
        features = []
    return PlanOut(
        id=plan.id,
        code=plan.code,
        name=plan.name,
        description=plan.description,
        price_inr=float(plan.price_inr),
        gst_percent=float(plan.gst_percent),
        monthly_credits=plan.monthly_credits,
        features=features,
        is_active=plan.is_active,
    )


@router.get("/plans", response_model=list[PlanOut])
def plans(db: DbDep) -> list[PlanOut]:
    billing_service.seed_plans(db)
    rows = db.execute(select(Plan).where(Plan.is_active.is_(True)).order_by(Plan.sort_order)).scalars().all()
    return [_plan_out(p) for p in rows]


@router.get("/subscription", response_model=dict)
def subscription(db: DbDep, pair: CurrentOrg) -> dict:
    _, org = pair
    sub = billing_service.active_subscription(db, org.id)
    plan = db.get(Plan, sub.plan_id) if sub else billing_service.get_plan(db, "free")
    credit = billing_service.ensure_credits(db, org.id, plan)
    return {
        "subscription": None
        if not sub
        else {
            "id": sub.id,
            "status": sub.status,
            "plan_code": plan.code if plan else None,
            "billing_interval": sub.billing_interval,
            "current_period_start": sub.current_period_start.isoformat() if sub.current_period_start else None,
            "current_period_end": sub.current_period_end.isoformat() if sub.current_period_end else None,
            "cancel_at_period_end": sub.cancel_at_period_end,
            "razorpay_subscription_id": sub.razorpay_subscription_id,
        },
        "plan": _plan_out(plan) if plan else None,
        "credits": {
            "granted": credit.granted,
            "consumed": credit.consumed,
            "available": credit.available,
            "period_start": credit.period_start.isoformat(),
            "period_end": credit.period_end.isoformat(),
            "unlimited": settings.UNLIMITED_CREDITS,
        },
        "payments_configured": settings.payments_configured,
        "gst_percent": settings.GST_PERCENT,
    }


@router.post("/checkout", response_model=CheckoutOut)
def checkout(payload: CheckoutIn, request: Request, db: DbDep, pair: CurrentOrg) -> CheckoutOut:
    membership, org = pair
    if membership.role not in ("owner", "admin"):
        raise AppError("Only owners/admins can manage billing.", code="forbidden", status_code=403)
    enforce_rate_limit(request, "checkout", 10, key=f"checkout:{org.id}")

    if not settings.payments_configured:
        raise AppError(
            "Payments are not configured yet. Add RAZORPAY_KEY_ID and RAZORPAY_KEY_SECRET "
            "to the backend .env to enable checkout (test mode).",
            code="payments_not_configured",
            status_code=400,
        )

    plan = billing_service.get_plan(db, payload.plan_code)
    if not plan or not plan.is_active:
        raise NotFound("Plan not found.")
    if plan.price_inr <= 0:
        raise AppError("This plan does not require payment.", code="free_plan")

    import razorpay

    client = razorpay.Client(auth=(settings.RAZORPAY_KEY_ID, settings.RAZORPAY_KEY_SECRET))
    amount_paise = int(Decimal(plan.price_inr) * 100)
    try:
        order = client.order.create(
            {
                "amount": amount_paise,
                "currency": "INR",
                "receipt": f"{org.id[:16]}-{secrets.token_hex(4)}",
                "notes": {"org_id": org.id, "plan_code": plan.code},
            }
        )
    except Exception as exc:  # noqa: BLE001 - surface gateway errors clearly
        raise AppError(
            f"Could not create the payment order: {exc}",
            code="gateway_error",
            status_code=502,
        ) from exc

    audit(
        db,
        action="billing.checkout_created",
        organization_id=org.id,
        actor_user_id=membership.user_id,
        target_type="plan",
        target_id=plan.code,
        metadata={"order_id": order.get("id"), "amount": amount_paise},
    )
    db.commit()

    total_inr = float(plan.price_inr)  # listed prices are GST-inclusive (e.g. Pro ₹4,599)
    return CheckoutOut(
        provider="razorpay",
        order_id=order.get("id"),
        amount_inr=round(total_inr, 2),
        currency="INR",
        key_id=settings.RAZORPAY_KEY_ID,
        message="Order created. Complete payment in the Razorpay checkout.",
    )


@router.post("/verify", response_model=dict)
def verify(payload: dict, request: Request, db: DbDep, pair: CurrentOrg) -> dict:
    """Server-side verification of a completed Razorpay payment (test or live).

    Signature = HMAC_SHA256(order_id + '|' + payment_id, key_secret).
    The subscription is only activated after this check succeeds.
    """
    membership, org = pair
    order_id = payload.get("order_id") or ""
    payment_id = payload.get("payment_id") or ""
    signature = payload.get("signature") or ""
    if not (order_id and payment_id and signature):
        raise AppError("Missing payment verification fields.")

    if not settings.RAZORPAY_KEY_SECRET:
        raise AppError("Payments are not configured.", code="payments_not_configured", status_code=400)

    expected = hmac.new(
        settings.RAZORPAY_KEY_SECRET.encode("utf-8"),
        f"{order_id}|{payment_id}".encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    if not hmac.compare_digest(expected, signature):
        audit(
            db,
            action="billing.verify_failed",
            organization_id=org.id,
            actor_user_id=membership.user_id,
            metadata={"order_id": order_id},
        )
        db.commit()
        raise AppError("Payment signature verification failed.", code="invalid_signature", status_code=400)

    # Extract the plan from the order notes via the gateway (never trust the client).
    import razorpay

    client = razorpay.Client(auth=(settings.RAZORPAY_KEY_ID, settings.RAZORPAY_KEY_SECRET))
    try:
        order = client.order.fetch(order_id)
    except Exception as exc:  # noqa: BLE001
        raise AppError(f"Could not fetch the order: {exc}", status_code=502) from exc

    notes = order.get("notes") or {}
    plan_code = notes.get("plan_code", "pro")
    if notes.get("org_id") != org.id:
        raise AppError("Order does not belong to this workspace.", code="forbidden", status_code=403)

    plan = billing_service.get_plan(db, plan_code)
    if not plan:
        raise NotFound("Plan not found.")

    sub = billing_service.grant_plan(db, org.id, plan.code)
    sub.razorpay_payment_id = payment_id
    sub.razorpay_subscription_id = None

    amount = Decimal(str(order.get("amount", 0))) / 100
    gst_percent = Decimal(str(plan.gst_percent))
    before_gst = (amount / (1 + gst_percent / 100)).quantize(Decimal("0.01"))
    gst_amount = (amount - before_gst).quantize(Decimal("0.01"))
    invoice = Invoice(
        organization_id=org.id,
        subscription_id=sub.id,
        invoice_number=f"INV-{_utcnow().strftime('%Y%m')}-{secrets.token_hex(3).upper()}",
        amount_before_gst=before_gst,
        gst_amount=gst_amount,
        total_amount=amount,
        status="paid",
        razorpay_payment_id=payment_id,
        issued_at=_utcnow(),
        paid_at=_utcnow(),
        notes=f"Plan: {plan.name}",
    )
    db.add(invoice)

    audit(
        db,
        action="billing.payment_verified",
        organization_id=org.id,
        actor_user_id=membership.user_id,
        target_type="plan",
        target_id=plan.code,
        metadata={"payment_id": payment_id, "order_id": order_id},
    )
    db.commit()

    return {
        "status": "active",
        "plan_code": plan.code,
        "invoice_number": invoice.invoice_number,
        "message": f"Payment verified. {plan.name} plan is now active.",
    }


@router.post("/webhook")
async def webhook(request: Request, db: DbDep) -> dict:
    """Razorpay webhook — signature-verified server side."""
    raw = await request.body()
    signature = request.headers.get("X-Razorpay-Signature", "")
    if settings.RAZORPAY_WEBHOOK_SECRET:
        expected = hmac.new(
            settings.RAZORPAY_WEBHOOK_SECRET.encode("utf-8"), raw, hashlib.sha256
        ).hexdigest()
        if not hmac.compare_digest(expected, signature):
            raise AppError("Invalid webhook signature.", status_code=400)
    else:
        raise AppError("Webhook secret not configured.", status_code=400)

    try:
        event = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise AppError("Invalid webhook payload.") from exc

    event_type = event.get("event", "")
    entity = (event.get("payload", {}).get("payment", {}) or {}).get("entity", {})
    payment_id = entity.get("id")
    order_id = entity.get("order_id")

    if event_type in ("payment.captured", "payment.authorized") and order_id:
        org_id = (entity.get("notes") or {}).get("org_id")
        plan_code = (entity.get("notes") or {}).get("plan_code")
        if org_id and plan_code:
            sub = billing_service.active_subscription(db, org_id)
            if not sub or sub.razorpay_payment_id != payment_id:
                plan = billing_service.get_plan(db, plan_code)
                if plan:
                    sub = billing_service.grant_plan(db, org_id, plan.code)
                    sub.razorpay_payment_id = payment_id
                    db.commit()
    return {"status": "processed", "event": event_type}


@router.post("/cancel", response_model=dict)
def cancel(payload: dict, db: DbDep, pair: CurrentOrg) -> dict:
    membership, org = pair
    if membership.role not in ("owner", "admin"):
        raise AppError("Only owners/admins can manage billing.", code="forbidden", status_code=403)
    sub = billing_service.active_subscription(db, org.id)
    if not sub:
        raise AppError("No active subscription to cancel.", code="no_subscription")
    at_period_end = bool(payload.get("at_period_end", True))
    if at_period_end:
        sub.cancel_at_period_end = True
        sub.canceled_at = _utcnow()
        message = "Your subscription will cancel at the end of the current period."
    else:
        sub.status = "canceled"
        sub.canceled_at = _utcnow()
        # Revert to the free plan allowance immediately.
        free = billing_service.get_plan(db, "free")
        if free:
            billing_service.grant_plan(db, org.id, "free")
            sub = db.get(Subscription, sub.id)
            sub.status = "canceled"
        message = "Your subscription has been canceled."
    audit(
        db,
        action="billing.subscription_canceled",
        organization_id=org.id,
        actor_user_id=membership.user_id,
        metadata={"at_period_end": at_period_end},
    )
    db.commit()
    return {"status": sub.status, "message": message}


@router.get("/invoices", response_model=list[dict])
def invoices(db: DbDep, pair: CurrentOrg) -> list[dict]:
    _, org = pair
    rows = db.execute(
        select(Invoice)
        .where(Invoice.organization_id == org.id)
        .order_by(Invoice.created_at.desc())
        .limit(50)
    ).scalars().all()
    return [
        {
            "id": i.id,
            "invoice_number": i.invoice_number,
            "amount_before_gst": float(i.amount_before_gst),
            "gst_amount": float(i.gst_amount),
            "total_amount": float(i.total_amount),
            "currency": i.currency,
            "status": i.status,
            "issued_at": i.issued_at.isoformat() if i.issued_at else None,
            "paid_at": i.paid_at.isoformat() if i.paid_at else None,
            "notes": i.notes,
        }
        for i in rows
    ]


@router.get("/usage", response_model=UsageOut)
def usage(db: DbDep, pair: CurrentOrg) -> UsageOut:
    _, org = pair
    sub = billing_service.active_subscription(db, org.id)
    plan = db.get(Plan, sub.plan_id) if sub else billing_service.get_plan(db, "free")
    credit = billing_service.ensure_credits(db, org.id, plan)

    start, end = billing_service.current_period()
    jobs = db.execute(
        select(func.count(ProcessingJob.id)).where(
            ProcessingJob.organization_id == org.id,
            func.date(ProcessingJob.created_at) >= start.isoformat(),
        )
    ).scalar_one()
    records = db.execute(
        select(func.coalesce(func.sum(ProcessingJob.processed_records), 0)).where(
            ProcessingJob.organization_id == org.id,
            func.date(ProcessingJob.created_at) >= start.isoformat(),
        )
    ).scalar_one()

    return UsageOut(
        plan_code=plan.code if plan else "free",
        granted=credit.granted,
        consumed=credit.consumed,
        available=credit.available,
        period_start=credit.period_start.isoformat(),
        period_end=credit.period_end.isoformat(),
        jobs_this_month=int(jobs),
        records_this_month=int(records),
        unlimited=settings.UNLIMITED_CREDITS,
    )
