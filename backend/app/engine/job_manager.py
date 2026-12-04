"""Job manager: batching, leasing, retries, progress and result merging.

Phase 1 runs jobs via FastAPI BackgroundTasks in-process. The same tables
and lifecycle are later driven by distributed ARQ workers (Phase 6)
without schema changes.
"""
from __future__ import annotations

import csv
import gzip
import io
import json
import logging
import os
import socket
import traceback
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.object_store import get_store
from app.engine.pipeline import build_pipeline
from app.models import (
    FileObject,
    ProcessingJob,
    ProcessingTask,
    TaskAttempt,
    UsageCredit,
    Worker,
)


logger = logging.getLogger(__name__)


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def get_or_create_worker(db: Session) -> Worker:
    hostname = socket.gethostname()
    name = f"inproc-{hostname}"
    worker = db.execute(select(Worker).where(Worker.name == name)).scalar_one_or_none()
    if not worker:
        worker = Worker(name=name, hostname=hostname, capacity=settings.BATCH_SIZE)
        db.add(worker)
        db.commit()
        db.refresh(worker)
    worker.last_heartbeat = utcnow()
    worker.status = "online"
    db.commit()
    return worker


def create_job(
    db: Session,
    *,
    organization_id: str,
    tool: str,
    rows: list[dict[str, Any]] | None = None,
    config: dict[str, Any],
    name: str | None = None,
    project_id: str | None = None,
    created_by: str | None = None,
    input_path: str | None = None,
    row_count: int | None = None,
) -> ProcessingJob:
    """Create a job, split rows into batches and queue tasks.

    Two modes:

    * ``input_path`` — a streamed staging file (JSONL). Only the path and
      the row count are stored; tasks are not used and the engine streams
      the file in bounded batches. This is what makes 1M-row uploads fit in
      512 MB of RAM and keeps Postgres from holding ~200 MB of payloads.
    * ``rows`` — legacy in-memory batches (small inputs, tests).
    """
    staged = input_path is not None
    total_rows = int(row_count or 0) if staged else len(rows or [])

    # Sanitize batch_size: a bad client value (0, negative, non-numeric)
    # must never create a job with zero tasks — that would "complete"
    # instantly with no output file and break /results.
    try:
        batch_size = int(config.get("batch_size") or settings.BATCH_SIZE)
    except (TypeError, ValueError):
        batch_size = settings.BATCH_SIZE
    batch_size = max(1, batch_size)

    job_config = dict(config)
    if staged:
        job_config["_input_path"] = input_path
        job_config["_streamed"] = True

    job = ProcessingJob(
        organization_id=organization_id,
        project_id=project_id,
        tool=tool,
        name=name or f"{tool} job",
        status="queued",
        config=json.dumps(job_config, default=str),
        total_records=total_rows,
        batch_count=(
            (total_rows + batch_size - 1) // batch_size if total_rows else 0
        ),
        created_by=created_by,
    )
    db.add(job)
    db.flush()

    if not staged:
        for seq, start in enumerate(range(0, total_rows, batch_size)):
            chunk = (rows or [])[start : start + batch_size]
            db.add(
                ProcessingTask(
                    job_id=job.id,
                    sequence=seq,
                    status="pending",
                    idempotency_key=f"{job.id}:{seq}",
                    payload=json.dumps(chunk, default=str),
                    max_attempts=3,
                )
            )
    db.commit()
    db.refresh(job)
    return job


def _pending_passes(tasks: list[ProcessingTask], max_passes: int = 3):
    """Yield pending tasks, re-offering retryable ones on later passes."""
    for _ in range(max_passes):
        yielded = False
        for task in tasks:
            if task.status == "pending":
                yielded = True
                yield task
        if not yielded:
            return


def run_job(db: Session, job_id: str) -> None:
    """Execute all pending tasks of a job sequentially, then merge results."""
    job = db.get(ProcessingJob, job_id)
    if not job or job.status in ("completed", "failed", "canceled"):
        return

    worker = get_or_create_worker(db)
    job.status = "running"
    job.started_at = utcnow()
    db.commit()

    from app.engine.processors import get_processor

    processor_name = config_get(job, "processor", None)
    processor = get_processor(processor_name) if processor_name else None
    job_config: dict[str, Any] = json.loads(job.config or "{}")

    # Streamed (disk-staged) jobs: never create per-batch DB payloads or
    # hold the merged output in RAM — both OOM-killed the 512 MB host.
    staged_path = job_config.get("_input_path")
    if staged_path:
        _run_staged_job(db, job, processor, job_config, str(staged_path))
        return

    pipeline = (
        None
        if processor is not None
        else build_pipeline(
            config_get(job, "operations", []),
            config_get(job, "operation_configs", {}),
        )
    )
    # Off by default: the cleaned value overwrites `input_column` and no
    # extra columns are emitted unless the user opts in.
    include_report = bool(config_get(job, "include_report", False))

    merged_rows: list[dict[str, Any]] = []
    task_stmt = (
        select(ProcessingTask)
        .where(ProcessingTask.job_id == job_id)
        .order_by(ProcessingTask.sequence.asc())
    )
    tasks = db.execute(task_stmt).scalars().all()
    total = max(len(tasks), 1)

    # ---- title extraction progress tracking (for job-title-extractor) ----
    # Count total input rows across all tasks, and track how many have
    # been successfully processed (i.e. produced a non-empty Primary Title).
    total_input_rows: int = 0
    for t in tasks:
        try:
            total_input_rows += len(json.loads(t.payload or "[]"))
        except (json.JSONDecodeError, TypeError):
            total_input_rows += 0
    extracted_titles: int = 0
    processed_input_rows: int = 0

    try:
        for task in _pending_passes(tasks, max_passes=3):
            # Job cancellation check between batches.
            db.refresh(job)
            if job.status == "canceled":
                if task.status in ("pending", "leased"):
                    task.status = "canceled"
                    db.commit()
                continue

            attempt = TaskAttempt(
                task_id=task.id,
                attempt_no=task.attempts + 1,
                worker_id=worker.id,
                status="running",
                started_at=utcnow(),
            )
            db.add(attempt)
            task.status = "leased"
            task.attempts += 1
            task.lease_until = utcnow() + timedelta(minutes=5)
            task.worker_id = worker.id
            db.commit()

            started = utcnow()
            rows: list[dict[str, Any]] = []
            try:
                rows = json.loads(task.payload or "[]")
                results = []
                # A processor may expose `process_batch(rows, config)` to take
                # a whole task payload at once. I/O-bound processors (e.g.
                # english_translate) need this: one batched HTTP call instead
                # of one request per record.
                batch_fn = getattr(processor, "process_batch", None) if processor else None
                if batch_fn is not None:
                    produced = batch_fn(rows, job_config)
                    if isinstance(produced, list):
                        results.extend(produced)
                    else:
                        results.append(produced)
                    processed_input_rows += len(rows)
                else:
                    for row in rows:
                        processed_input_rows += 1
                        if processor is not None:
                            # Whole-row processor (e.g. website contact finder):
                            # one record in -> one record out, or a list of
                            # records (business finder: one location -> N rows).
                            produced = processor(row, job_config)
                            if isinstance(produced, list):
                                results.extend(produced)
                            else:
                                results.append(produced)
                            # Track title extraction progress: if the output
                            # contains a non-empty "Primary Title", count it.
                            if processor.__name__.startswith("process_job_title"):
                                primary_title = produced.get("Primary Title") if isinstance(produced, dict) else ""
                                if primary_title and str(primary_title).strip():
                                    extracted_titles += 1
                            continue
                        input_col = config_get(job, "input_column", "value")
                        value = row.get(input_col, row)
                        outcome = pipeline.run(value)
                        new_row = dict(row)
                        # The result overwrites the input column in place — no
                        # extra output column; only the quality report columns
                        # below are added.
                        new_row[input_col] = outcome.value
                        if include_report:
                            new_row["_quality_before"] = outcome.quality_before
                            new_row["_quality_after"] = outcome.quality_after
                            new_row["_recommendations"] = "; ".join(outcome.recommendations)
                        results.append(new_row)
                        # Track general progress per row regardless of processor type
                        extracted_titles += 0  # placeholder for future use
                        continue
                task.result = json.dumps(results, default=str)
                task.status = "succeeded"
                task.error = None
                merged_rows.extend(results)
                attempt.status = "succeeded"
                # Increment per succeeded task — never re-sum every task's
                # result JSON here: that is O(n²) and a 1M-row job (2,000
                # tasks) would re-parse ~2M JSON blobs just for progress.
                job.processed_records += len(results)
            except Exception as exc:  # noqa: BLE001 - task-level isolation
                db.rollback()
                task.error = f"{type(exc).__name__}: {exc}"
                attempt.status = "failed"
                attempt.error = traceback.format_exc()[-2000:]
                if task.attempts >= task.max_attempts:
                    task.status = "failed"
                    job.failed_records += len(rows)
                else:
                    task.status = "pending"  # retried on the next pass
                    task.lease_until = None
            finally:
                attempt.finished_at = utcnow()
                attempt.duration_ms = int((utcnow() - started).total_seconds() * 1000)
                db.add(attempt)
                db.commit()

            # ---- update progress based on both task completion AND title extraction ----
            done = sum(1 for t in tasks if t.status in ("succeeded", "failed", "canceled"))
            task_progress = round(done / total * 100, 1) if total > 0 else 0.0

            # Row-level progress: how many of the total input rows have been processed so far
            row_progress = round(processed_input_rows / total_input_rows * 50, 1) if total_input_rows > 0 else 0.0
            # Title-level progress: how many titles have been extracted so far (capped at 50% of the progress bar)
            title_progress = round(extracted_titles / max(1, total_input_rows) * 50, 1) if total_input_rows > 0 else 0.0

            # Overall progress is the max of task progress and the combined row+title progress
            job.progress = max(task_progress, row_progress + title_progress)
            # processed_records was incremented per succeeded task above; the
            # final exact recount happens once after the loop.

            # Also store the raw extracted_titles count where the frontend can read it
            # We use the job's "config" field to pass this metadata, since there's no
            # dedicated column in the ProcessingJob model for it.
            try:
                jcfg = json.loads(job.config or "{}")
                jcfg["_extracted_titles"] = extracted_titles
                jcfg["_total_input_rows"] = total_input_rows
                job.config = json.dumps(jcfg, default=str)
            except (TypeError, ValueError):
                pass

            db.commit()

        done = sum(1 for t in tasks if t.status in ("succeeded", "failed", "canceled"))
        job.progress = 100.0
        job.processed_records = sum(
            len(json.loads(t.result or "[]")) for t in tasks if t.status == "succeeded"
        )
        # Ensure the final title count is preserved
        try:
            jcfg = json.loads(job.config or "{}")
            jcfg["_extracted_titles"] = extracted_titles
            jcfg["_total_input_rows"] = total_input_rows
            job.config = json.dumps(jcfg, default=str)
        except (TypeError, ValueError):
            pass
        db.commit()

        # ---- merge & report ----
        db.refresh(job)
        if job.status == "canceled":
            job.finished_at = utcnow()
            db.commit()
            return

        failed = sum(1 for t in tasks if t.status == "failed")
        job.finished_at = utcnow()
        job.processed_records = sum(
            len(json.loads(t.result or "[]")) for t in tasks if t.status == "succeeded"
        )

        if failed and not merged_rows:
            job.status = "failed"
            job.error = "All batches failed."
            db.commit()
        else:
            # Write the output BEFORE flipping status, and commit both in one
            # go: a poller must never observe "completed" while output_file_id
            # is still NULL. (The B2 mirror takes a second, and /results +
            # /download both key off output_file_id — racing them returned
            # empty results / "no_output" on the live deployment.)
            output_file = _write_output(db, job, merged_rows)
            job.output_file_id = output_file.id
            job.status = "completed"
            job.progress = 100.0
            if merged_rows:
                _consume_credits(db, job)
            db.commit()
    except Exception as exc:  # noqa: BLE001 - job-level failure
        db.rollback()
        job = db.get(ProcessingJob, job_id)
        job.status = "failed"
        job.error = f"{type(exc).__name__}: {exc}"
        job.finished_at = utcnow()
        db.commit()


def _apply_rows(
    processor: Any,
    pipeline: Any,
    batch_fn: Any,
    rows: list[dict[str, Any]],
    job_config: dict[str, Any],
    include_report: bool,
    input_column: str,
) -> tuple[list[dict[str, Any]], int]:
    """Process one bounded batch; return (output rows, failed input rows)."""
    if processor is None:
        out: list[dict[str, Any]] = []
        failed = 0
        for row in rows:
            try:
                outcome = pipeline.run(row.get(input_column, row))
            except Exception:  # noqa: BLE001 - isolate one record
                failed += 1
                continue
            new_row = dict(row)
            # Same contract as the legacy path: overwrite the input column
            # in place, keep the quality-report columns.
            new_row[input_column] = outcome.value
            if include_report:
                new_row["_quality_before"] = outcome.quality_before
                new_row["_quality_after"] = outcome.quality_after
                new_row["_recommendations"] = "; ".join(outcome.recommendations)
            out.append(new_row)
        return out, failed

    if batch_fn is not None:
        try:
            produced = batch_fn(rows, job_config)
            return (
                list(produced) if isinstance(produced, list) else [produced]
            ), 0
        except Exception:  # noqa: BLE001 - fall back to per-row isolation
            # One poisoned record must not fail a whole 1,000-row batch of
            # a 1M-row job.
            pass

    out = []
    failed = 0
    for row in rows:
        try:
            produced = processor(row, job_config)
        except Exception:  # noqa: BLE001 - isolate one record
            failed += 1
            continue
        if isinstance(produced, list):
            out.extend(produced)
        else:
            out.append(produced)
    return out, failed


def _run_staged_job(
    db: Session,
    job: ProcessingJob,
    processor: Any,
    job_config: dict[str, Any],
    input_path: str,
) -> None:
    """Execute a job whose input is a disk staging file (JSON Lines).

    Memory stays proportional to one batch: rows are read line by line and
    results are appended to the CSV immediately. Nothing is written to
    ``processing_tasks.payload``/``result`` — a 1M-row job used to put
    hundreds of MB there and in ``merged_rows``.
    """
    pipeline = None
    if processor is None:
        pipeline = build_pipeline(
            job_config.get("operations", []),
            job_config.get("operation_configs", {}),
        )
    batch_fn = (
        getattr(processor, "process_batch", None)
        if processor is not None
        else None
    )
    include_report = bool(job_config.get("include_report", False))
    input_column = job_config.get("input_column") or "value"

    try:
        batch_size = int(job_config.get("batch_size") or settings.BATCH_SIZE)
    except (TypeError, ValueError):
        batch_size = settings.BATCH_SIZE
    batch_size = min(max(1, batch_size), 10_000)

    total = max(int(job.total_records or 0), 1)
    out_dir = os.path.join(settings.STORAGE_DIR, "outputs")
    os.makedirs(out_dir, exist_ok=True)
    csv_path = os.path.join(out_dir, f"{job.id}.csv")

    fh = None
    writer = None
    seen = 0
    produced_count = 0
    failed = 0
    cancelled = False

    def flush(batch_rows: list[dict[str, Any]]) -> None:
        nonlocal fh, writer, produced_count, failed
        results, batch_failed = _apply_rows(
            processor,
            pipeline,
            batch_fn,
            batch_rows,
            job_config,
            include_report,
            input_column,
        )
        failed += batch_failed
        if not results:
            return
        if writer is None:
            fieldnames: list[str] = []
            for result in results:
                for key in result:
                    if key not in fieldnames:
                        fieldnames.append(key)
            if not fieldnames:
                return
            fh = open(csv_path, "w", newline="", encoding="utf-8-sig")
            writer = csv.DictWriter(
                fh, fieldnames=fieldnames, extrasaction="ignore"
            )
            writer.writeheader()
        writer.writerows(results)
        produced_count += len(results)

    try:
        with gzip.open(input_path, "rt", encoding="utf-8") as src:
            batch: list[dict[str, Any]] = []
            for line in src:
                if not line.strip():
                    continue
                try:
                    row = json.loads(line)
                except json.JSONDecodeError:
                    failed += 1
                    continue
                batch.append(row)
                seen += 1
                if len(batch) >= batch_size:
                    flush(batch)
                    batch = []
                    db.refresh(job)
                    if job.status == "canceled":
                        cancelled = True
                        break
                    job.processed_records = produced_count
                    job.failed_records = failed
                    job.progress = min(
                        99.9, round(seen / total * 100, 1)
                    )
                    db.commit()
            if batch and not cancelled:
                flush(batch)
    except Exception as exc:  # noqa: BLE001 - job-level failure
        db.rollback()
        job = db.get(ProcessingJob, job.id)
        job.status = "failed"
        job.error = f"{type(exc).__name__}: {exc}"
        job.finished_at = utcnow()
        db.commit()
        return
    finally:
        if fh is not None:
            fh.close()
        try:
            os.unlink(input_path)
        except OSError:
            pass

    job = db.get(ProcessingJob, job.id)
    db.refresh(job)
    job.processed_records = produced_count
    job.failed_records = failed
    job.finished_at = utcnow()

    if cancelled or job.status == "canceled":
        # Canceled in the last batch window: never resurrect the job.
        job.status = "canceled"
        job.progress = min(float(job.progress or 0.0), 99.9)
        job.finished_at = utcnow()
        db.commit()
        try:
            os.unlink(csv_path)
        except OSError:
            pass
        return

    # Finalization is the phase that used to strand jobs: B2 upload, credit
    # accounting and the final commit were outside every try/except, so a
    # single 503 from object storage left the job `running` at 99.9%
    # forever and an in-flight cancel was overwritten by `completed`.
    # Everything below has a terminal path now, and cancellation is
    # re-checked after the (possibly slow) remote upload.
    job.progress = 100.0
    try:
        output_file = None
        if produced_count and os.path.exists(csv_path):
            output_file = _register_csv_output(db, job, csv_path)

        # The upload may take seconds/minutes; a user may have canceled in
        # the meantime. Read the committed status (a full refresh would drop
        # the processed/failed counters still pending in this session).
        committed_status = db.execute(
            select(ProcessingJob.status).where(ProcessingJob.id == job.id)
        ).scalar_one_or_none()
        if committed_status == "canceled":
            job.status = "canceled"
            job.progress = min(float(job.progress or 0.0), 99.9)
            job.finished_at = utcnow()
            db.commit()
            try:
                os.unlink(csv_path)
            except OSError:
                pass
            return

        if output_file is not None:
            job.output_file_id = output_file.id
        else:
            job.output_file_id = None

        # Keep the result count for /results and drop the staging path now
        # that the file is gone.
        try:
            cfg = json.loads(job.config or "{}")
        except (TypeError, ValueError):
            cfg = {}
        cfg["_result_rows"] = produced_count
        cfg.pop("_input_path", None)
        job.config = json.dumps(cfg, default=str)
        job.status = "completed"
        job.error = None
        _consume_credits(db, job)
        db.commit()
    except Exception as exc:  # noqa: BLE001 - must never leave `running`
        db.rollback()
        job = db.get(ProcessingJob, job.id)
        if job.status == "canceled":
            job.finished_at = utcnow()
            db.commit()
            return
        job.status = "failed"
        job.progress = min(float(job.progress or 0.0), 99.9)
        job.error = f"Output finalization failed: {type(exc).__name__}: {exc}"
        job.finished_at = utcnow()
        db.commit()


def _register_csv_output(
    db: Session, job: ProcessingJob, csv_path: str
) -> FileObject:
    """Register a streamed CSV output (and mirror it to B2 when enabled)."""
    key = f"outputs/{job.id}.csv"
    existing = db.execute(
        select(FileObject).where(FileObject.storage_key == key)
    ).scalar_one_or_none()
    if existing:
        return existing

    store = get_store()
    if store.remote:
        try:
            store.upload(csv_path, key)
        except Exception as exc:  # noqa: BLE001 - local output is still valid
            # B2 intermittently answers 503 after its own retries. Do not
            # fail a job whose rows are already on disk: the local CSV still
            # serves /results and /download for this instance. Log it so the
            # storage hiccup is visible instead of silent.
            logger.warning(
                "object store mirror failed for %s: %s (serving local output)",
                key,
                exc,
            )

    fo = FileObject(
        organization_id=job.organization_id,
        project_id=job.project_id,
        filename=f"{job.tool}-{job.id[:8]}.csv",
        storage_key=key,
        content_type="text/csv",
        size_bytes=os.path.getsize(csv_path),
        kind="output",
        scan_status="clean",
        created_by=job.created_by,
    )
    db.add(fo)
    db.commit()
    db.refresh(fo)
    return fo


def config_get(job: ProcessingJob, key: str, default: Any) -> Any:
    try:
        return json.loads(job.config or "{}").get(key, default)
    except (json.JSONDecodeError, TypeError):
        return default


def _write_output(
    db: Session, job: ProcessingJob, rows: list[dict[str, Any]]
) -> FileObject:
    """Persist merged results as CSV + JSON and register the file."""
    out_dir = os.path.join(settings.STORAGE_DIR, "outputs")
    os.makedirs(out_dir, exist_ok=True)
    base = os.path.join(out_dir, job.id)

    # CSV
    fieldnames: list[str] = []
    for row in rows:
        for key in row:
            if key not in fieldnames:
                fieldnames.append(key)
    csv_path = f"{base}.csv"
    with open(csv_path, "w", newline="", encoding="utf-8-sig") as fh:
        writer = csv.DictWriter(fh, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)

    # JSON
    json_path = f"{base}.json"
    with open(json_path, "w", encoding="utf-8") as fh:
        json.dump(rows, fh, ensure_ascii=False, indent=2, default=str)

    size = os.path.getsize(csv_path) + os.path.getsize(json_path)
    existing = db.execute(
        select(FileObject).where(FileObject.storage_key == f"outputs/{job.id}.csv")
    ).scalar_one_or_none()
    if existing:
        return existing

    # Mirror to the durable backend (e.g. Backblaze B2) so downloads keep
    # working after the host wipes its ephemeral filesystem. A failure here
    # fails the job loudly: files that cannot be downloaded later are not
    # real outputs.
    store = get_store()
    if store.remote:
        store.upload(csv_path, f"outputs/{job.id}.csv")
        store.upload(json_path, f"outputs/{job.id}.json")

    fo = FileObject(
        organization_id=job.organization_id,
        project_id=job.project_id,
        filename=f"{job.tool}-{job.id[:8]}.csv",
        storage_key=f"outputs/{job.id}.csv",
        content_type="text/csv",
        size_bytes=size,
        kind="output",
        scan_status="clean",
        created_by=job.created_by,
    )
    db.add(fo)
    db.commit()
    db.refresh(fo)
    return fo


def _consume_credits(db: Session, job: ProcessingJob) -> None:
    today = utcnow().date()
    credit = db.execute(
        select(UsageCredit).where(
            UsageCredit.organization_id == job.organization_id,
            UsageCredit.period_start <= today,
            UsageCredit.period_end >= today,
        )
    ).scalars().first()
    try:
        job_config = json.loads(job.config or "{}")
    except (TypeError, ValueError):
        job_config = {}
    # 1:N tools declare bill_per_input: one credit per submitted record,
    # matching the pre-flight check at submission. Everything else bills
    # per processed output row (equal to input rows for 1:1 tools).
    if job_config.get("bill_per_input"):
        cost = max(1, job.total_records)
    else:
        cost = max(1, job.processed_records)
    if credit and credit.available >= cost:
        credit.consumed += cost
        job.credits_consumed = cost


def recover_interrupted_jobs(db: Session) -> int:
    """Fail queued/running jobs left behind by a previous process.

    Jobs execute as in-process background tasks, so a deploy, free-plan
    spin-down or crash kills them. Without this, the row stays `running`
    forever at 99.9% and /results + /download reject it. Called once at
    startup, before the app accepts traffic.
    """
    jobs = (
        db.execute(
            select(ProcessingJob).where(
                ProcessingJob.status.in_(["queued", "running"])
            )
        )
        .scalars()
        .all()
    )
    if not jobs:
        return 0
    for job in jobs:
        job.status = "failed"
        job.progress = min(float(job.progress or 0.0), 99.9)
        job.error = (
            "Interrupted by a server restart before completion. "
            "Please run the job again."
        )
        job.finished_at = utcnow()
    db.commit()
    return len(jobs)


def cancel_job(db: Session, job: ProcessingJob) -> ProcessingJob:
    if job.status in ("completed", "failed"):
        return job
    job.status = "canceled"
    for task in db.execute(
        select(ProcessingTask).where(
            ProcessingTask.job_id == job.id,
            ProcessingTask.status.in_(["pending", "leased"]),
        )
    ).scalars():
        task.status = "canceled"
    job.finished_at = utcnow()
    db.commit()
    db.refresh(job)
    return job
