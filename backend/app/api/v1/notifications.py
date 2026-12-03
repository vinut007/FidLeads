"""Notification endpoints."""
from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter
from sqlalchemy import func, select

from app.core.deps import CurrentUser, DbDep
from app.core.errors import NotFound
from app.models import Notification
from app.schemas.common import MessageOut, NotificationOut

router = APIRouter(prefix="/notifications", tags=["Notifications"])


@router.get("", response_model=list[NotificationOut])
def list_notifications(
    db: DbDep, user: CurrentUser, limit: int = 20
) -> list[NotificationOut]:
    rows = db.execute(
        select(Notification)
        .where(Notification.user_id == user.id)
        .order_by(Notification.is_read.asc(), Notification.created_at.desc())
        .limit(limit)
    ).scalars().all()
    return [NotificationOut.model_validate(r) for r in rows]


@router.get("/unread-count")
def unread_count(db: DbDep, user: CurrentUser) -> dict:
    count = db.execute(
        select(func.count(Notification.id)).where(
            Notification.user_id == user.id, Notification.is_read.is_(False)
        )
    ).scalar_one()
    return {"count": count}


@router.post("/{notification_id}/read", response_model=MessageOut)
def mark_read(notification_id: str, db: DbDep, user: CurrentUser) -> MessageOut:
    note = db.get(Notification, notification_id)
    if not note or note.user_id != user.id:
        raise NotFound("Notification not found.")
    note.is_read = True
    note.read_at = datetime.now(timezone.utc)
    db.commit()
    return MessageOut(message="Marked as read.")


@router.post("/read-all", response_model=MessageOut)
def mark_all_read(db: DbDep, user: CurrentUser) -> MessageOut:
    db.execute(
        Notification.__table__.update()
        .where(Notification.user_id == user.id, Notification.is_read.is_(False))
        .values(is_read=True, read_at=datetime.now(timezone.utc))
    )
    db.commit()
    return MessageOut(message="All notifications marked as read.")
