"""1,000,000-row input capacity and the client-facing upload limit.

Every tool must declare a 1M-record cap, the parser must enforce any cap it
is given, and the UI must receive the server's upload limit instead of
hardcoding a stale number.
"""
from __future__ import annotations

import pytest

from app.api.v1.tools import _parse_input
from app.core.config import settings
from app.core.errors import AppError
from app.services import tools_catalog


def test_every_tool_accepts_one_million_rows():
    tools = tools_catalog.list_tools()
    assert tools, "catalog must not be empty"
    for tool in tools:
        assert tool["input"]["max_lines"] == 1_000_000, tool["id"]


def test_upload_limit_and_row_cap_are_exposed_to_clients(auth_client):
    res = auth_client.get("/api/v1/tools/text-clean")
    assert res.status_code == 200, res.text
    payload = res.json()
    assert payload["max_upload_mb"] == settings.MAX_UPLOAD_MB
    assert payload["input"]["max_lines"] == 1_000_000


def test_max_lines_is_enforced_during_parsing():
    with pytest.raises(AppError) as exc:
        _parse_input("a\nb\nc\nd\ne", None, "value", max_lines=3)
    assert exc.value.status_code == 413
    assert exc.value.code == "too_many_records"


def test_input_at_the_cap_is_accepted():
    rows = _parse_input("a\nb\nc", None, "value", max_lines=3)
    assert len(rows) == 3


def test_text_field_over_one_megabyte_is_accepted(auth_client):
    """Regression: Starlette's default 1 MB form-field cap returned
    400 'Field exceeded maximum size of 1024KB' for any pasted input
    larger than ~25k lines, silently breaking the 1M-row capacity.

    Fixture = 100 records of ~11 KB each: >1 MB of field data while staying
    within the test account's 100-credit grant."""
    text = "\n".join(f"CafÃ© capacity line {i} " + "y" * 11_000 for i in range(100))
    assert len(text.encode()) > 1024 * 1024, "fixture must exceed the old 1MB cap"
    res = auth_client.post(
        "/api/v1/tools/text-clean/run",
        data={"config": '{"include_report": false}', "input_text": text},
    )
    assert res.status_code == 202, res.text
    job = res.json()["job"]
    assert job["total_records"] == 100
    assert job["batch_count"] == 1
