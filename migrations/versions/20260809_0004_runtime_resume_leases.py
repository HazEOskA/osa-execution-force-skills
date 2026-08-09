"""Dodaj trwałe lease i recovery ownership dla Runtime v2 resume."""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "20260809_0004"
down_revision = "20260808_0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "runtime_missions_v2",
        sa.Column("active_resume_request_id", sa.String(36), nullable=True),
    )
    op.add_column(
        "runtime_missions_v2",
        sa.Column("resume_lease_id", sa.String(36), nullable=True),
    )
    op.add_column(
        "runtime_missions_v2",
        sa.Column("resume_lease_owner", sa.String(256), nullable=True),
    )
    op.add_column(
        "runtime_missions_v2",
        sa.Column(
            "resume_lease_generation",
            sa.Integer(),
            nullable=False,
            server_default=sa.text("0"),
        ),
    )
    op.add_column(
        "runtime_missions_v2",
        sa.Column("resume_lease_acquired_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "runtime_missions_v2",
        sa.Column("resume_lease_heartbeat_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "runtime_missions_v2",
        sa.Column("resume_lease_expires_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index(
        "ix_runtime_missions_v2_active_resume_request_id",
        "runtime_missions_v2",
        ["active_resume_request_id"],
    )
    op.create_index(
        "ix_runtime_missions_v2_resume_lease_id",
        "runtime_missions_v2",
        ["resume_lease_id"],
    )
    op.create_index(
        "ix_runtime_missions_v2_resume_lease_expires_at",
        "runtime_missions_v2",
        ["resume_lease_expires_at"],
    )

    op.add_column(
        "runtime_resume_requests_v2",
        sa.Column("input_evidence_id", sa.String(36), nullable=True),
    )
    op.add_column(
        "runtime_resume_requests_v2",
        sa.Column("lease_id", sa.String(36), nullable=True),
    )
    op.add_column(
        "runtime_resume_requests_v2",
        sa.Column("lease_owner", sa.String(256), nullable=True),
    )
    op.add_column(
        "runtime_resume_requests_v2",
        sa.Column(
            "lease_generation",
            sa.Integer(),
            nullable=False,
            server_default=sa.text("0"),
        ),
    )
    op.add_column(
        "runtime_resume_requests_v2",
        sa.Column("lease_acquired_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "runtime_resume_requests_v2",
        sa.Column("lease_heartbeat_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "runtime_resume_requests_v2",
        sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "runtime_resume_requests_v2",
        sa.Column(
            "recovery_count",
            sa.Integer(),
            nullable=False,
            server_default=sa.text("0"),
        ),
    )
    op.create_index(
        "ix_runtime_resume_requests_v2_input_evidence_id",
        "runtime_resume_requests_v2",
        ["input_evidence_id"],
    )


def downgrade() -> None:
    raise RuntimeError("Migracje OSA są forward-only; downgrade jest zabroniony")
