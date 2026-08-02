"""Początkowy schemat OSA z rejestrem dowodów append-only."""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "20260802_0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "missions",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("goal", sa.Text(), nullable=False),
        sa.Column("status", sa.String(32), nullable=False, server_default="PLANNED"),
        sa.Column("skill_ids", sa.JSON(), nullable=False),
        sa.Column("difficulty", sa.Integer(), nullable=False, server_default="2"),
        sa.Column("timebox_minutes", sa.Integer(), nullable=False, server_default="90"),
        sa.Column("done_criteria", sa.JSON(), nullable=False),
        sa.Column("evidence_required", sa.JSON(), nullable=False),
        sa.Column("outcome", sa.Text(), nullable=True),
        sa.Column("next_step", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("difficulty BETWEEN 1 AND 5", name="ck_missions_difficulty"),
        sa.CheckConstraint("timebox_minutes BETWEEN 15 AND 1440", name="ck_missions_timebox"),
    )
    op.create_index("ix_missions_status", "missions", ["status"])

    op.create_table(
        "evidence",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("mission_id", sa.String(36), nullable=False),
        sa.Column("skill_ids", sa.JSON(), nullable=False),
        sa.Column("evidence_type", sa.String(48), nullable=False),
        sa.Column("source", sa.String(64), nullable=False),
        sa.Column("result", sa.String(24), nullable=False),
        sa.Column("demonstrated_level", sa.Integer(), nullable=False),
        sa.Column("verification_status", sa.String(24), nullable=False),
        sa.Column("artifact_url", sa.Text(), nullable=True),
        sa.Column("commit_sha", sa.String(64), nullable=True),
        sa.Column("command", sa.Text(), nullable=True),
        sa.Column("cwd", sa.Text(), nullable=True),
        sa.Column("exit_code", sa.Integer(), nullable=True),
        sa.Column("stdout", sa.Text(), nullable=True),
        sa.Column("stderr", sa.Text(), nullable=True),
        sa.Column("trace_id", sa.String(64), nullable=False),
        sa.Column("execution_id", sa.String(64), nullable=False),
        sa.Column("actor_id", sa.String(128), nullable=False),
        sa.Column("fingerprint", sa.String(64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("verified_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("demonstrated_level BETWEEN 1 AND 5", name="ck_evidence_level"),
        sa.ForeignKeyConstraint(["mission_id"], ["missions.id"], ondelete="RESTRICT"),
        sa.UniqueConstraint("fingerprint", name="ux_evidence_fingerprint"),
    )
    for name in ("mission_id", "result", "verification_status", "trace_id", "execution_id"):
        op.create_index(f"ix_evidence_{name}", "evidence", [name])

    op.create_table(
        "approvals",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("action", sa.String(100), nullable=False),
        sa.Column("environment", sa.String(40), nullable=False),
        sa.Column("commit_sha", sa.String(64), nullable=False),
        sa.Column("operation_hash", sa.String(64), nullable=False),
        sa.Column("actor_id", sa.String(128), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("consumed_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index(
        "ix_approvals_binding",
        "approvals",
        ["action", "environment", "commit_sha", "operation_hash", "actor_id"],
    )
    op.create_index("ix_approvals_consumed_at", "approvals", ["consumed_at"])

    op.create_table(
        "rollbacks",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("mission_id", sa.String(36), nullable=False),
        sa.Column("rollback_type", sa.String(48), nullable=False),
        sa.Column("target", sa.Text(), nullable=False),
        sa.Column("environment", sa.String(40), nullable=False),
        sa.Column("commit_sha", sa.String(64), nullable=False),
        sa.Column("status", sa.String(24), nullable=False, server_default="PLANNED"),
        sa.Column("idempotency_key", sa.String(128), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["mission_id"], ["missions.id"], ondelete="RESTRICT"),
        sa.UniqueConstraint("idempotency_key", name="ux_rollbacks_idempotency_key"),
    )
    op.create_index("ix_rollbacks_mission_id", "rollbacks", ["mission_id"])

    if op.get_bind().dialect.name == "postgresql":
        op.execute(
            """
            CREATE FUNCTION osa_evidence_append_only() RETURNS trigger AS $$
            BEGIN
              RAISE EXCEPTION 'Rejestr dowodów jest append-only: operacja % zabroniona', TG_OP;
            END;
            $$ LANGUAGE plpgsql
            """
        )
        op.execute(
            """
            CREATE TRIGGER evidence_no_update_delete
            BEFORE UPDATE OR DELETE ON evidence
            FOR EACH ROW EXECUTE FUNCTION osa_evidence_append_only()
            """
        )
    else:
        op.execute(
            """
            CREATE TRIGGER evidence_no_update BEFORE UPDATE ON evidence
            BEGIN SELECT RAISE(ABORT, 'Rejestr dowodów jest append-only: operacja UPDATE zabroniona'); END
            """
        )
        op.execute(
            """
            CREATE TRIGGER evidence_no_delete BEFORE DELETE ON evidence
            BEGIN SELECT RAISE(ABORT, 'Rejestr dowodów jest append-only: operacja DELETE zabroniona'); END
            """
        )


def downgrade() -> None:
    raise RuntimeError("Migracje OSA są forward-only; downgrade jest zabroniony")
