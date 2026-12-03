"""Daily-news / events feed.

Public (logged-in): GET /events -> published events (pinned first, newest).
Media served via GET /events/{id}/media (uploads live in object storage;
external `media_url` links are passed through as-is).

Admin upload: POST /admin/events (multipart). Requires admin (see admin.py).
"""
from __future__ import annotations

import os
import re
import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, File, Form, UploadFile
from fastapi.responses import FileResponse
from sqlalchemy import select

from app.core.config import settings
from app.core.deps import CurrentUser, DbDep
from app.core.errors import AppError, NotFound
from app.core.object_store import ensure_local, get_store
from app.models import Event
from app.services.admin import AdminUser

events_public = APIRouter(prefix="/events", tags=["Events"])
events_admin = APIRouter(tags=["Admin Events"])

_MAX_MEDIA_BYTES = 95 * 1024 * 1024  # stay under platform body limits

# Admin-supplied card background: only plain color functions / gradients are
# allowed — never url() (would fetch an external resource from the browser),
# never ";" (would smuggle extra declarations).
_BG_SAFE = re.compile(
    r"^(?:#[0-9a-fA-F]{3,8}|(?:rgb|rgba|hsl|hsla)\([0-9.,%\s/-]+\)"
    r"|linear-gradient\((?:to [a-z ]+|(?:\d+deg)),?(?:\s*(?:#[0-9a-fA-F]{3,8}|(?:rgb|rgba|hsl|hsla)\([0-9.,%\s/-]+\)|[a-z]+)\s*\d{1,3}%,?)+\))$"
)


def _safe_bg_color(value: str | None) -> str | None:
    if not value:
        return None
    v = value.strip()[:160]
    return v if _BG_SAFE.match(v) else None


def _media_kind(content_type: str | None, filename: str | None) -> str | None:
    ct = (content_type or "").lower()
    if ct.startswith("image/"):
        return "image"
    if ct.startswith("video/"):
        return "video"
    if ct.startswith("audio/"):
        return "audio"
    ext = (os.path.splitext(filename or "")[1] or "").lower()
    if ext in (".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".avif"):
        return "image"
    if ext in (".mp4", ".webm", ".mov", ".mkv", ".avi"):
        return "video"
    if ext in (".mp3", ".wav", ".ogg", ".m4a", ".flac", ".aac"):
        return "audio"
    return None


def _safe_name(name: str | None) -> str:
    name = os.path.basename(name or "media")
    name = re.sub(r"[^A-Za-z0-9._-]+", "_", name)
    return name or "media"


def _serialize(e: Event) -> dict:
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
        "bg_color": e.bg_color,
        "bg_media": bool(e.bg_media),
        "pinned": e.pinned,
        "published_at": e.published_at.isoformat() if e.published_at else None,
        "created_at": e.created_at.isoformat() if e.created_at else None,
    }


@events_public.get("")
def list_events(_: CurrentUser, db: DbDep) -> dict:
    events = db.execute(
        select(Event)
        .where(Event.is_published.is_(True))
        .order_by(Event.pinned.desc(), Event.published_at.desc().nullslast(), Event.created_at.desc())
    ).scalars().all()
    return {"items": [_serialize(e) for e in events], "total": len(events)}


@events_public.get("/{event_id}/media")
def event_media(event_id: str, db: DbDep):
    # Public on purpose: <img>/<video>/<audio> tags cannot send an
    # Authorization header, so requiring auth here returned 401 and the
    # uploaded media never rendered on the home feed. Only *published*
    # events are exposed; the feed itself still requires login.
    e = db.get(Event, event_id)
    if not e or not e.media_storage_key or not e.is_published:
        raise NotFound("No media for this event.")
    path = ensure_local(e.media_storage_key)
    if path is None:
        raise NotFound("Media file missing.")
    return FileResponse(
        path,
        media_type=e.media_content_type or "application/octet-stream",
        filename=e.media_filename,
        content_disposition_type="inline",
        headers={"Cache-Control": "no-cache"},
    )


@events_admin.post("/admin/events", status_code=201)
async def admin_create_event(
    admin: AdminUser,
    db: DbDep,
    title: str = Form(..., max_length=255),
    body: str | None = Form(default=None),
    kind: str = Form(default="event"),
    media_url: str | None = Form(default=None),
    media_kind: str | None = Form(default=None),
    is_published: bool = Form(default=True),
    pinned: bool = Form(default=False),
    bg_color: str | None = Form(default=None),
    bg_media: bool = Form(default=False),
    file: UploadFile | None = File(default=None),
) -> dict:
    now = datetime.now(timezone.utc)
    e = Event(
        title=title.strip(),
        body=body,
        kind=kind if kind in ("event", "news") else "event",
        media_url=media_url or None,
        is_published=is_published,
        pinned=pinned,
        bg_color=_safe_bg_color(bg_color),
        bg_media=bool(bg_media),
        published_at=now if is_published else None,
        created_by=admin.id,
    )

    if file is not None and file.filename:
        data = await file.read()
        if len(data) > _MAX_MEDIA_BYTES:
            raise AppError("Media file too large.", status_code=413)
        kind_media = _media_kind(file.content_type, file.filename) or (media_kind if media_kind in ("image", "video", "audio") else None)
        e.media_kind = kind_media
        e.media_filename = _safe_name(file.filename)
        e.media_content_type = file.content_type
        key = f"events/{uuid.uuid4().hex}/{e.media_filename}"
        # Always keep a local copy under STORAGE_DIR (ensure_local reads it),
        # AND mirror to the durable store (B2) so it survives ephemeral disks.
        dest = os.path.join(settings.STORAGE_DIR, key)
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        with open(dest, "wb") as fh:
            fh.write(data)
        get_store().upload(dest, key)  # local no-op; B2 mirror when remote
        e.media_storage_key = key
        e.media_url = None  # uploaded file takes precedence
    else:
        e.media_kind = media_kind if media_kind in ("image", "video", "audio") else _media_kind(None, media_url)
        if not e.media_kind and media_url:
            e.media_kind = "image"

    db.add(e)
    db.commit()
    db.refresh(e)
    return _serialize(e)
