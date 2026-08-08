"""Dodaj durable resume, optimistic mission version i evidence details."""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "20260808_0003"
down_revision = "20260808_0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "runtime_missions_v2",
        sa.Column("version", sa.Integer(), nullable=False, server_default=sa.text("1")),
    )
    op.add_column(
        "runtime_missions_v2",
        sa.Column("transitions", sa.JSON(), nullable=False, server_default=sa.text("'[]'")),
    )
    op.add_column(
        "runtime_missions_v2",
        sa.Column(
            "environment",
            sa.String(40),
            nullable=False,
            server_default=sa.text("'development'"),
        ),
    )
    op.add_column(
        "runtime_missions_v2",
        sa.Column("requested_operation", sa.String(120), nullable=True),
    )
    op.add_column(
        "runtime_missions_v2",
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.current_timestamp(),
        ),
    )
    op.add_column(
        "runtime_evidence_v2",
        sa.Column(
            "verification_details",
            sa.JSON(),
            nullable=False,
            server_default=sa.text("'{}'"),
        ),
    )
    op.create_table(
        "runtime_resume_requests_v2",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("mission_id", sa.String(36), nullable=False),
        sa.Column("idempotency_key", sa.String(128), nullable=False),
        sa.Column("request_hash", sa.String(64), nullable=False),
        sa.Column("expected_mission_version", sa.Integer(), nullable=False),
        sa.Column("expected_execution_id", sa.String(64), nullable=False),
        sa.Column("kind", sa.String(32), nullable=False),
        sa.Column("actor_id", sa.String(128), nullable=False),
        sa.Column("approval_id", sa.String(36), nullable=True),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("response", sa.JSON(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["mission_id"], ["runtime_missions_v2.id"], ondelete="RESTRICT"),
        sa.UniqueConstraint(
            "mission_id",
            "idempotency_key",
            name="ux_runtime_v2_resume_idempotency",
        ),
    )
    op.create_index(
        "ix_runtime_resume_requests_v2_mission_id",
        "runtime_resume_requests_v2",
        ["mission_id"],
    )
    op.create_index(
        "ix_runtime_resume_requests_v2_status",
        "runtime_resume_requests_v2",
        ["status"],
    )


def downgrade() -> None:
    raise RuntimeError("Migracje OSA są forward-only; downgrade jest zabroniony")
