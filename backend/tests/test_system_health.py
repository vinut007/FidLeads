"""Admin System page data: GET /admin/system-health."""
from __future__ import annotations

from sqlalchemy import select

from app.models import User


def test_admin_system_health_snapshot(auth_client, db_session):
    user = db_session.execute(
        select(User).where(User.email == auth_client.user_email)
    ).scalar_one()
    user.is_admin = True
    db_session.commit()

    res = auth_client.get("/api/v1/admin/system-health")
    assert res.status_code == 200, res.text
    body = res.json()

    # Structure + honesty: every section present; values null when unknown.
    assert set(body) == {"database", "storage", "cpu", "memory"}

    db = body["database"]
    assert db["ok"] is True                       # we just ran queries
    assert db["dialect"]                          # sqlite in tests
    assert db["table_count"] is None or db["table_count"] >= 1
    assert db["size_bytes"] is None or db["size_bytes"] >= 0

    storage = body["storage"]
    assert storage["backend"]                     # "local" in tests
    assert isinstance(storage["used_bytes"], int)
    assert isinstance(storage["file_count"], int)

    cpu = body["cpu"]
    assert cpu["logical_cores"] is None or cpu["logical_cores"] >= 1
    assert cpu["process_cpu_seconds"] is None or cpu["process_cpu_seconds"] >= 0

    mem = body["memory"]
    assert mem["scope"] in ("container", "host")
    for k in ("total_bytes", "available_bytes", "used_bytes", "host_total_bytes", "host_available_bytes"):
        assert mem[k] is None or mem[k] >= 0
    # Inside any container the total can never exceed what the host has.
    if mem["scope"] == "container" and mem["total_bytes"] is not None and mem["host_total_bytes"] is not None:
        assert mem["total_bytes"] <= mem["host_total_bytes"]
    assert body["cpu"]["scope"] == "host"
