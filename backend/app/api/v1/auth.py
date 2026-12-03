"""Authentication endpoints: register, login, refresh, logout, me."""
from __future__ import annotations

import json
import re

from fastapi import APIRouter, Depends, Request
from sqlalchemy import func, select

from app.core.config import settings
from app.core.deps import CurrentOrg, CurrentUser, DbDep, audit, client_ip, enforce_rate_limit
from app.core.errors import Conflict, Unauthorized
from app.core.security import (
    create_access_token,
    create_refresh_token,
    hash_password,
    new_jti,
    verify_password,
)
from app.models import Membership, Organization, Plan, User
from app.schemas.auth import (
    CreditsBrief,
    LoginIn,
    MeOut,
    OrganizationOut,
    RefreshIn,
    RegisterIn,
    SubscriptionBrief,
    TokenOut,
    UserOut,
)
from app.schemas.common import MessageOut
from app.services import billing as billing_service

router = APIRouter(prefix="/auth", tags=["Authentication"])


def _slugify(text: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:40] or "workspace"
    return slug


def _unique_slug(db, base: str) -> str:
    slug = base
    n = 1
    while db.execute(select(Organization).where(Organization.slug == slug)).scalar_one_or_none():
        n += 1
        slug = f"{base}-{n}"
    return slug


def _issue_tokens(user: User, membership: Membership) -> tuple[TokenOut, str]:
    jti = new_jti()
    access = create_access_token(
        user_id=user.id, organization_id=membership.organization_id, role=membership.role
    )
    refresh = create_refresh_token(user_id=user.id, jti=jti)
    return (
        TokenOut(
            access_token=access,
            refresh_token=refresh,
            expires_in=settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60,
        ),
        jti,
    )


@router.post("/register", response_model=TokenOut, status_code=201)
def register(payload: RegisterIn, request: Request, db: DbDep) -> TokenOut:
    enforce_rate_limit(request, "auth", settings.RATE_LIMIT_AUTH_PER_MINUTE)

    email = payload.email.lower().strip()
    if db.execute(select(User).where(User.email == email)).scalar_one_or_none():
        raise Conflict("An account with this email already exists.")

    billing_service.seed_plans(db)

    user = User(
        email=email,
        password_hash=hash_password(payload.password),
        full_name=payload.full_name.strip(),
        email_verified_at=None,
    )
    # Platform admin if the email is allowlisted (e.g. Vinutnaik60@gmail.com).
    from app.services.admin import admin_emails

    if email in admin_emails():
        user.is_admin = True
    db.add(user)
    db.flush()

    org_name = (payload.organization_name or f"{payload.full_name.split()[0]}'s Workspace").strip()
    org = Organization(
        name=org_name,
        slug=_unique_slug(db, _slugify(org_name)),
        billing_email=email,
    )
    db.add(org)
    db.flush()

    membership = Membership(user_id=user.id, organization_id=org.id, role="owner")
    db.add(membership)
    db.flush()

    # Every new workspace starts on the Free plan with its monthly credits.
    free_plan = billing_service.get_plan(db, "free")
    if free_plan:
        billing_service.grant_plan(db, org.id, "free")

    tokens, jti = _issue_tokens(user, membership)
    user.refresh_token_jti = jti
    user.last_login_at = billing_service.utcnow()
    audit(
        db,
        action="auth.register",
        organization_id=org.id,
        actor_user_id=user.id,
        target_type="user",
        target_id=user.id,
        ip_address=client_ip(request),
        user_agent=request.headers.get("user-agent"),
    )
    db.commit()
    return tokens


@router.post("/login", response_model=TokenOut)
def login(payload: LoginIn, request: Request, db: DbDep) -> TokenOut:
    enforce_rate_limit(request, "auth", settings.RATE_LIMIT_AUTH_PER_MINUTE)

    email = payload.email.lower().strip()
    user = db.execute(select(User).where(User.email == email)).scalar_one_or_none()
    if not user or not verify_password(payload.password, user.password_hash):
        audit(
            db,
            action="auth.login_failed",
            metadata={"email": email},
            ip_address=client_ip(request),
        )
        db.commit()
        raise Unauthorized("Invalid email or password.")
    if not user.is_active:
        raise Unauthorized("This account has been deactivated.")

    membership = db.execute(
        select(Membership)
        .where(Membership.user_id == user.id, Membership.status == "active")
        .order_by(Membership.created_at.asc())
    ).scalars().first()
    if not membership:
        raise Unauthorized("No active workspace found for this account.")

    tokens, jti = _issue_tokens(user, membership)
    user.refresh_token_jti = jti
    user.last_login_at = billing_service.utcnow()
    audit(
        db,
        action="auth.login",
        organization_id=membership.organization_id,
        actor_user_id=user.id,
        ip_address=client_ip(request),
        user_agent=request.headers.get("user-agent"),
    )
    db.commit()
    return tokens


@router.post("/refresh", response_model=TokenOut)
def refresh(payload: RefreshIn, db: DbDep) -> TokenOut:
    from app.core.security import decode_token

    data = decode_token(payload.refresh_token)
    if not data or data.get("type") != "refresh":
        raise Unauthorized("Invalid refresh token.")
    user = db.get(User, data.get("sub", ""))
    if not user or not user.is_active:
        raise Unauthorized("User not found or inactive.")
    if user.refresh_token_jti != data.get("jti"):
        raise Unauthorized("Refresh token has been revoked. Please log in again.")

    membership = db.execute(
        select(Membership)
        .where(Membership.user_id == user.id, Membership.status == "active")
        .order_by(Membership.created_at.asc())
    ).scalars().first()
    if not membership:
        raise Unauthorized("No active workspace found.")

    tokens, jti = _issue_tokens(user, membership)
    user.refresh_token_jti = jti
    db.commit()
    return tokens


@router.post("/logout", response_model=MessageOut)
def logout(payload: RefreshIn, db: DbDep) -> MessageOut:
    from app.core.security import decode_token

    data = decode_token(payload.refresh_token)
    if data and data.get("type") == "refresh":
        user = db.get(User, data.get("sub", ""))
        if user and user.refresh_token_jti == data.get("jti"):
            user.refresh_token_jti = None
            db.commit()
    return MessageOut(message="Logged out.")


@router.get("/me", response_model=MeOut)
def me(db: DbDep, user: CurrentUser, pair: CurrentOrg) -> MeOut:
    membership, org = pair
    sub = billing_service.active_subscription(db, org.id)
    plan = db.get(Plan, sub.plan_id) if sub else None
    if not plan:
        plan = billing_service.get_plan(db, "free")
    credit = billing_service.ensure_credits(db, org.id, plan)

    subscription = None
    if sub and plan:
        subscription = SubscriptionBrief(
            plan_code=plan.code,
            plan_name=plan.name,
            status=sub.status,
            current_period_end=sub.current_period_end,
            cancel_at_period_end=sub.cancel_at_period_end,
        )

    return MeOut(
        user=UserOut.model_validate(user),
        organization=OrganizationOut.model_validate(org),
        role=membership.role,
        subscription=subscription,
        credits=CreditsBrief(
            granted=credit.granted,
            consumed=credit.consumed,
            available=credit.available,
            period_start=credit.period_start,
            unlimited=settings.UNLIMITED_CREDITS,
        ),
        payments_configured=settings.payments_configured,
    )
