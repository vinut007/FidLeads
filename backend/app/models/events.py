"""Events / daily-news posts shown on the user Home section.

Admin-published only (no external news feed): admins create events, optionally
with an image, video or audio file (uploaded to the app's object storage) or an
external media link. Logged-in users see published events in Home; pinned
events sort first, then newest.
"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, DateTime, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TimestampMixin, new_id

# media_kind values
MEDIA_KINDS = ("image", "video", "audio")
# kind values: an "event" or a "news" daily-news post — same content model.
EVENT_KINDS = ("event", "news")


class Event(Base, TimestampMixin):
    __tablename__ = "events"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    body: Mapped[str | None] = mapped_column(Text, nullable=True)
    kind: Mapped[str] = mapped_column(String(32), default="event", nullable=False)  # event | news
    media_kind: Mapped[str | None] = mapped_column(String(16), nullable=True)  # image | video | audio
    media_storage_key: Mapped[str | None] = mapped_column(String(512), nullable=True)  # uploaded object
    media_url: Mapped[str | None] = mapped_column(String(1024), nullable=True)  # external link
    media_filename: Mapped[str | None] = mapped_column(String(255), nullable=True)
    media_content_type: Mapped[str | None] = mapped_column(String(128), nullable=True)
    # Admin styling: background color for the card on user Home (hex/rgb/hsl
    # or a gradient — validated, never a URL, so nothing external is fetched).
    bg_color: Mapped[str | None] = mapped_column(String(160), nullable=True)
    # Use the uploaded/linked media as the card background (image covers the
    # card, video autoplays muted behind the text).
    bg_media: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    is_published: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    pinned: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_by: Mapped[str | None] = mapped_column(String(36), nullable=True)
