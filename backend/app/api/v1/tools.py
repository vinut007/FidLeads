"""Tool catalog, tool execution and job management endpoints."""
from __future__ import annotations

import csv
import io
import json
import os
import uuid
from typing import Any

from openpyxl import load_workbook

from fastapi import APIRouter, BackgroundTasks, File, Form, Query, Request, UploadFile
from fastapi.responses import FileResponse, StreamingResponse
from sqlalchemy import func, select
from starlette.concurrency import run_in_threadpool

from app.core.config import settings
from app.core.deps import CurrentOrg, DbDep, audit, client_ip, enforce_rate_limit
from app.core.errors import AppError, NotFound
from app.core.database import SessionLocal
from app.core.object_store import ensure_local
from app.engine.job_manager import cancel_job, create_job, run_job
from app.models import Plan, ProcessingJob, Project
from app.schemas.common import JobListOut, JobOut, MessageOut, ModuleOut, RunToolOut, ToolOut
from app.services import tools_catalog
from app.services.input_staging import discard as discard_staged
from app.services.input_staging import stage_input

# Text inputs may be up to MAX_UPLOAD_MB: Starlette's default form-field cap
# is 1 MB, which rejected any pasted input over ~25k lines with
# 400 "Field exceeded maximum size of 1024KB" before the app ever saw it.
router = APIRouter(
    tags=["Tools"],
    form_limits={"max_part_size": settings.MAX_UPLOAD_MB * 1024 * 1024},
)


def _run_job_background(job_id: str) -> None:
    db = SessionLocal()
    try:
        run_job(db, job_id)
    finally:
        db.close()


def _csv_as_json_array(path: str):
    """Yield a JSON array from a CSV file without materialising it in RAM."""

    def gen():
        with open(path, newline="", encoding="utf-8-sig") as fh:
            reader = csv.DictReader(fh)
            yield "["
            first = True
            for row in reader:
                if not first:
                    yield ","
                first = False
                yield json.dumps(dict(row), ensure_ascii=False)
            yield "]"

    return gen()


def _parse_input(
    input_text: str | None,
    file: UploadFile | None,
    input_column: str,
    max_lines: int | None = None,
) -> list[dict[str, Any]]:
    """Turn textarea lines or an uploaded CSV/JSON/XLSX file into row dicts.

    ``max_lines`` is the tool's declared input cap. Parsing aborts as soon
    as it is exceeded so a huge upload can never exhaust memory.
    """
    def _too_many() -> AppError:
        return AppError(
            f"This tool accepts at most {max_lines:,} records per run. "
            "Split the input into smaller files.",
            code="too_many_records",
            status_code=413,
        )

    if file is not None:
        raw = file.file.read()
        if len(raw) > settings.MAX_UPLOAD_MB * 1024 * 1024:
            raise AppError(
                f"File exceeds the {settings.MAX_UPLOAD_MB} MB limit.",
                code="payload_too_large",
                status_code=413,
            )
        filename = (file.filename or "").lower()
        if filename.endswith(".json"):
            try:
                data = json.loads(raw.decode("utf-8-sig"))
            except (json.JSONDecodeError, UnicodeDecodeError) as exc:
                raise AppError(f"Invalid JSON file: {exc}") from exc
            if not isinstance(data, list):
                raise AppError("JSON file must contain an array of objects.")
            if max_lines is not None and len(data) > max_lines:
                raise _too_many()
            rows = [r if isinstance(r, dict) else {input_column: r} for r in data]
            return rows
        if filename.endswith(".txt"):
            # Plain text: one record per line (no header row).
            lines = raw.decode("utf-8-sig", errors="replace").splitlines()
            lines = [ln for ln in lines if ln.strip()]
            if max_lines is not None and len(lines) > max_lines:
                raise _too_many()
            return [{input_column: ln} for ln in lines]
        if filename.endswith(".xlsx"):
            wb = load_workbook(io.BytesIO(raw), read_only=True, data_only=True)
            ws = wb.active
            rows_iter = ws.iter_rows(values_only=True)
            header = next(rows_iter, None)
            if header is None:
                wb.close()
                raise AppError("The Excel file is empty.")
            header = [str(h) if h is not None else f"col_{i}" for i, h in enumerate(header)]
            rows = []
            for row_values in rows_iter:
                if not any(v is not None and str(v).strip() for v in row_values):
                    continue  # skip blank rows
                if max_lines is not None and len(rows) >= max_lines:
                    wb.close()
                    raise _too_many()
                row = {
                    header[i]: ("" if i >= len(row_values) or row_values[i] is None else row_values[i])
                    for i in range(len(header))
                }
                rows.append(row)
            wb.close()
            if rows and input_column not in rows[0]:
                first = next(iter(rows[0].keys()), None)
                if first:
                    for row in rows:
                        row.setdefault(input_column, row.get(first))
            return rows
        if not filename.endswith((".csv", ".tsv")):
            raise AppError("Only .csv, .tsv, .txt, .json and .xlsx files are supported.")
        text = raw.decode("utf-8-sig", errors="replace")
        delimiter = "\t" if filename.endswith(".tsv") else ","
        reader = csv.DictReader(io.StringIO(text), delimiter=delimiter)
        rows = []
        for r in reader:
            if max_lines is not None and len(rows) >= max_lines:
                raise _too_many()
            rows.append(dict(r))
        if rows and input_column not in rows[0]:
            # Fall back to the first column when the configured column is absent.
            first = next(iter(rows[0].keys()), None)
            if first:
                for row in rows:
                    row.setdefault(input_column, row.get(first))
        return rows

    lines = [ln for ln in (input_text or "").splitlines() if ln.strip()]
    if not lines:
        raise AppError("Provide some input text or upload a file.")
    if max_lines is not None and len(lines) > max_lines:
        raise _too_many()
    return [{input_column: ln} for ln in lines]


@router.get("/modules", response_model=list[ModuleOut])
def list_modules(_: CurrentOrg) -> list[ModuleOut]:
    return [ModuleOut(**m) for m in tools_catalog.list_modules()]


@router.get("/tools", response_model=list[ToolOut])
def list_tools(module: str | None = Query(default=None), _: CurrentOrg = None) -> list[ToolOut]:
    return [ToolOut(**t) for t in tools_catalog.list_tools(module_id=module)]


@router.get("/tools/{tool_id}", response_model=ToolOut)
def get_tool(tool_id: str, _: CurrentOrg) -> ToolOut:
    tool = tools_catalog.get_tool(tool_id)
    if not tool:
        raise NotFound(f"Tool '{tool_id}' not found.")
    return ToolOut(**tool)


@router.post("/tools/{tool_id}/run", response_model=RunToolOut, status_code=202)
async def run_tool(
    tool_id: str,
    request: Request,
    background_tasks: BackgroundTasks,
    db: DbDep,
    pair: CurrentOrg,
    input_text: str | None = Form(default=None),
    config: str | None = Form(default=None),
    project_id: str | None = Form(default=None),
    file: UploadFile | None = File(default=None),
) -> RunToolOut:
    membership, org = pair
    enforce_rate_limit(
        request,
        "tools",
        settings.RATE_LIMIT_TOOLS_PER_MINUTE,
        key=f"tools:{org.id}",
    )

    tool = tools_catalog.get_tool(tool_id)
    if not tool:
        raise NotFound(f"Tool '{tool_id}' not found.")
    if not tool.get("available"):
        raise AppError(
            f"'{tool['name']}' is scheduled for Phase {tool['phase']} and is not enabled yet.",
            code="tool_not_available",
            status_code=400,
        )

    try:
        tool_config = json.loads(config) if config else {}
    except json.JSONDecodeError as exc:
        raise AppError(f"Invalid config JSON: {exc}") from exc

    schema = tool.get("config_schema", {})

    # Apply schema defaults for anything the client did not send.
    for key, field in schema.items():
        if key in tool_config or "default" not in field:
            continue
        default = field["default"]
        tool_config[key] = list(default) if isinstance(default, list) else default

    input_column = tool_config.get("input_column") or "value"

    # Tools that process a whole record (network I/O, multi-field output)
    # declare a processor in the catalog — it is not client-supplied.
    if tool.get("processor"):
        tool_config["processor"] = tool["processor"]

    # 1:N tools (business finder: one location -> N businesses) bill per
    # submitted record, the same unit the credit check below uses. Never
    # client-supplied.
    if tool.get("bill_per_input"):
        tool_config["bill_per_input"] = True
    else:
        tool_config.pop("bill_per_input", None)

    # Stream the upload to disk in a worker thread: building a 1M-row list
    # in RAM OOM-killed the 512 MB free instance mid-request (the browser
    # saw a 502 after parsing for minutes). Parsing itself must never block
    # the event loop either.
    max_lines = (tool.get("input") or {}).get("max_lines")
    staged = await run_in_threadpool(
        stage_input,
        input_text=input_text,
        file=file,
        input_column=input_column,
        max_lines=max_lines,
    )

    needed = staged.row_count
    # The engine must clean the column that actually exists: staging never
    # adds one, so a missing header falls back to the file's first column.
    input_column = staged.input_column

    try:
        # Credit check (one credit per record for Phase 1 tools).
        from app.services import billing as billing_service

        plan = None
        sub = billing_service.active_subscription(db, org.id)
        if sub:
            plan = db.get(Plan, sub.plan_id)
        credit = billing_service.ensure_credits(db, org.id, plan)
        if credit.available < needed:
            raise AppError(
                f"This job needs {needed} credits but only {credit.available} are available. "
                "Upgrade your plan or wait for the next billing period.",
                code="insufficient_credits",
                status_code=402,
            )

        if project_id:
            project = db.get(Project, project_id)
            if not project or project.organization_id != org.id:
                raise NotFound("Project not found.")

        job = create_job(
            db,
            organization_id=org.id,
            tool=tool_id,
            input_path=staged.path,
            row_count=needed,
            config={**tool_config, "input_column": input_column},
            name=f"{tool['name']} · {needed} records",
            project_id=project_id,
            created_by=membership.user_id,
        )
        audit(
            db,
            action="job.created",
            organization_id=org.id,
            actor_user_id=membership.user_id,
            target_type="processing_job",
            target_id=job.id,
            metadata={"tool": tool_id, "records": needed},
        )
        db.commit()
    except BaseException:
        # Never leak the staging file when the request is rejected (402/404).
        discard_staged(staged.path)
        raise

    background_tasks.add_task(_run_job_background, job.id)
    return RunToolOut(job=JobOut.model_validate(job), message=f"Processing {needed} records.")


@router.get("/jobs", response_model=JobListOut)
def list_jobs(
    db: DbDep,
    pair: CurrentOrg,
    tool: str | None = Query(default=None),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> JobListOut:
    _, org = pair
    stmt = select(ProcessingJob).where(ProcessingJob.organization_id == org.id)
    count_stmt = select(func.count()).select_from(ProcessingJob).where(
        ProcessingJob.organization_id == org.id
    )
    if tool:
        stmt = stmt.where(ProcessingJob.tool == tool)
        count_stmt = count_stmt.where(ProcessingJob.tool == tool)
    total = db.execute(count_stmt).scalar_one()
    jobs = db.execute(
        stmt.order_by(ProcessingJob.created_at.desc()).limit(limit).offset(offset)
    ).scalars().all()
    return JobListOut(items=[JobOut.model_validate(j) for j in jobs], total=total)


def _get_owned_job(db, pair, job_id: str) -> ProcessingJob:
    _, org = pair
    job = db.get(ProcessingJob, job_id)
    if not job or job.organization_id != org.id:
        raise NotFound("Job not found.")
    return job


@router.get("/jobs/{job_id}", response_model=JobOut)
def get_job(job_id: str, db: DbDep, pair: CurrentOrg) -> JobOut:
    return JobOut.model_validate(_get_owned_job(db, pair, job_id))


@router.post("/jobs/{job_id}/cancel", response_model=JobOut)
def cancel(job_id: str, db: DbDep, pair: CurrentOrg) -> JobOut:
    job = _get_owned_job(db, pair, job_id)
    job = cancel_job(db, job)
    return JobOut.model_validate(job)


@router.get("/jobs/{job_id}/results")
def job_results(
    job_id: str,
    db: DbDep,
    pair: CurrentOrg,
    limit: int = Query(default=100, ge=1, le=1000),
    offset: int = Query(default=0, ge=0),
) -> dict:
    """Return rows of a completed job's output for the results table."""
    job = _get_owned_job(db, pair, job_id)
    if job.status != "completed":
        raise AppError("Job has not completed yet.", code="job_not_ready")
    if not job.output_file_id:
        # Completed with no output (e.g. zero rows): honest empty result,
        # never a 404 — the UI polls this endpoint until it succeeds.
        return {"total": 0, "items": [], "columns": []}

    try:
        cfg = json.loads(job.config or "{}")
    except (TypeError, ValueError):
        cfg = {}

    # Legacy (small) jobs keep their typed JSON output. Streamed jobs only
    # write CSV: reading a 1M-row JSON array into RAM is another OOM, so
    # paginate straight from the CSV instead.
    if not cfg.get("_streamed"):
        path = ensure_local(f"outputs/{job.id}.json")
        if path is not None:
            with open(path, encoding="utf-8") as fh:
                rows = json.load(fh)
            return {
                "total": len(rows),
                "items": rows[offset : offset + limit],
                "columns": list(rows[0].keys()) if rows else [],
            }

    csv_path = ensure_local(f"outputs/{job.id}.csv")
    if csv_path is None:
        raise NotFound("Output file missing.")

    total = int(cfg.get("_result_rows") or job.processed_records or 0)
    items: list[dict] = []
    columns: list[str] = []
    with open(csv_path, newline="", encoding="utf-8-sig") as fh:
        reader = csv.DictReader(fh)
        columns = list(reader.fieldnames or [])
        skipped = 0
        for row in reader:
            if skipped < offset:
                skipped += 1
                continue
            items.append(dict(row))
            if len(items) >= limit:
                break
    return {"total": total, "items": items, "columns": columns}


@router.get("/jobs/{job_id}/download")
def download(
    job_id: str,
    db: DbDep,
    pair: CurrentOrg,
    format: str = Query(default="csv", pattern="^(csv|json|xlsx)$"),
):
    job = _get_owned_job(db, pair, job_id)
    if job.status != "completed":
        raise AppError("Job has not completed yet.", code="job_not_ready")
    if not job.output_file_id:
        raise AppError("No output available for this job.", code="no_output")

    base = os.path.join(settings.STORAGE_DIR, "outputs", job.id)
    if format == "json":
        path = ensure_local(f"outputs/{job.id}.json")
        if path is not None:
            return FileResponse(
                path,
                filename=f"{job.tool}-{job.id[:8]}.json",
                media_type="application/json",
            )
        # Streamed job: build the JSON array from the CSV on the fly so a
        # 1M-row output never has to exist as one Python object.
        csv_path = ensure_local(f"outputs/{job.id}.csv")
        if csv_path is None:
            raise NotFound("Output file missing.")
        return StreamingResponse(
            _csv_as_json_array(csv_path),
            media_type="application/json",
            headers={
                "Content-Disposition": (
                    f'attachment; filename="{job.tool}-{job.id[:8]}.json"'
                )
            },
        )

    csv_path = ensure_local(f"outputs/{job.id}.csv")
    if csv_path is None:
        raise NotFound("Output file missing.")

    if format == "csv":
        return FileResponse(
            csv_path,
            filename=f"{job.tool}-{job.id[:8]}.csv",
            media_type="text/csv",
        )

    # xlsx conversion via openpyxl. Excel caps a sheet at 1,048,576 rows
    # (1,048,575 plus the header); CSV/JSON have no such limit.
    if (job.processed_records or 0) > 1_048_575:
        raise AppError(
            "Excel supports at most 1,048,575 data rows. Download CSV or JSON "
            "for this job.",
            code="xlsx_row_limit",
            status_code=400,
        )
    try:
        from openpyxl import Workbook
    except ImportError as exc:
        raise AppError("Excel export requires the openpyxl package.") from exc

    # write_only streams rows to disk; the normal Workbook keeps every cell
    # object in memory and would OOM on large outputs.
    wb = Workbook(write_only=True)
    ws = wb.create_sheet("Results")
    with open(csv_path, newline="", encoding="utf-8-sig") as fh:
        for row in csv.reader(fh):
            ws.append(row)
    xlsx_path = f"{base}.xlsx"
    wb.save(xlsx_path)
    return FileResponse(
        xlsx_path,
        filename=f"{job.tool}-{job.id[:8]}.xlsx",
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )
