"""Platform-admin API (`/Vinut`). Server-side enforced via require_admin.

Everything here exposes sensitive data (emails, IPs, plans) or mutates users /
events, so it is NOT reachable by ordinary users — `require_admin` checks
users.is_admin OR users.is_superuser OR email in ADMIN_EMAILS.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone

from fastapi import APIRouter
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.core.deps import DbDep
from app.core.errors import AppError, Conflict, NotFound
from app.models import AuditLog, Event, GuestCode, Membership, Organization, Plan, Subscription, User
from app.services.admin import ADMIN_PERMISSIONS, AdminUser, admin_emails
from app.services.billing import ensure_credits

router = APIRouter(prefix="/admin", tags=["Admin"])

ONLINE_WINDOW_SECONDS = 300  # "currently online" = active within last 5 minutes


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _aware(dt: datetime | None) -> datetime | None:
    if dt is not None and dt.tzinfo is None:  # sqlite stores naive
        return dt.replace(tzinfo=timezone.utc)
    return dt


def _start_of_today() -> datetime:
    n = _utcnow()
    return n.replace(hour=0, minute=0, second=0, microsecond=0)


# --------------------------------------------------------------------------
# Stats
# --------------------------------------------------------------------------
@router.get("/stats")
def admin_stats(_: AdminUser, db: DbDep) -> dict:
    today = _start_of_today()
    online_cutoff = _utcnow().timestamp() - ONLINE_WINDOW_SECONDS

    total_users = db.execute(select(func.count()).select_from(User)).scalar_one()
    total_logins = db.execute(
        select(func.count()).select_from(AuditLog).where(AuditLog.action == "auth.login")
    ).scalar_one()
    failed_logins = db.execute(
        select(func.count()).select_from(AuditLog).where(AuditLog.action == "auth.login_failed")
    ).scalar_one()
    # distinct users who logged in today
    logged_in_today = db.execute(
        select(func.count(func.distinct(AuditLog.actor_user_id)))
        .select_from(AuditLog)
        .where(AuditLog.action == "auth.login", AuditLog.created_at >= today)
    ).scalar_one()
    # logins event count today
    logins_today = db.execute(
        select(func.count()).select_from(AuditLog)
        .where(AuditLog.action == "auth.login", AuditLog.created_at >= today)
    ).scalar_one()

    # currently online: last_seen_at within the window (best-effort presence)
    users_last_seen = db.execute(select(User.last_seen_at)).scalars().all()
    currently_online = sum(
        1 for dt in users_last_seen
        if (aware := _aware(dt)) is not None and aware.timestamp() >= online_cutoff
    )

    return {
        "total_users": total_users,
        "logged_in_today": logged_in_today,   # distinct users with a login today
        "logins_today": logins_today,         # login events today
        "currently_online": currently_online, # best-effort, active ≤5 min
        "total_logins": total_logins,
        "failed_logins": failed_logins,
        "online_window_seconds": ONLINE_WINDOW_SECONDS,
        "generated_at": _utcnow().isoformat(),
    }


@router.get("/system-health")
def admin_system_health(_: AdminUser, db: DbDep) -> dict:
    """Storage / CPU / RAM / database health for the admin System page."""
    from app.services.system_health import snapshot

    return snapshot(db)


@router.get("/permissions")
def admin_permissions(_: AdminUser) -> dict:
    return {"permissions": ADMIN_PERMISSIONS}


# --------------------------------------------------------------------------
# Users
# --------------------------------------------------------------------------
def _user_org(db: Session, user_id: str) -> Organization | None:
    m = db.execute(
        select(Membership).where(Membership.user_id == user_id, Membership.status == "active")
        .order_by(Membership.created_at.asc())
    ).scalars().first()
    return db.get(Organization, m.organization_id) if m else None


def _user_role(db: Session, user_id: str) -> str | None:
    m = db.execute(
        select(Membership).where(Membership.user_id == user_id, Membership.status == "active")
        .order_by(Membership.created_at.asc())
    ).scalars().first()
    return m.role if m else None


def _plan_for_org(db: Session, org_id: str | None) -> tuple[str | None, str | None, str | None]:
    if not org_id:
        return None, None, None
    sub = db.execute(
        select(Subscription).where(Subscription.organization_id == org_id)
        .order_by(Subscription.created_at.desc())
    ).scalars().first()
    if not sub:
        return None, None, None
    plan = db.get(Plan, sub.plan_id)
    return (plan.code if plan else None, plan.name if plan else None, sub.status)


def _serialize_user(db: Session, user: User, online_cutoff: float) -> dict:
    org = _user_org(db, user.id)
    plan_code, plan_name, sub_status = _plan_for_org(db, org.id if org else None)

    login_count = db.execute(
        select(func.count()).select_from(AuditLog)
        .where(AuditLog.action == "auth.login", AuditLog.actor_user_id == user.id)
    ).scalar_one()

    last_ip = db.execute(
        select(AuditLog.ip_address).where(AuditLog.action == "auth.login", AuditLog.actor_user_id == user.id)
        .order_by(AuditLog.created_at.desc()).limit(1)
    ).scalar_one_or_none()

    credits_available = None
    if org:
        try:
            credits_available = ensure_credits(db, org.id).available
        except Exception:  # noqa: BLE001
            credits_available = None

    last_seen = _aware(user.last_seen_at)
    return {
        "id": user.id,
        "email": user.email,
        "full_name": user.full_name,
        "is_active": user.is_active,
        "is_admin": bool(user.is_admin or user.is_superuser or (user.email or "").strip().lower() in admin_emails()),
        "is_superuser": user.is_superuser,
        "role": _user_role(db, user.id),
        "organization_id": org.id if org else None,
        "organization_name": org.name if org else None,
        "plan_code": plan_code,
        "plan_name": plan_name,
        "subscription_status": sub_status,
        "credits_available": credits_available,
        "created_at": _aware(user.created_at).isoformat() if _aware(user.created_at) else None,
        "last_login_at": _aware(user.last_login_at).isoformat() if _aware(user.last_login_at) else None,
        "last_login_location": user.last_login_location,
        "last_seen_at": last_seen.isoformat() if last_seen else None,
        "online": last_seen is not None and last_seen.timestamp() >= online_cutoff,
        "last_ip": last_ip,
        "login_count": login_count,
    }


@router.get("/users")
def admin_users(_: AdminUser, db: DbDep, search: str | None = None, limit: int = 200) -> dict:
    online_cutoff = _utcnow().timestamp() - ONLINE_WINDOW_SECONDS
    stmt = select(User).order_by(User.created_at.desc())
    if search:
        like = f"%{search.strip().lower()}%"
        stmt = stmt.where(or_(func.lower(User.email).like(like), func.lower(User.full_name).like(like)))
    users = db.execute(stmt.limit(min(limit, 1000))).scalars().all()
    return {"items": [_serialize_user(db, u, online_cutoff) for u in users], "total": len(users)}


@router.get("/plans")
def admin_plans(_: AdminUser, db: DbDep) -> dict:
    plans = db.execute(select(Plan).order_by(Plan.sort_order.asc())).scalars().all()
    return {"items": [
        {"id": p.id, "code": p.code, "name": p.name, "monthly_credits": p.monthly_credits, "is_active": p.is_active}
        for p in plans
    ]}


class UserPatch(BaseModel):
    is_active: bool | None = None
    is_admin: bool | None = None
    plan_code: str | None = None


@router.patch("/users/{user_id}")
def admin_patch_user(user_id: str, payload: UserPatch, admin: AdminUser, db: DbDep) -> dict:
    user = db.get(User, user_id)
    if not user:
        raise NotFound("User not found.")

    if payload.is_active is not None:
        if user.id == admin.id and payload.is_active is False:
            raise AppError("You can't suspend your own admin account.", status_code=400)
        user.is_active = payload.is_active

    if payload.is_admin is not None:
        if user.id == admin.id and payload.is_admin is False:
            raise AppError("You can't remove your own admin access.", status_code=400)
        user.is_admin = payload.is_admin

    if payload.plan_code is not None:
        org = _user_org(db, user.id)
        if not org:
            raise AppError("User has no workspace to set a plan on.", status_code=400)
        # Validate the plan exists, then grant_plan: sets plan + tops up the
        # current-period credit bucket to the plan's monthly allowance. (A bare
        # plan_id change does NOT raise `available` — that was the bug.)
        if not db.execute(select(Plan).where(Plan.code == payload.plan_code)).scalar_one_or_none():
            raise NotFound(f"Unknown plan '{payload.plan_code}'.")
        from app.services import billing as billing_service

        billing_service.grant_plan(db, org.id, payload.plan_code)

    db.commit()
    db.refresh(user)
    online_cutoff = _utcnow().timestamp() - ONLINE_WINDOW_SECONDS
    return _serialize_user(db, user, online_cutoff)


# --------------------------------------------------------------------------
# Events / daily-news management
# --------------------------------------------------------------------------
def serialize_event(db: Session, e: Event) -> dict:
    media_url = e.media_url
    if not media_url and e.media_storage_key:
        media_url = f"/api/v1/events/{e.id}/media"
    return {
        "id": e.id,
        "title": e.title,
        "body": e.body,
        "kind": e.kind,
        "media_kind": e.media_kind,
        "media_url": media_url,
        "media_filename": e.media_filename,
        "media_content_type": e.media_content_type,
        "has_upload": bool(e.media_storage_key),
        "bg_color": e.bg_color,
        "bg_media": bool(e.bg_media),
        "is_published": e.is_published,
        "pinned": e.pinned,
        "published_at": _aware(e.published_at).isoformat() if _aware(e.published_at) else None,
        "created_at": _aware(e.created_at).isoformat() if _aware(e.created_at) else None,
    }


class EventPatch(BaseModel):
    title: str | None = Field(default=None, max_length=255)
    body: str | None = None
    kind: str | None = None
    media_url: str | None = None
    media_kind: str | None = None
    is_published: bool | None = None
    pinned: bool | None = None
    bg_color: str | None = Field(default=None, max_length=160)
    bg_media: bool | None = None


@router.get("/events")
def admin_list_events(_: AdminUser, db: DbDep) -> dict:
    events = db.execute(select(Event).order_by(Event.pinned.desc(), Event.created_at.desc())).scalars().all()
    return {"items": [serialize_event(db, e) for e in events]}


@router.patch("/events/{event_id}")
def admin_patch_event(event_id: str, payload: EventPatch, _: AdminUser, db: DbDep) -> dict:
    e = db.get(Event, event_id)
    if not e:
        raise NotFound("Event not found.")
    for field in ("title", "body", "kind", "media_url", "media_kind", "is_published", "pinned", "bg_color", "bg_media"):
        val = getattr(payload, field)
        if val is not None or field in payload.model_fields_set:
            if field == "bg_color":
                from app.api.v1.events import _safe_bg_color

                val = _safe_bg_color(val)
            setattr(e, field, val)
    db.commit()
    db.refresh(e)
    return serialize_event(db, e)


# --------------------------------------------------------------------------
# Guest login: admin-issued one-time access codes
# --------------------------------------------------------------------------
GUEST_UNLIMITED_CREDITS = 1_000_000_000
_GUEST_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"


def _gen_guest_code(db: Session) -> str:
    import secrets as _secrets

    for _ in range(50):
        code = "".join(_secrets.choice(_GUEST_ALPHABET) for _ in range(8))
        if not db.execute(select(GuestCode).where(GuestCode.code == code)).scalar_one_or_none():
            return code
    raise AppError("Could not allocate a unique guest code; retry.", status_code=500)


def serialize_guest_code(c: GuestCode) -> dict:
    return {
        "id": c.id,
        "code": c.code,
        "label": c.label,
        "expires_at": c.expires_at.isoformat() if c.expires_at else None,
        "is_active": bool(c.is_active),
        "plan_code": c.plan_code,
        "credits": c.credits,
        "unlimited_credits": bool(c.unlimited_credits),
        "used_at": c.used_at.isoformat() if c.used_at else None,
        "used_by": c.used_by,
        "created_at": c.created_at.isoformat() if c.created_at else None,
    }


class GuestCodeCreate(BaseModel):
    label: str | None = Field(default=None, max_length=255)
    expires_at: str  # ISO-8601; admin must set an expiry
    code: str | None = Field(default=None, max_length=32)  # custom or auto-generated
    is_active: bool = True
    plan_code: str | None = None       # e.g. "free"/"pro" — OR custom credits OR unlimited
    credits: int | None = Field(default=None, ge=0)
    unlimited_credits: bool = False


@router.get("/guest-codes")
def admin_list_guest_codes(_: AdminUser, db: DbDep) -> dict:
    codes = db.execute(select(GuestCode).order_by(GuestCode.created_at.desc())).scalars().all()
    return {"items": [serialize_guest_code(c) for c in codes], "total": len(codes)}


@router.post("/guest-codes", status_code=201)
def admin_create_guest_code(payload: GuestCodeCreate, admin: AdminUser, db: DbDep) -> dict:
    from datetime import datetime as _dt, timezone as _tz

    try:
        expires = _dt.fromisoformat(payload.expires_at.replace("Z", "+00:00"))
    except ValueError:
        raise AppError("Invalid expires_at; use ISO-8601.", status_code=400)
    if expires.tzinfo is None:
        expires = expires.replace(tzinfo=_tz.utc)
    if expires <= _dt.now(_tz.utc):
        raise AppError("expires_at must be in the future.", status_code=400)

    code_value = (payload.code or "").strip().upper().replace(" ", "") or _gen_guest_code(db)
    if db.execute(select(GuestCode).where(GuestCode.code == code_value)).scalar_one_or_none():
        raise Conflict("A guest code with that value already exists.")

    # A guest workspace can have a subscription plan OR custom credits OR
    # unlimited — not several. Prefer unlimited, then plan, then credits.
    plan_code = payload.plan_code or None
    credits = payload.credits
    if payload.unlimited_credits:
        plan_code = None
        credits = None
    elif plan_code:
        credits = None

    c = GuestCode(
        code=code_value,
        label=(payload.label or "").strip() or None,
        created_by=admin.id,
        expires_at=expires,
        is_active=bool(payload.is_active),
        plan_code=plan_code,
        credits=credits,
        unlimited_credits=bool(payload.unlimited_credits),
    )
    db.add(c)
    db.commit()
    db.refresh(c)
    return serialize_guest_code(c)


@router.delete("/guest-codes/{code_id}")
def admin_revoke_guest_code(code_id: str, _: AdminUser, db: DbDep) -> dict:
    c = db.get(GuestCode, code_id)
    if not c:
        raise NotFound("Guest code not found.")
    c.is_active = False
    db.commit()
    return {"revoked": True, "id": code_id}


@router.delete("/events/{event_id}")
def admin_delete_event(event_id: str, _: AdminUser, db: DbDep) -> dict:
    e = db.get(Event, event_id)
    if not e:
        raise NotFound("Event not found.")
    db.delete(e)
    db.commit()
    return {"deleted": True, "id": event_id}
