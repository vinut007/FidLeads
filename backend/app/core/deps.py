"""Shared FastAPI dependencies: auth, tenancy, roles, rate limiting."""
from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Annotated, Callable

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.core.config import settings
from app.core.database import get_db
from app.core.errors import Forbidden, RateLimited, Unauthorized
from app.core.rate_limit import rate_limiter
from app.core.security import decode_token
from app.models import Membership, Organization, User
from sqlalchemy import select
from sqlalchemy.orm import Session

bearer_scheme = HTTPBearer(auto_error=False)

DbDep = Annotated[Session, Depends(get_db)]


def get_current_user(
    db: DbDep,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer_scheme)],
) -> User:
    if credentials is None:
        raise Unauthorized("Missing authentication token.")
    payload = decode_token(credentials.credentials)
    if not payload or payload.get("type") != "access":
        raise Unauthorized("Invalid or expired token.")
    user = db.get(User, payload.get("sub", ""))
    if not user or not user.is_active:
        raise Unauthorized("User not found or inactive.")
    # Guest sessions end at the admin-set expiry.
    if user.expires_at is not None:
        expires = user.expires_at
        if expires.tzinfo is None:  # sqlite stores naive
            expires = expires.replace(tzinfo=timezone.utc)
        if expires < datetime.now(timezone.utc):
            raise Unauthorized("This guest access has expired.")
    user._token_org_id = payload.get("org")  # active org from the token

    # Best-effort presence for admin analytics. Throttled (≥60s) so we don't
    # write on every request; failures never block authentication.
    try:
        now = datetime.now(timezone.utc)
        last = user.last_seen_at
        if last is not None and last.tzinfo is None:  # sqlite stores naive
            last = last.replace(tzinfo=timezone.utc)
        if last is None or (now - last).total_seconds() > 60:
            user.last_seen_at = now
            db.commit()
    except Exception:  # noqa: BLE001 - presence is non-critical
        db.rollback()

    return user


def get_current_membership(
    db: DbDep, user: Annotated[User, Depends(get_current_user)]
) -> tuple[Membership, Organization]:
    """Resolve the active organization from the access token."""
    token_org = getattr(user, "_token_org_id", None)
    stmt = select(Membership).where(
        Membership.user_id == user.id, Membership.status == "active"
    )
    if token_org:
        stmt = stmt.where(Membership.organization_id == token_org)
    membership = db.execute(stmt.order_by(Membership.created_at.asc())).scalars().first()
    if not membership:
        raise Forbidden("You are not a member of any organization.")
    org = db.get(Organization, membership.organization_id)
    if not org:
        raise Forbidden("Organization not found.")
    return membership, org


CurrentUser = Annotated[User, Depends(get_current_user)]
CurrentOrg = Annotated[tuple[Membership, Organization], Depends(get_current_membership)]


def require_role(*roles: str) -> Callable:
    def _dep(membership_pair: CurrentOrg) -> tuple[Membership, Organization]:
        membership, org = membership_pair
        if membership.role not in roles:
            raise Forbidden(f"This action requires one of: {', '.join(roles)}.")
        return membership, org

    return _dep


def client_ip(request: Request) -> str:
    # Prefer Cloudflare's verified real-client header: a direct caller can't
    # spoof it, unlike the first X-Forwarded-For entry. Fall back to XFF, then
    # the socket peer. (My CF worker forwards both.)
    cf = request.headers.get("cf-connecting-ip")
    if cf and cf.strip():
        return cf.strip()
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


def enforce_rate_limit(request: Request, bucket: str, limit: int, key: str | None = None) -> None:
    ident = key or f"{bucket}:{client_ip(request)}"
    remaining = rate_limiter.hit(ident, limit=limit, window_seconds=60)
    if remaining < 0:
        raise RateLimited("Too many requests. Please slow down and retry in a minute.")


def audit(
    db: Session,
    *,
    action: str,
    organization_id: str | None = None,
    actor_user_id: str | None = None,
    target_type: str | None = None,
    target_id: str | None = None,
    metadata: dict | None = None,
    ip_address: str | None = None,
    user_agent: str | None = None,
) -> None:
    from app.models import AuditLog

    db.add(
        AuditLog(
            action=action,
            organization_id=organization_id,
            actor_user_id=actor_user_id,
            target_type=target_type,
            target_id=target_id,
            metadata_json=json.dumps(metadata or {}, default=str),
            ip_address=ip_address,
            user_agent=user_agent,
        )
    )


def upload_limit_bytes() -> int:
    return settings.MAX_UPLOAD_MB * 1024 * 1024
