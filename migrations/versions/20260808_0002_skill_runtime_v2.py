"""Dodaj trwały snapshot misji v2 i append-only execution event ledger."""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "20260808_0002"
down_revision = "20260802_0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "runtime_missions_v2",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("execution_id", sa.String(64), nullable=False),
        sa.Column("state", sa.String(40), nullable=False),
        sa.Column("goal", sa.Text(), nullable=False),
        sa.Column("original_intent", sa.Text(), nullable=False),
        sa.Column("context", sa.JSON(), nullable=False),
        sa.Column("resolution", sa.JSON(), nullable=False),
        sa.Column("graph", sa.JSON(), nullable=True),
        sa.Column("completion_checks", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("execution_id", name="ux_runtime_missions_v2_execution_id"),
    )
    op.create_index("ix_runtime_missions_v2_execution_id", "runtime_missions_v2", ["execution_id"])
    op.create_index("ix_runtime_missions_v2_state", "runtime_missions_v2", ["state"])

    op.create_table(
        "runtime_execution_events_v2",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("mission_id", sa.String(36), nullable=False),
        sa.Column("execution_id", sa.String(64), nullable=False),
        sa.Column("sequence", sa.Integer(), nullable=False),
        sa.Column("event_type", sa.String(80), nullable=False),
        sa.Column("state", sa.String(40), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.Column("previous_hash", sa.String(64), nullable=False),
        sa.Column("event_hash", sa.String(64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["mission_id"], ["runtime_missions_v2.id"], ondelete="RESTRICT"),
        sa.UniqueConstraint("mission_id", "sequence", name="ux_runtime_v2_sequence"),
        sa.UniqueConstraint("event_hash", name="ux_runtime_v2_event_hash"),
    )
    for name in ("mission_id", "execution_id", "state", "event_hash"):
        op.create_index(f"ix_runtime_execution_events_v2_{name}", "runtime_execution_events_v2", [name])

    op.create_table(
        "runtime_evidence_v2",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("mission_id", sa.String(36), nullable=False),
        sa.Column("execution_id", sa.String(64), nullable=False),
        sa.Column("skill_id", sa.String(120), nullable=False),
        sa.Column("skill_version", sa.String(64), nullable=False),
        sa.Column("contract_hash", sa.String(64), nullable=False),
        sa.Column("commit_sha", sa.String(64), nullable=True),
        sa.Column("check_id", sa.String(120), nullable=False),
        sa.Column("exact_assertion", sa.Text(), nullable=False),
        sa.Column("artifact", sa.Text(), nullable=True),
        sa.Column("artifact_sha256", sa.String(64), nullable=True),
        sa.Column("command", sa.Text(), nullable=True),
        sa.Column("cwd", sa.Text(), nullable=True),
        sa.Column("exit_code", sa.Integer(), nullable=True),
        sa.Column("executor_identity", sa.String(160), nullable=False),
        sa.Column("verifier_identity", sa.String(160), nullable=False),
        sa.Column("verification_method", sa.String(120), nullable=False),
        sa.Column("authority", sa.String(40), nullable=False),
        sa.Column("source_evidence_id", sa.String(36), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["mission_id"], ["runtime_missions_v2.id"], ondelete="RESTRICT"),
    )
    for name in (
        "mission_id",
        "execution_id",
        "skill_id",
        "check_id",
        "authority",
        "source_evidence_id",
    ):
        op.create_index(f"ix_runtime_evidence_v2_{name}", "runtime_evidence_v2", [name])

    if op.get_bind().dialect.name == "postgresql":
        op.execute(
            """
            CREATE FUNCTION osa_runtime_event_append_only() RETURNS trigger AS $$
            BEGIN
              RAISE EXCEPTION 'Runtime event ledger jest append-only: operacja % zabroniona', TG_OP;
            END;
            $$ LANGUAGE plpgsql
            """
        )
        op.execute(
            """
            CREATE FUNCTION osa_runtime_evidence_append_only() RETURNS trigger AS $$
            BEGIN
              RAISE EXCEPTION 'Runtime evidence jest append-only: operacja % zabroniona', TG_OP;
            END;
            $$ LANGUAGE plpgsql
            """
        )
        op.execute(
            """
            CREATE TRIGGER runtime_evidence_no_update_delete
            BEFORE UPDATE OR DELETE ON runtime_evidence_v2
            FOR EACH ROW EXECUTE FUNCTION osa_runtime_evidence_append_only()
            """
        )
        op.execute(
            """
            CREATE TRIGGER runtime_event_no_update_delete
            BEFORE UPDATE OR DELETE ON runtime_execution_events_v2
            FOR EACH ROW EXECUTE FUNCTION osa_runtime_event_append_only()
            """
        )
    else:
        op.execute(
            """
            CREATE TRIGGER runtime_event_no_update BEFORE UPDATE ON runtime_execution_events_v2
            BEGIN
              SELECT RAISE(ABORT, 'Runtime event ledger jest append-only: operacja UPDATE zabroniona');
            END
            """
        )
        op.execute(
            """
            CREATE TRIGGER runtime_event_no_delete BEFORE DELETE ON runtime_execution_events_v2
            BEGIN
              SELECT RAISE(ABORT, 'Runtime event ledger jest append-only: operacja DELETE zabroniona');
            END
            """
        )
        op.execute(
            """
            CREATE TRIGGER runtime_evidence_no_update BEFORE UPDATE ON runtime_evidence_v2
            BEGIN SELECT RAISE(ABORT, 'Runtime evidence jest append-only: operacja UPDATE zabroniona'); END
            """
        )
        op.execute(
            """
            CREATE TRIGGER runtime_evidence_no_delete BEFORE DELETE ON runtime_evidence_v2
            BEGIN SELECT RAISE(ABORT, 'Runtime evidence jest append-only: operacja DELETE zabroniona'); END
            """
        )


def downgrade() -> None:
    raise RuntimeError("Migracje OSA są forward-only; downgrade jest zabroniony")
