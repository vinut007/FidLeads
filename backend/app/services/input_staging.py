"""Stream uploaded input to a disk staging file (JSON Lines).

Why this exists
---------------
The original run endpoint decoded the whole upload and built a Python list
of every row, then ``create_job`` copied each 1,000-row batch into a
``processing_tasks.payload`` JSON column. A 1M-row XLSX therefore needed
hundreds of MB of RAM plus ~200 MB of Postgres rows and OOM-killed the
512 MB free instance mid-request — the browser saw a 502 after parsing
for minutes.

Rows are now parsed **once**, streamed straight to a JSONL file under
``STORAGE_DIR/inputs`` and read back in bounded batches by the engine.
Peak memory is one row plus openpyxl's read-only bookkeeping, so input
size is limited by the 95 MB upload cap, not by RAM.
"""
from __future__ import annotations

import csv
import gzip
import io
import json
import os
import uuid
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from typing import Any

from fastapi import UploadFile
from openpyxl import load_workbook

from app.core.config import settings
from app.core.errors import AppError


@dataclass
class StagedInput:
    """A parsed upload sitting on disk, plus the metadata the API needs."""

    path: str
    row_count: int
    columns: list[str]
    # The column that actually holds the text to process. It is the
    # configured input_column when that header exists, otherwise the
    # file's first column — never a newly invented one.
    input_column: str


def _too_many(max_lines: int) -> AppError:
    return AppError(
        f"This tool accepts at most {max_lines:,} records per run. "
        "Split the input into smaller files.",
        code="too_many_records",
        status_code=413,
    )


def _blank_row(values: Iterable[Any]) -> bool:
    return not any(v is not None and str(v).strip() for v in values)


def _iter_text(text: str | None, input_column: str) -> Iterator[dict[str, Any]]:
    for line in (text or "").splitlines():
        if line.strip():
            yield {input_column: line}


def _iter_txt(file: UploadFile, input_column: str) -> Iterator[dict[str, Any]]:
    wrapper = io.TextIOWrapper(
        file.file, encoding="utf-8-sig", errors="replace", newline=""
    )
    try:
        for line in wrapper:
            line = line.rstrip("\r\n")
            if line.strip():
                yield {input_column: line}
    finally:
        try:
            wrapper.detach()
        except Exception:  # noqa: BLE001 - best effort, never mask the real error
            pass


def _iter_csv(
    file: UploadFile, input_column: str, delimiter: str
) -> Iterator[dict[str, Any]]:
    wrapper = io.TextIOWrapper(
        file.file, encoding="utf-8-sig", errors="replace", newline=""
    )
    try:
        reader = csv.reader(wrapper, delimiter=delimiter)
        header = next(reader, None)
        if not header:
            raise AppError("The uploaded file is empty.")
        header = [
            str(h).strip() if h is not None and str(h).strip() else f"col_{i}"
            for i, h in enumerate(header)
        ]
        width = len(header)
        for values in reader:
            if _blank_row(values):
                continue
            # Never invent a column: when the configured input column is
            # absent the first column is cleaned in place (see stage_input).
            yield {
                header[i]: (values[i] if i < len(values) else "")
                for i in range(width)
            }
    finally:
        try:
            wrapper.detach()
        except Exception:  # noqa: BLE001
            pass


def _iter_xlsx_openpyxl(
    file: UploadFile, input_column: str
) -> Iterator[dict[str, Any]]:
    # read_only=True streams rows; data_only=True returns cached values
    # instead of formula strings. Never load the whole sheet into memory.
    wb = load_workbook(file.file, read_only=True, data_only=True)
    try:
        ws = wb.active
        rows = ws.iter_rows(values_only=True)
        header = next(rows, None)
        if header is None:
            raise AppError("The Excel file is empty.")
        header = [
            str(h) if h is not None and str(h).strip() else f"col_{i}"
            for i, h in enumerate(header)
        ]
        width = len(header)
        for values in rows:
            if _blank_row(values):
                continue
            yield {
                header[i]: (
                    "" if i >= len(values) or values[i] is None else values[i]
                )
                for i in range(width)
            }
    finally:
        wb.close()


def _iter_xlsx_calamine(
    file: UploadFile, input_column: str
) -> Iterator[dict[str, Any]]:
    """Rust-backed reader (~100x faster than openpyxl, ~0 Python memory).

    Parsing 1M rows with openpyxl took ~160 s; the same file takes ~2 s
    here, which keeps the run request short even on a fractional CPU.
    """
    from python_calamine import CalamineWorkbook

    file.file.seek(0)
    path = getattr(file.file, "name", None)
    if isinstance(path, str) and os.path.exists(path):
        wb = CalamineWorkbook.from_path(path)
    else:
        wb = CalamineWorkbook.from_filelike(file.file)
    rows = wb.get_sheet_by_index(0).iter_rows()
    header = next(rows, None)
    if header is None:
        raise AppError("The Excel file is empty.")
    header = [
        str(h) if h is not None and str(h).strip() else f"col_{i}"
        for i, h in enumerate(header)
    ]
    width = len(header)
    for values in rows:
        if _blank_row(values):
            continue
        yield {
            header[i]: ("" if i >= len(values) or values[i] is None else values[i])
            for i in range(width)
        }


def _iter_xlsx(file: UploadFile, input_column: str) -> Iterator[dict[str, Any]]:
    try:
        import python_calamine  # noqa: F401
    except ImportError:
        yield from _iter_xlsx_openpyxl(file, input_column)
        return

    produced = False
    try:
        for row in _iter_xlsx_calamine(file, input_column):
            produced = True
            yield row
        return
    except AppError:
        raise
    except Exception as exc:  # noqa: BLE001 - fall back before any row is lost
        if produced:
            raise AppError(f"Could not read the Excel file: {exc}") from exc

    # Calamine could not open it: retry with openpyxl before rejecting.
    file.file.seek(0)
    try:
        yield from _iter_xlsx_openpyxl(file, input_column)
    except AppError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise AppError(f"Could not read the Excel file: {exc}") from exc


def _iter_json(file: UploadFile, input_column: str) -> Iterator[dict[str, Any]]:
    wrapper = io.TextIOWrapper(file.file, encoding="utf-8-sig")
    try:
        try:
            data = json.load(wrapper)
        except (json.JSONDecodeError, UnicodeDecodeError) as exc:
            raise AppError(f"Invalid JSON file: {exc}") from exc
    finally:
        try:
            wrapper.detach()
        except Exception:  # noqa: BLE001
            pass
    if not isinstance(data, list):
        raise AppError("JSON file must contain an array of objects.")
    for item in data:
        if isinstance(item, dict):
            yield item
        else:
            yield {input_column: item}


def _iter_upload(file: UploadFile, input_column: str) -> Iterator[dict[str, Any]]:
    filename = (file.filename or "").lower()
    if filename.endswith(".json"):
        yield from _iter_json(file, input_column)
        return
    if filename.endswith(".txt"):
        yield from _iter_txt(file, input_column)
        return
    if filename.endswith(".xlsx"):
        yield from _iter_xlsx(file, input_column)
        return
    if filename.endswith(".tsv"):
        yield from _iter_csv(file, input_column, "\t")
        return
    if filename.endswith(".csv"):
        yield from _iter_csv(file, input_column, ",")
        return
    raise AppError("Only .csv, .tsv, .txt, .json and .xlsx files are supported.")


def _check_upload_size(file: UploadFile) -> None:
    """Reject oversized uploads without reading them into memory."""
    try:
        file.file.seek(0, os.SEEK_END)
        size = file.file.tell()
        file.file.seek(0)
    except (OSError, AttributeError):
        return
    limit = settings.MAX_UPLOAD_MB * 1024 * 1024
    if size > limit:
        raise AppError(
            f"File exceeds the {settings.MAX_UPLOAD_MB} MB limit.",
            code="payload_too_large",
            status_code=413,
        )


def staging_dir() -> str:
    path = os.path.join(settings.STORAGE_DIR, "inputs")
    os.makedirs(path, exist_ok=True)
    return path


def discard(path: str | None) -> None:
    """Delete a staging file, ignoring races/absence."""
    if not path:
        return
    try:
        os.unlink(path)
    except OSError:
        pass


def stage_input(
    *,
    input_text: str | None = None,
    file: UploadFile | None = None,
    input_column: str = "value",
    max_lines: int | None = None,
) -> StagedInput:
    """Parse text or an upload into a gzipped JSONL staging file.

    Returns the path, row count and first-row column names. Raises the same
    ``AppError``s the API always returned (400 empty/invalid, 413 too big /
    too many rows). A partial file is always deleted on failure.

    The file is gzip-compressed (level 1) because a 36 MB XLSX expands to
    hundreds of MB of JSONL; level 1 is a few seconds of CPU in exchange
    for a ~10x smaller footprint on Render's limited ephemeral disk.
    """
    if file is not None:
        _check_upload_size(file)
        rows = _iter_upload(file, input_column)
    else:
        if not (input_text or "").strip():
            raise AppError("Provide some input text or upload a file.")
        rows = _iter_text(input_text, input_column)

    path = os.path.join(staging_dir(), f"{uuid.uuid4().hex}.jsonl.gz")
    count = 0
    columns: list[str] = []
    resolved = input_column
    try:
        with gzip.open(
            path, "wt", encoding="utf-8", compresslevel=1
        ) as out:
            for row in rows:
                if count == 0:
                    # No extra column is ever created: if the configured
                    # header is missing, the first column is the one that
                    # gets cleaned (and overwritten) in place.
                    if input_column not in row:
                        resolved = next(iter(row), input_column)
                    else:
                        resolved = input_column
                if not str(row.get(resolved) or "").strip():
                    continue
                if max_lines is not None and count >= max_lines:
                    raise _too_many(max_lines)
                out.write(json.dumps(row, ensure_ascii=False, default=str))
                out.write("\n")
                if not columns:
                    columns = list(row.keys())
                count += 1
    except Exception:
        discard(path)
        raise

    if count == 0:
        discard(path)
        raise AppError("No processable records found in the input.")
    return StagedInput(
        path=path, row_count=count, columns=columns, input_column=resolved
    )
