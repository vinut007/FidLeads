"""Best-effort system health snapshot for the admin System page.

Reports what we can actually read on this host (nothing is fabricated):

- **Database**: liveness (`SELECT 1`), dialect, size in bytes (Postgres
  `pg_database_size`, or the SQLite file), and table count where knowable.
- **Storage**: object-store backend + local upload/output dir size + file
  count under `settings.STORAGE_DIR`.
- **CPU**: logical core count, load average (1/5/15m, Unix only),
  process CPU seconds used.
- **RAM**: total/available host memory read from `/proc/meminfo`
  (Linux; `None` when not readable — e.g. Windows dev).

Every field is `null` when it cannot be determined; nothing raises.
"""
from __future__ import annotations

import os

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.config import settings


def _meminfo() -> tuple[int | None, int | None]:
    """(total_bytes, available_bytes) from /proc/meminfo, or (None, None)."""
    try:
        info: dict[str, int] = {}
        with open("/proc/meminfo", encoding="ascii") as fh:
            for line in fh:
                parts = line.split(":", 1)
                if len(parts) != 2:
                    continue
                num = parts[1].strip().split()
                if num and num[0].isdigit():
                    info[parts[0].strip()] = int(num[0]) * 1024  # kB -> bytes
        return info.get("MemTotal"), info.get("MemAvailable")
    except Exception:  # noqa: BLE001 - not Linux / not readable
        return None, None


def _load_avg() -> list[float] | None:
    try:
        return list(os.getloadavg())
    except (OSError, AttributeError):
        return None


def _proc_cpu_seconds() -> float | None:
    try:
        t = os.times()
        return round(t.user + t.system, 3)
    except Exception:  # noqa: BLE001
        return None


def _dir_stats(path: str) -> tuple[int, int]:
    """(total_bytes, file_count) under `path`, best effort."""
    total = 0
    count = 0
    try:
        for root, _dirs, files in os.walk(path):
            for name in files:
                try:
                    total += os.path.getsize(os.path.join(root, name))
                    count += 1
                except OSError:
                    continue
    except Exception:  # noqa: BLE001
        pass
    return total, count


def _database_health(db: Session) -> dict:
    dialect = db.bind.dialect.name if db.bind is not None else "unknown"  # type: ignore[union-attr]
    ok = False
    detail = None
    try:
        db.execute(text("SELECT 1"))
        ok = True
    except Exception as exc:  # noqa: BLE001
        detail = str(exc)[:300]

    size_bytes: int | None = None
    table_count: int | None = None
    try:
        if dialect == "postgresql":
            size_bytes = db.execute(text("SELECT pg_database_size(current_database())")).scalar()
            table_count = db.execute(
                text("SELECT count(*) FROM information_schema.tables WHERE table_schema = 'public'")
            ).scalar()
        elif dialect == "sqlite":
            db_path = str(db.bind.url.database) if db.bind is not None else ""  # type: ignore[union-attr]
            if db_path and db_path != ":memory:" and os.path.exists(db_path):
                size_bytes = os.path.getsize(db_path)
            table_count = db.execute(
                text("SELECT count(*) FROM sqlite_master WHERE type = 'table'")
            ).scalar()
    except Exception:  # noqa: BLE001
        pass

    return {
        "ok": ok,
        "dialect": dialect,
        "size_bytes": int(size_bytes) if size_bytes is not None else None,
        "table_count": int(table_count) if table_count is not None else None,
        "error": detail,
    }


def snapshot(db: Session) -> dict:
    mem_total, mem_available = _meminfo()
    storage_root = settings.STORAGE_DIR
    storage_bytes, storage_files = _dir_stats(storage_root)
    load = _load_avg()

    return {
        "database": _database_health(db),
        "storage": {
            "backend": (settings.STORAGE_BACKEND or "local"),
            "path": storage_root,
            "used_bytes": storage_bytes,
            "file_count": storage_files,
        },
        "cpu": {
            "logical_cores": os.cpu_count(),
            "load_avg_1": load[0] if load else None,
            "load_avg_5": load[1] if load else None,
            "load_avg_15": load[2] if load else None,
            "process_cpu_seconds": _proc_cpu_seconds(),
        },
        "memory": {
            "total_bytes": mem_total,
            "available_bytes": mem_available,
            "used_bytes": (mem_total - mem_available) if (mem_total is not None and mem_available is not None) else None,
        },
    }
