"""Streaming (disk-staged) jobs: no 1M-row lists, no DB payloads.

Regression: a 36 MB XLSX upload parsed for ~5 minutes and the 512 MB
instance OOM-killed mid-request (browser saw 502). The run path now
streams rows to a JSONL staging file and the engine reads it back in
bounded batches.
"""
from __future__ import annotations

import gzip
import io
import json
import os

import pytest
from fastapi.testclient import TestClient

from app.core.config import settings
from app.core.errors import AppError
from app.models import ProcessingTask
from app.services.input_staging import discard, stage_input


def _wait(client: TestClient, job_id: str, attempts: int = 200) -> dict:
    import time

    detail: dict = {}
    for _ in range(attempts):
        detail = client.get(f"/api/v1/jobs/{job_id}").json()
        if detail.get("status") in ("completed", "failed", "canceled"):
            return detail
        time.sleep(0.05)
    return detail


def test_streamed_csv_never_stores_rows_in_postgres(auth_client, db_session):
    rows = [f"Line {i} with some text" for i in range(90)]
    body = "value\n" + "\n".join(rows) + "\n"
    res = auth_client.post(
        "/api/v1/tools/text-clean/run",
        data={
            "config": json.dumps(
                {
                    "operations": ["text.collapse_whitespace"],
                    "batch_size": 30,
                    "include_report": False,
                }
            )
        },
        files={"file": ("input.csv", body.encode(), "text/csv")},
    )
    assert res.status_code == 202, res.text
    job = res.json()["job"]
    assert job["total_records"] == 90
    assert job["batch_count"] == 3

    detail = _wait(auth_client, job["id"])
    assert detail["status"] == "completed", detail.get("error")
    assert detail["processed_records"] == 90
    assert detail["progress"] == 100.0

    # The whole point: rows are not copied into processing_tasks.payload.
    stored = (
        db_session.query(ProcessingTask)
        .filter(ProcessingTask.job_id == job["id"])
        .count()
    )
    assert stored == 0

    # /results paginates straight out of the CSV.
    page1 = auth_client.get(
        f"/api/v1/jobs/{job['id']}/results?limit=10&offset=0"
    ).json()
    assert page1["total"] == 90
    assert len(page1["items"]) == 10
    assert page1["items"][0]["value"] == rows[0]
    page2 = auth_client.get(
        f"/api/v1/jobs/{job['id']}/results?limit=10&offset=80"
    ).json()
    assert len(page2["items"]) == 10
    assert page2["items"][-1]["value"] == rows[-1]

    # CSV download + JSON export (converted from the CSV on the fly).
    csv_res = auth_client.get(f"/api/v1/jobs/{job['id']}/download?format=csv")
    assert csv_res.status_code == 200
    assert len(csv_res.text.strip().splitlines()) == 91

    json_res = auth_client.get(f"/api/v1/jobs/{job['id']}/download?format=json")
    assert json_res.status_code == 200
    data = json.loads(json_res.text)
    assert len(data) == 90
    assert data[0]["value"] == rows[0]

    # write_only XLSX export still works for streamed jobs.
    xlsx_res = auth_client.get(f"/api/v1/jobs/{job['id']}/download?format=xlsx")
    assert xlsx_res.status_code == 200
    assert xlsx_res.content[:2] == b"PK"


def test_streamed_xlsx_runs_per_row_processor(auth_client):
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.append(["position"])
    headlines = [
        "Senior Software Engineer at Acme | Python, React",
        "COO at Globex | Strategy, P&L, Operations",
        "Registered Nurse - ICU, BLS certified",
    ] * 10
    for headline in headlines:
        ws.append([headline])
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)

    res = auth_client.post(
        "/api/v1/tools/job-title-extractor/run",
        data={
            "config": json.dumps(
                {
                    "input_column": "position",
                    "extract_skills": True,
                    "score_similarity": False,
                    "batch_size": 7,
                }
            )
        },
        files={
            "file": (
                "titles.xlsx",
                buf.getvalue(),
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            )
        },
    )
    assert res.status_code == 202, res.text
    job = res.json()["job"]
    assert job["total_records"] == 30

    detail = _wait(auth_client, job["id"])
    assert detail["status"] == "completed", detail.get("error")
    assert detail["processed_records"] == 30

    results = auth_client.get(
        f"/api/v1/jobs/{job['id']}/results?limit=5"
    ).json()
    assert results["total"] == 30
    assert "Primary Title" in results["columns"]
    assert "Department" in results["columns"]
    assert results["items"][0]["Primary Title"]
    assert results["items"][0]["position"].startswith("Senior Software")


def test_stage_input_streams_counts_and_enforces_cap(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "STORAGE_DIR", str(tmp_path))

    staged = stage_input(input_text="alpha\nbeta\n", input_column="value")
    try:
        assert staged.row_count == 2
        assert staged.columns == ["value"]
        with gzip.open(staged.path, "rt", encoding="utf-8") as fh:
            saved = [json.loads(line)["value"] for line in fh]
        assert saved == ["alpha", "beta"]
    finally:
        discard(staged.path)
    assert not os.path.exists(staged.path)

    with pytest.raises(AppError) as exc:
        stage_input(input_text="a\nb\nc", input_column="value", max_lines=2)
    assert exc.value.status_code == 413
    assert exc.value.code == "too_many_records"

    # A rejected staging run leaves no partial file behind.
    inputs = tmp_path / "inputs"
    assert list(inputs.glob("*.jsonl.gz")) == []
