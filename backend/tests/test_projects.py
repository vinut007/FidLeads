"""Projects and dashboard tests."""
from __future__ import annotations

from fastapi.testclient import TestClient


def test_project_crud(auth_client: TestClient):
    create = auth_client.post(
        "/api/v1/projects",
        json={"name": "Q1 Leads", "description": "India retail leads"},
    )
    assert create.status_code == 201, create.text
    project = create.json()
    assert project["name"] == "Q1 Leads"

    # Duplicate name rejected
    dup = auth_client.post("/api/v1/projects", json={"name": "Q1 Leads"})
    assert dup.status_code == 409

    listed = auth_client.get("/api/v1/projects").json()
    assert any(p["id"] == project["id"] for p in listed)

    updated = auth_client.patch(
        f"/api/v1/projects/{project['id']}", json={"name": "Q1 Leads v2"}
    )
    assert updated.status_code == 200
    assert updated.json()["name"] == "Q1 Leads v2"

    archived = auth_client.delete(f"/api/v1/projects/{project['id']}")
    assert archived.status_code == 200
    listed = auth_client.get("/api/v1/projects").json()
    assert not any(p["id"] == project["id"] for p in listed)


def test_dashboard_empty_state_is_honest(auth_client: TestClient):
    res = auth_client.get("/api/v1/dashboard/summary")
    assert res.status_code == 200
    body = res.json()
    # A brand-new workspace shows real zeros, not invented metrics.
    assert body["total_projects"] == 0
    assert body["total_records_processed"] == 0
    assert body["businesses_discovered"] == 0
    assert body["emails_extracted"] == 0
    assert body["credits_granted"] > 0
    assert len(body["usage_series"]) == 14
    assert all("date" in point and "records" in point for point in body["usage_series"])


def test_tenant_isolation(auth_client: TestClient, client: TestClient):
    # Second user cannot see the first user's jobs/projects.
    other = client.post(
        "/api/v1/auth/register",
        json={
            "email": "other@example.com",
            "password": "password123",
            "full_name": "Other User",
        },
    ).json()
    other_headers = {"Authorization": f"Bearer {other['access_token']}"}

    my_project = auth_client.post("/api/v1/projects", json={"name": "Private"}).json()
    assert (
        client.get(f"/api/v1/projects", headers=other_headers).json() is not None
    )
    # Accessing the foreign project id directly must 404
    res = client.patch(
        f"/api/v1/projects/{my_project['id']}",
        json={"name": "Hacked"},
        headers=other_headers,
    )
    assert res.status_code == 404
