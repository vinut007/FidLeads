"""Regression: uploaded event media must render in a bare <img src>.

`<img>/<video>/<audio>` tags cannot send an Authorization header, so the
media route previously returned 401 for every user and uploaded media never
appeared on the home feed. The route is public but only for *published*
events; the feed itself still requires login.
"""
from __future__ import annotations

import os

from sqlalchemy import select

from app.models import Event, User

# 1x1 transparent PNG.
PNG = bytes.fromhex(
    "89504e470d0a1a0a0000000d494844520000000100000001080600000"
    "01f15c4890000000a49444154789c63000100000500010d0a2db400000"
    "00049454e44ae426082"
)


def _make_admin(auth_client, db_session) -> None:
    user = db_session.execute(
        select(User).where(User.email == auth_client.user_email)
    ).scalar_one()
    user.is_admin = True
    db_session.commit()


def _publish(auth_client, *, is_published: bool) -> dict:
    res = auth_client.post(
        "/api/v1/admin/events",
        data={"title": "Media event", "kind": "news", "is_published": str(is_published)},
        files={"file": ("poster.png", PNG, "image/png")},
    )
    assert res.status_code == 201, res.text
    return res.json()


def test_published_media_served_without_auth(auth_client, db_session):
    _make_admin(auth_client, db_session)
    event = _publish(auth_client, is_published=True)
    media_url = event["media_url"]
    assert media_url and media_url.startswith("/api/v1/events/"), event

    auth_header = auth_client.headers.pop("Authorization")
    try:
        res = auth_client.get(media_url)  # no Authorization header — like <img src>
    finally:
        auth_client.headers["Authorization"] = auth_header

    assert res.status_code == 200, res.text
    assert res.headers["content-type"].startswith("image/png")
    assert "attachment" not in res.headers.get("content-disposition", "")
    assert res.headers.get("cache-control") == "no-cache"
    assert res.content == PNG


def test_unpublished_media_is_not_exposed(auth_client, db_session):
    _make_admin(auth_client, db_session)
    event = _publish(auth_client, is_published=False)

    auth_header = auth_client.headers.pop("Authorization")
    try:
        res = auth_client.get(event["media_url"])
    finally:
        auth_client.headers["Authorization"] = auth_header

    assert res.status_code == 404, res.status_code


def test_media_route_without_media_is_404(client, auth_client, db_session):
    _make_admin(auth_client, db_session)
    res = auth_client.post(
        "/api/v1/admin/events",
        data={"title": "No media", "kind": "event", "is_published": "True"},
    )
    assert res.status_code == 201, res.text
    event_id = res.json()["id"]

    auth_header = auth_client.headers.pop("Authorization")
    try:
        res = auth_client.get(f"/api/v1/events/{event_id}/media")
    finally:
        auth_client.headers["Authorization"] = auth_header
    assert res.status_code == 404
