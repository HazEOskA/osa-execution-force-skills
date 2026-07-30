import sqlite3
from pathlib import Path

import pytest


def test_initial_migration_creates_complete_schema_and_append_only_trigger(tmp_path):
    database_path = tmp_path / "migration-test.db"
    connection = sqlite3.connect(database_path)
    migration = Path("migrations/0001_initial.sql").read_text(encoding="utf-8")
    connection.executescript(migration)

    tables = {
        row[0]
        for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table'"
        ).fetchall()
    }
    assert {"missions", "evidence", "approvals", "rollbacks"}.issubset(tables)

    connection.execute(
        """
        INSERT INTO missions (
          id, title, goal, status, skill_ids, difficulty, timebox_minutes,
          done_criteria, evidence_required, created_at, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)
        """,
        ("mission-1", "Migration", "Verify schema", "PLANNED", "[]", 2, 90, "[]", "[]"),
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
            "evidence-1",
            "mission-1",
            "[]",
            "test",
            "pytest",
            "PASS",
            3,
            "VERIFIED",
            "trace-12345678",
            "exec-12345678",
            "osa",
            "a" * 64,
        ),
    )
    connection.commit()

    with pytest.raises(sqlite3.IntegrityError, match="append-only"):
        connection.execute("UPDATE evidence SET result = 'FAILED' WHERE id = 'evidence-1'")

    with pytest.raises(sqlite3.IntegrityError, match="append-only"):
        connection.execute("DELETE FROM evidence WHERE id = 'evidence-1'")

    connection.close()
