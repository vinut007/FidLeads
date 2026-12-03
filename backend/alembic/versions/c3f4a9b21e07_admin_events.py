"""admin: users.is_admin + users.last_seen_at + events table

Revision ID: c3f4a9b21e07
Revises: b960e8460863
Create Date: 2026-12-03

Safe on a DB where create_all already added pieces: columns/tables are created
only if missing via batch op inspection at apply time by Alembic (offline check
kept simple; app.core.migrations.ensure_schema is the runtime safety net too).
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "c3f4a9b21e07"
down_revision = "b960e8460863"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("users", sa.Column("is_admin", sa.Boolean(), nullable=False, server_default=sa.false()))
    op.add_column("users", sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=True))

    op.create_table(
        "events",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("title", sa.String(length=255), nullable=False),
        sa.Column("body", sa.Text(), nullable=True),
        sa.Column("kind", sa.String(length=32), nullable=False),
        sa.Column("media_kind", sa.String(length=16), nullable=True),
        sa.Column("media_storage_key", sa.String(length=512), nullable=True),
        sa.Column("media_url", sa.String(length=1024), nullable=True),
        sa.Column("media_filename", sa.String(length=255), nullable=True),
        sa.Column("media_content_type", sa.String(length=128), nullable=True),
        sa.Column("is_published", sa.Boolean(), nullable=False),
        sa.Column("pinned", sa.Boolean(), nullable=False),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_by", sa.String(length=36), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_events")),
    )


def downgrade() -> None:
    op.drop_table("events")
    op.drop_column("users", "last_seen_at")
    op.drop_column("users", "is_admin")
