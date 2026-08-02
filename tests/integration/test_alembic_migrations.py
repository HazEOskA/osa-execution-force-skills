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


def test_alembic_migruje_pusta_baze_i_jest_idempotentny(tmp_path):
    database = tmp_path / "alembic.db"
    config = konfiguracja(database)
    command.upgrade(config, "head")

    connection = sqlite3.connect(database)
    tables = {
        row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
    }
    assert {"alembic_version", "missions", "evidence", "approvals", "rollbacks"}.issubset(tables)
    dodaj_misje_i_dowod(connection)
    connection.close()

    command.upgrade(config, "head")
    restarted = sqlite3.connect(database)
    assert restarted.execute("SELECT result FROM evidence").fetchone() == ("PASS",)
    assert restarted.execute("SELECT version_num FROM alembic_version").fetchone() == ("20260802_0001",)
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
