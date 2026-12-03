"""Platform-admin helpers. Admin != organization role (owner/admin/member).

A user is a platform admin when any is true:
  - users.is_admin is set
  - users.is_superuser is set (existing flag)
  - their email is in settings.ADMIN_EMAILS (comma list; default Vinutnaik60@gmail.com)

All admin APIs must enforce this server-side via `require_admin`, not just
hide UI in the frontend.
"""
from __future__ import annotations

from typing import Annotated

from fastapi import Depends

from app.core.config import settings
from app.core.deps import CurrentUser
from app.core.errors import Forbidden
from app.models import User


def admin_emails() -> set[str]:
    return {e.strip().lower() for e in (settings.ADMIN_EMAILS or "").split(",") if e.strip()}


def is_admin_user(user: User) -> bool:
    if user.is_admin or getattr(user, "is_superuser", False):
        return True
    return (user.email or "").strip().lower() in admin_emails()


def require_admin(user: CurrentUser) -> User:
    if not is_admin_user(user):
        raise Forbidden("Admin access required.")
    return user


AdminUser = Annotated[User, Depends(require_admin)]


# What a platform admin can do here (shown in the admin UI + returned by API).
ADMIN_PERMISSIONS: list[dict[str, str]] = [
    {"key": "admin.stats.read", "label": "View login & presence stats", "detail": "total users, logged-in today, currently online, login counts"},
    {"key": "admin.users.read", "label": "View all users", "detail": "email, name, plan, role, status, last login, last IP, last seen"},
    {"key": "admin.users.suspend", "label": "Suspend / activate users", "detail": "toggle users.is_active"},
    {"key": "admin.users.plan", "label": "Change a user's plan", "detail": "move a workspace to any plan (free/starter/pro/business/enterprise)"},
    {"key": "admin.users.admin", "label": "Grant / revoke admin", "detail": "toggle users.is_admin"},
    {"key": "admin.events.manage", "label": "Manage daily-news & events", "detail": "create / edit / delete events, upload image/video/audio, publish"},
]


def seed_admin(db) -> None:
    """Ensure allowlisted admin emails are flagged admin (idempotent)."""
    from sqlalchemy import select

    for email in admin_emails():
        user = db.execute(select(User).where(User.email == email)).scalar_one_or_none()
        if user and not user.is_admin:
            user.is_admin = True
    db.commit()
