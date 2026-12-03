"""Tiny schema safety net for deployments without Alembic migrations run.

`Base.metadata.create_all` creates missing tables but never adds columns to
existing ones. This helper adds the few columns introduced after a database
was first created, idempotently, on both SQLite and PostgreSQL.
"""
from __future__ import annotations

import logging

from sqlalchemy import inspect, text
from sqlalchemy.engine import Engine

logger = logging.getLogger(__name__)

# table -> {column -> {sqlite: ddl_type, pg: ddl_type, default: default_sql}}
_ADD_COLUMNS: dict[str, dict[str, tuple[str, str, str]]] = {
    "users": {
        "is_admin": ("BOOLEAN NOT NULL DEFAULT 0", "BOOLEAN NOT NULL DEFAULT false", ""),
        "last_seen_at": ("TIMESTAMP", "TIMESTAMPTZ", ""),
        "last_login_location": ("VARCHAR(255)", "VARCHAR(255)", ""),
        "is_guest": ("BOOLEAN NOT NULL DEFAULT 0", "BOOLEAN NOT NULL DEFAULT false", ""),
        "expires_at": ("TIMESTAMP", "TIMESTAMPTZ", ""),
    },
    "events": {
        "bg_color": ("VARCHAR(160)", "VARCHAR(160)", ""),
        "bg_media": ("BOOLEAN NOT NULL DEFAULT 0", "BOOLEAN NOT NULL DEFAULT false", ""),
    },
}


def ensure_schema(engine: Engine) -> None:
    try:
        insp = inspect(engine)
        tables = set(insp.get_table_names())
        dialect = engine.dialect.name  # "sqlite" | "postgresql" | ...
        for table, columns in _ADD_COLUMNS.items():
            if table not in tables:
                continue  # create_all will have created it with all columns
            existing = {c["name"] for c in insp.get_columns(table)}
            for column, (sqlite_ddl, pg_ddl, _default) in columns.items():
                if column in existing:
                    continue
                ddl = sqlite_ddl if dialect == "sqlite" else pg_ddl
                stmt = f'ALTER TABLE {table} ADD COLUMN {column} {ddl}'
                with engine.begin() as conn:
                    conn.execute(text(stmt))
                logger.info("ensure_schema: added %s.%s", table, column)
    except Exception as exc:  # noqa: BLE001 - never block startup on best-effort migration
        logger.warning("ensure_schema skipped: %s", exc)
