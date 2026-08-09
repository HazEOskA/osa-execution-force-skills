from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config


def konfiguracja(database: Path) -> Config:
    config = Config("alembic.ini")
    config.set_main_option("sqlalchemy.url", f"sqlite:///{database}")
    return config


def dodaj_misje_i_dowod(connection: sqlite3.Connection) -> None:
    connection.execute(
        """
        INSERT INTO missions (
          id, title, goal, status, skill_ids, difficulty, timebox_minutes,
          done_criteria, evidence_required, created_at, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)
        """,
        ("mission-alembic", "Migracja", "Zachowaj dane", "PLANNED", "[]", 2, 90, "[]", "[]"),
    )
    connection.execute(
        """
        INSERT INTO evidence (
          id, mission_id, skill_ids, evidence_type, source, result,
          demonstrated_level, verification_status, trace_id, execution_id,
          actor_id, fingerprint, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
        """,
        (
            "evidence-alembic",
            "mission-alembic",
            "[]",
            "test",
            "pytest",
            "PASS",
            5,
            "VERIFIED",
            "trace-alembic-123",
            "execution-alembic-123",
            "osa",
            "b" * 64,
        ),
    )
    connection.commit()


def dodaj_runtime_event_i_dowod(connection: sqlite3.Connection) -> None:
    connection.execute(
        """
        INSERT INTO runtime_missions_v2 (
          id, execution_id, state, goal, original_intent, context, resolution,
          graph, completion_checks, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
        """,
        (
            "runtime-mission",
            "runtime-execution",
            "RUNNING_SKILL",
            "Zweryfikuj runtime",
            "Zweryfikuj runtime",
            "{}",
            "{}",
            None,
            "{}",
        ),
    )
    connection.execute(
        """
        INSERT INTO runtime_execution_events_v2 (
          id, mission_id, execution_id, sequence, event_type, state, payload,
          previous_hash, event_hash, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
        """,
        (
            "runtime-event",
            "runtime-mission",
            "runtime-execution",
            1,
            "SKILL_STARTED",
            "RUNNING_SKILL",
            "{}",
            "0" * 64,
            "1" * 64,
        ),
    )
    connection.execute(
        """
        INSERT INTO runtime_evidence_v2 (
          id, mission_id, execution_id, skill_id, skill_version, contract_hash,
          commit_sha, check_id, exact_assertion, artifact, artifact_sha256,
          command, cwd, exit_code, verifier_identity, verification_method,
          authority, executor_identity, source_evidence_id, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
        """,
        (
            "runtime-evidence",
            "runtime-mission",
            "runtime-execution",
            "testing.strategy",
            "1.0.0",
            "2" * 64,
            "abcdef1234567",
            "runtime.check",
            "Dokładny check zakończył się kodem 0",
            "artifact.json",
            "3" * 64,
            "pytest",
            "/repo",
            0,
            "engine:evidence-verifier-v2",
            "command_exit_and_required_outputs",
            "MECHANICALLY_VERIFIED",
            "native:testing.strategy",
            None,
        ),
    )
    connection.commit()


def test_alembic_migruje_pusta_baze_i_jest_idempotentny(tmp_path):
    database = tmp_path / "alembic.db"
    config = konfiguracja(database)
    command.upgrade(config, "head")

    connection = sqlite3.connect(database)
    tables = {
        row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
    }
    assert {
        "alembic_version",
        "missions",
        "evidence",
        "approvals",
        "rollbacks",
        "runtime_missions_v2",
        "runtime_execution_events_v2",
        "runtime_evidence_v2",
        "runtime_resume_requests_v2",
    }.issubset(tables)
    dodaj_misje_i_dowod(connection)
    connection.close()

    command.upgrade(config, "head")
    restarted = sqlite3.connect(database)
    assert restarted.execute("SELECT result FROM evidence").fetchone() == ("PASS",)
    assert restarted.execute("SELECT version_num FROM alembic_version").fetchone() == ("20260809_0004",)
    mission_columns = {
        row[1] for row in restarted.execute("PRAGMA table_info(runtime_missions_v2)").fetchall()
    }
    assert {"version", "transitions", "environment", "requested_operation", "updated_at"} <= (mission_columns)
    assert {
        "active_resume_request_id",
        "resume_lease_id",
        "resume_lease_owner",
        "resume_lease_generation",
        "resume_lease_acquired_at",
        "resume_lease_heartbeat_at",
        "resume_lease_expires_at",
    } <= mission_columns
    evidence_columns = {
        row[1] for row in restarted.execute("PRAGMA table_info(runtime_evidence_v2)").fetchall()
    }
    assert "verification_details" in evidence_columns
    resume_columns = {
        row[1] for row in restarted.execute("PRAGMA table_info(runtime_resume_requests_v2)").fetchall()
    }
    assert {
        "input_evidence_id",
        "lease_id",
        "lease_owner",
        "lease_generation",
        "lease_acquired_at",
        "lease_heartbeat_at",
        "lease_expires_at",
        "recovery_count",
    } <= resume_columns
    restarted.close()


def test_alembic_chroni_evidence_i_zabrania_downgrade(tmp_path):
    database = tmp_path / "append-only.db"
    config = konfiguracja(database)
    command.upgrade(config, "head")
    connection = sqlite3.connect(database)
    dodaj_misje_i_dowod(connection)
    with pytest.raises(sqlite3.IntegrityError, match="append-only"):
        connection.execute("UPDATE evidence SET result='FAILED'")
    connection.rollback()
    with pytest.raises(sqlite3.IntegrityError, match="append-only"):
        connection.execute("DELETE FROM evidence")
    connection.rollback()
    connection.close()

    with pytest.raises(RuntimeError, match="forward-only"):
        command.downgrade(config, "base")
    recovered = sqlite3.connect(database)
    assert recovered.execute("SELECT count(*) FROM evidence").fetchone() == (1,)
    recovered.close()


def test_migracja_zawiera_postgresql_append_only():
    source = Path("migrations/versions/20260802_0001_initial.py").read_text(encoding="utf-8")
    assert 'dialect.name == "postgresql"' in source
    assert "BEFORE UPDATE OR DELETE ON evidence" in source
    assert "osa_evidence_append_only" in source
    runtime_source = Path("migrations/versions/20260808_0002_skill_runtime_v2.py").read_text(encoding="utf-8")
    assert 'dialect.name == "postgresql"' in runtime_source
    assert "BEFORE UPDATE OR DELETE ON runtime_evidence_v2" in runtime_source
    assert "BEFORE UPDATE OR DELETE ON runtime_execution_events_v2" in runtime_source
    assert "osa_runtime_evidence_append_only" in runtime_source
    assert "osa_runtime_event_append_only" in runtime_source


def test_alembic_chroni_runtime_events_i_evidence(tmp_path):
    database = tmp_path / "runtime-append-only.db"
    config = konfiguracja(database)
    command.upgrade(config, "head")
    connection = sqlite3.connect(database)
    dodaj_runtime_event_i_dowod(connection)

    for statement in (
        "UPDATE runtime_execution_events_v2 SET state='FAILED'",
        "DELETE FROM runtime_execution_events_v2",
        "UPDATE runtime_evidence_v2 SET authority='CLAIMED'",
        "DELETE FROM runtime_evidence_v2",
    ):
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            connection.execute(statement)
        connection.rollback()

    assert connection.execute("SELECT count(*) FROM runtime_execution_events_v2").fetchone() == (1,)
    assert connection.execute("SELECT count(*) FROM runtime_evidence_v2").fetchone() == (1,)
    connection.close()
