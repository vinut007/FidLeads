"""Best-effort system health snapshot for the admin System page.

Reports what we can actually read on this host (nothing is fabricated):

- **Database**: liveness (`SELECT 1`), dialect, size in bytes (Postgres
  `pg_database_size`, or the SQLite file), and table count where knowable.
- **Storage**: object-store backend + local upload/output dir size + file
  count under `settings.STORAGE_DIR`.
- **CPU**: host logical core count, load average (1/5/15m, Unix only),
  process CPU seconds used. A container may have a smaller/fractional
  quota than the host core count (not inferred).
- **RAM**: **container** scope first — cgroup v2 (`memory.max` /
  `memory.current`) or v1 (`memory.limit_in_bytes` / `memory.usage_in_bytes`);
  on a Render Free 512 MB container `total_bytes` is ~512 MB, NOT the
  host's RAM. Falls back to `/proc/meminfo` **host** totals when no
  container limit exists; `scope` says which. `host_*` always carries
  the host numbers too.

Every field is `null` when it cannot be determined; nothing raises.
"""
from __future__ import annotations

import os

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.config import settings


def _read_int_file(path: str) -> int | None:
    try:
        with open(path, encoding="ascii") as fh:
            raw = fh.read().strip()
    except (OSError, ValueError):
        return None
    if raw == "max" or not raw.isdigit():
        return None
    return int(raw)


# cgroup v1 reports "no limit" as a near-maximum sentinel; anything this big
# is effectively unlimited, not a real 8-exabyte container.
_UNLIMITED_CGROUP = 1 << 60


def _cgroup_memory() -> tuple[int | None, int | None]:
    """(limit_bytes, current_bytes) from cgroups, or (None, None).

    Container limits live in cgroups, NOT /proc/meminfo — inside a
    512 MB container on a 31 GB host, /proc/meminfo shows host RAM.
    """
    # cgroup v2
    limit = _read_int_file("/sys/fs/cgroup/memory.max")
    current = _read_int_file("/sys/fs/cgroup/memory.current")
    if limit is not None or current is not None:
        return (None if limit is None or limit >= _UNLIMITED_CGROUP else limit), current
    # cgroup v1
    limit = _read_int_file("/sys/fs/cgroup/memory/memory.limit_in_bytes")
    current = _read_int_file("/sys/fs/cgroup/memory/memory.usage_in_bytes")
    if limit is not None or current is not None:
        return (None if limit is None or limit >= _UNLIMITED_CGROUP else limit), current
    return None, None


def _meminfo() -> tuple[int | None, int | None]:
    """(total_bytes, available_bytes) from /proc/meminfo (HOST), or (None, None)."""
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
    host_total, host_available = _meminfo()
    cg_limit, cg_current = _cgroup_memory()

    # Container limits win over host totals when present. Scope is honest.
    if cg_limit is not None:
        scope = "container"
        mem_total = cg_limit
        mem_used = cg_current if cg_current is not None else None
        mem_available = (mem_total - mem_used) if mem_used is not None else None
    else:
        scope = "host"
        mem_total = host_total
        mem_available = host_available
        mem_used = (mem_total - mem_available) if (mem_total is not None and mem_available is not None) else None

    storage_root = settings.STORAGE_DIR
    storage_bytes, storage_files = _dir_stats(storage_root)
    load = _load_avg()

    return {
        "database": _database_health(db),
        "storage": {
            "backend": (settings.STORAGE_BACKEND or "local"),
            "path": storage_root,
            # LOCAL disk only; with STORAGE_BACKEND=b2 the durable copies
            # live in the bucket and are not counted here.
            "used_bytes": storage_bytes,
            "file_count": storage_files,
        },
        "cpu": {
            # HOST logical cores; a container may have a smaller/fractional
            # CPU quota that we cannot infer from os.cpu_count().
            "logical_cores": os.cpu_count(),
            "scope": "host",
            "load_avg_1": load[0] if load else None,      # host-wide load
            "load_avg_5": load[1] if load else None,
            "load_avg_15": load[2] if load else None,
            "process_cpu_seconds": _proc_cpu_seconds(),
        },
        "memory": {
            "scope": scope,                                # "container" | "host"
            "total_bytes": mem_total,
            "available_bytes": mem_available,
            "used_bytes": mem_used,
            "host_total_bytes": host_total,
            "host_available_bytes": host_available,
        },
    }
