"""End-to-end tool execution: run the Text Cleaner, download, verify credits."""
from __future__ import annotations

from fastapi.testclient import TestClient


def test_tool_catalog_lists_modules_and_tools(auth_client: TestClient):
    modules = auth_client.get("/api/v1/modules").json()
    assert len(modules) == 16
    text_module = next(m for m in modules if m["id"] == "text-intelligence")
    assert text_module["available_tool_count"] == 2
    discovery = next(m for m in modules if m["id"] == "lead-discovery")
    assert discovery["available_tool_count"] == 4

    tools = auth_client.get("/api/v1/tools").json()
    assert any(t["id"] == "text-clean" and t["available"] for t in tools)
    assert any(t["id"] == "english-translate" and t["available"] for t in tools)

    assert any(t["id"] == "email-verify" and t["available"] for t in tools)

    unavailable = auth_client.get("/api/v1/tools/no-such-tool-xyz").json()
    assert "error" in unavailable  # 404 for tools not registered yet


def test_text_clean_overwrites_the_existing_column_only(auth_client: TestClient):
    """No extra column is ever produced: the existing column is overwritten.

    The configured input column (`notes`) already exists, so it is cleaned
    in place. Output headers must match the input headers exactly — no
    invented `value`/`cleaned` column, no quality-report columns.
    """
    csv_input = (
        "id,notes\r\n"
        "1,  CrÃ©me brÃ»lÃ©e \u200b is great \r\n"
        "2,Munich cafÃ© list  \r\n"
    )
    res = auth_client.post(
        "/api/v1/tools/text-clean/run",
        data={
            "config": '{"input_column": "notes",'
                      ' "operations": ["text.fix_mojibake",'
                      ' "text.normalize_accents", "text.remove_invisible",'
                      ' "text.collapse_whitespace"]}'
        },
        files={"file": ("notes.csv", csv_input.encode("utf-8"), "text/csv")},
    )
    assert res.status_code == 202, res.text
    job = res.json()["job"]
    assert job["total_records"] == 2

    for _ in range(20):
        detail = auth_client.get(f"/api/v1/jobs/{job['id']}").json()
        if detail["status"] in ("completed", "failed", "canceled"):
            break
        import time

        time.sleep(0.1)
    assert detail["status"] == "completed", detail.get("error")

    body = auth_client.get(
        f"/api/v1/jobs/{job['id']}/download?format=csv"
    ).content.decode("utf-8-sig")
    header = body.splitlines()[0].split(",")
    assert header == ["id", "notes"], header  # exactly the input columns
    assert "value" not in header
    assert "_quality_before" not in header
    assert "_quality_after" not in header
    assert "_recommendations" not in header
    assert "Creme brulee is great" in body
    assert "Munich cafe list" in body
    assert "CrÃ©me" not in body


def test_text_clean_missing_column_uses_first_column_not_a_new_one(
    auth_client: TestClient,
):
    """A configured header that is absent must not be invented as a column.

    The file's first column is cleaned in place and the output keeps the
    original headers only.
    """
    csv_input = "headline,tag\r\n  CrÃ©me brÃ»lÃ©e \u200b ok ,x\r\n"
    res = auth_client.post(
        "/api/v1/tools/text-clean/run",
        data={"config": '{"input_column": "value"}'},
        files={"file": ("t.csv", csv_input.encode("utf-8"), "text/csv")},
    )
    assert res.status_code == 202, res.text
    job = res.json()["job"]

    for _ in range(20):
        detail = auth_client.get(f"/api/v1/jobs/{job['id']}").json()
        if detail["status"] in ("completed", "failed", "canceled"):
            break
        import time

        time.sleep(0.1)
    assert detail["status"] == "completed", detail.get("error")

    body = auth_client.get(
        f"/api/v1/jobs/{job['id']}/download?format=csv"
    ).content.decode("utf-8-sig")
    header = body.splitlines()[0].split(",")
    assert header == ["headline", "tag"], header  # no invented `value`
    assert "Creme brulee ok" in body


def test_text_clean_one_shot_job(auth_client: TestClient):
    input_text = "\n".join(
        [
            "  CrÃ©me brÃ»lÃ©e \u200b is great \U0001F35E ",
            "Munich cafÃ© list",
            "plain line",
        ]
    )
    res = auth_client.post(
        "/api/v1/tools/text-clean/run",
        data={
            "config": '{"operations": ["text.fix_mojibake", "text.normalize_accents",'
                      ' "text.remove_invisible", "text.remove_emoji", "text.collapse_whitespace"],'
                      ' "include_report": true}'
        },
        files={"file": ("input.txt", input_text.encode("utf-8"), "text/plain")},
    )
    assert res.status_code == 202, res.text
    job = res.json()["job"]
    assert job["total_records"] == 3
    assert job["status"] in ("queued", "running", "completed")

    # TestClient runs background tasks before returning; poll to be safe.
    for _ in range(20):
        detail = auth_client.get(f"/api/v1/jobs/{job['id']}").json()
        if detail["status"] in ("completed", "failed", "canceled"):
            break
        import time

        time.sleep(0.1)

    assert detail["status"] == "completed", detail.get("error")
    assert detail["processed_records"] == 3
    assert detail["progress"] == 100.0

    # Download CSV output
    csv_res = auth_client.get(f"/api/v1/jobs/{job['id']}/download?format=csv")
    assert csv_res.status_code == 200
    body = csv_res.content.decode("utf-8-sig")
    header = body.splitlines()[0].split(",")
    assert "value" in header, header  # result overwrites the input column
    assert "cleaned" not in header, header
    assert "Creme brulee" in body
    assert "Munich cafe list" in body

    # JSON export works too
    json_res = auth_client.get(f"/api/v1/jobs/{job['id']}/download?format=json")
    assert json_res.status_code == 200
    assert json_res.headers["content-type"].startswith("application/json")

    # Credits were consumed for processed records
    usage = auth_client.get("/api/v1/billing/usage").json()
    assert usage["consumed"] >= 3

    # Dashboard reflects the real work
    summary = auth_client.get("/api/v1/dashboard/summary").json()
    assert summary["total_records_processed"] >= 3
    assert summary["files_processed"] >= 1
    assert summary["active_jobs"] == 0
    assert len(summary["processing_history"]) >= 1
    assert any(h["tool"] == "text-clean" for h in summary["processing_history"])


def test_rejects_empty_input(auth_client: TestClient):
    res = auth_client.post(
        "/api/v1/tools/text-clean/run",
        data={"input_text": "   \n  ", "config": "{}"},
    )
    assert res.status_code == 400


def test_bad_batch_size_still_completes_with_results(auth_client: TestClient):
    """A negative/zero batch size must not create a 0-task job.

    Such a job used to "complete" instantly with no output file, leaving
    /results 404-ing forever while the UI polled it in a tight loop.
    """
    res = auth_client.post(
        "/api/v1/tools/text-clean/run",
        data={
            "input_text": "alpha\nbeta\ngamma",
            "config": '{"operations": ["text.collapse_whitespace"],'
                      ' "batch_size": -12}',
        },
    )
    assert res.status_code == 202, res.text
    job = res.json()["job"]

    for _ in range(30):
        detail = auth_client.get(f"/api/v1/jobs/{job['id']}").json()
        if detail["status"] in ("completed", "failed", "canceled"):
            break
        import time

        time.sleep(0.1)

    assert detail["status"] == "completed", detail.get("error")
    assert detail["processed_records"] == 3

    # The results endpoint must succeed (the UI polls it to stop polling).
    results = auth_client.get(f"/api/v1/jobs/{job['id']}/results")
    assert results.status_code == 200, results.text
    assert results.json()["total"] == 3

    # Zero is equally invalid.
    res0 = auth_client.post(
        "/api/v1/tools/text-clean/run",
        data={"input_text": "one", "config": '{"operations": [], "batch_size": 0}'},
    )
    assert res0.status_code == 202, res0.text
    job0 = res0.json()["job"]
    for _ in range(30):
        d0 = auth_client.get(f"/api/v1/jobs/{job0['id']}").json()
        if d0["status"] in ("completed", "failed", "canceled"):
            break
        import time

        time.sleep(0.1)
    assert d0["status"] == "completed", d0.get("error")
    assert auth_client.get(f"/api/v1/jobs/{job0['id']}/results").status_code == 200


def test_rejects_unavailable_tool(auth_client: TestClient):
    # Tools from later phases are honestly unavailable (no fake buttons).
    res = auth_client.post("/api/v1/tools/sentiment/run", data={"input_text": "hi"})
    assert res.status_code == 404


def test_job_history(auth_client: TestClient):
    auth_client.post(
        "/api/v1/tools/text-clean/run",
        data={"input_text": "line one", "config": '{"operations": ["text.collapse_whitespace"]}'},
    )
    res = auth_client.get("/api/v1/jobs?tool=text-clean")
    assert res.status_code == 200
    body = res.json()
    assert body["total"] >= 1
    assert body["items"][0]["tool"] == "text-clean"


def test_job_cancellation(auth_client: TestClient):
    res = auth_client.post(
        "/api/v1/tools/text-clean/run",
        data={"input_text": "some line", "config": "{}"},
    )
    job_id = res.json()["job"]["id"]
    cancel = auth_client.post(f"/api/v1/jobs/{job_id}/cancel")
    assert cancel.status_code == 200
    assert cancel.json()["status"] in ("canceled", "completed")
