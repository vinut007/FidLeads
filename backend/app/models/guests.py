"""Guest login: admin-issued one-time access codes.

A GuestCode lets a guest open a temporary session without a password:

- `code` is a short random credential the admin shares out-of-band.
- `expires_at` ends both redemption AND the guest's access.
- Credit plan for the guest's own workspace: a `plan_code` (free/pro/...),
  a fixed `credits` grant, or `unlimited_credits`.
- One-time: `used_at`/`used_by` record the single redemption; a redeemed
  code can never be used again (and redeeming it again returns 409).
"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TimestampMixin, new_id

# Unambiguous alphabet for human-shared codes (no 0/O, 1/I/L).
CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"


class GuestCode(Base, TimestampMixin):
    __tablename__ = "guest_codes"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    code: Mapped[str] = mapped_column(String(32), unique=True, index=True, nullable=False)
    label: Mapped[str | None] = mapped_column(String(255), nullable=True)
    created_by: Mapped[str | None] = mapped_column(String(36), ForeignKey("users.id"), nullable=True)

    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)

    # Credit plan for the guest's personal workspace. Exactly one of:
    # plan_code (e.g. "free"/"pro"), custom credits, or unlimited.
    plan_code: Mapped[str | None] = mapped_column(String(32), nullable=True)
    credits: Mapped[int | None] = mapped_column(Integer, nullable=True)
    unlimited_credits: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

    # One-time redemption markers.
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    used_by: Mapped[str | None] = mapped_column(String(36), ForeignKey("users.id"), nullable=True)
