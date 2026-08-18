"""Tests for the real ``database.migrate`` backing.

Migrations run against real, isolated SQLite databases using this project's own
Alembic sources -- not a mocked migration backend. The assertion that matters
most is that the verifier reads ``alembic_version`` back out of the database
through its own connection, so a migration cannot pass by claiming success.

Every refusal is checked to happen *before* the database is touched.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
from pydantic import ValidationError
from sqlalchemy.exc import SQLAlchemyError

from app.runtime_v2.capabilities import database as db_mod
from app.runtime_v2.capabilities.database import (
    MIGRATE_MAX_TIMEOUT_SECONDS,
    ApprovalAssertion,
    DatabaseMigrateExecutor,
    MigrationBackendError,
    MigrationRequest,
    MigrationStateError,
    alembic_config,
    default_migration_verifier,
    deny_without_validator,
    read_current_revision,
    resolve_target_revision,
)

KEY = "database-migrate-test-key"
REPO = str(Path(__file__).resolve().parents[2])


def _approval() -> ApprovalAssertion:
    return ApprovalAssertion(
        token="approval-token-1",
        actor_id="osa",
        operation_hash="a" * 64,
        environment="development",
        commit_sha="7d5b076",
    )


@pytest.fixture
def database_url(tmp_path: Path) -> str:
    return f"sqlite:///{tmp_path / 'isolated.db'}"


def _request(database_url: str, **overrides: object) -> MigrationRequest:
    payload: dict[str, object] = {
        "repository": REPO,
        "database_url": database_url,
        "target_revision": "head",
        "reason": "izolowana migracja testowa",
        "idempotency_key": KEY,
        "approval": _approval(),
    }
    payload.update(overrides)
    return MigrationRequest(**payload)  # type: ignore[arg-type]


def _approving() -> DatabaseMigrateExecutor:
    return DatabaseMigrateExecutor(approval_validator=lambda _r: (True, None))


# --------------------------------------------------------------------------
# real migration
# --------------------------------------------------------------------------


def test_migration_reaches_head_and_is_independently_verified(database_url: str) -> None:
    assert read_current_revision(database_url) is None
    receipt = _approving().execute(_request(database_url))
    assert receipt.result == "PASS"
    assert receipt.capability_id == "database.migrate"
    assert receipt.execution_performed is True
    assert receipt.postcondition_verified is True
    assert receipt.source_state["revision_before"] is None
    resolved = str(receipt.source_state["target_revision_resolved"])
    assert read_current_revision(database_url) == resolved
    assert receipt.target_state["observed"]["revision_after"] == resolved
    assert receipt.target_state["exit_code"] == 0


def test_rollback_reference_records_the_pre_migration_revision(database_url: str) -> None:
    """No automatic downgrade is claimed -- only a manual recovery reference."""
    first = _approving().execute(_request(database_url))
    assert first.rollback_reference == "manual-recovery:revision=base"
    resolved = str(first.source_state["target_revision_resolved"])
    second = _approving().execute(_request(database_url))
    assert second.rollback_reference == f"manual-recovery:revision={resolved}"


def test_expected_current_revision_matching_reality_is_accepted(database_url: str) -> None:
    _approving().execute(_request(database_url))
    current = read_current_revision(database_url)
    receipt = _approving().execute(_request(database_url, expected_current_revision=current))
    assert receipt.result == "PASS"


# --------------------------------------------------------------------------
# approval
# --------------------------------------------------------------------------


def test_missing_approval_blocks_before_touching_the_database(database_url: str) -> None:
    receipt = _approving().execute(_request(database_url, approval=None))
    assert receipt.result == "BLOCKED"
    assert receipt.execution_performed is False
    assert "wymaga approval" in (receipt.failure_reason or "")
    assert read_current_revision(database_url) is None


def test_default_validator_denies_so_backing_is_never_accidental(database_url: str) -> None:
    receipt = DatabaseMigrateExecutor().execute(_request(database_url))
    assert receipt.result == "BLOCKED"
    assert "Brak walidatora approval" in (receipt.failure_reason or "")
    assert read_current_revision(database_url) is None
    assert deny_without_validator(_request(database_url))[0] is False


@pytest.mark.parametrize(
    "denial",
    ["Approval wygasło", "Approval już zużyte (replay)", "Approval dla innej operacji", None],
)
def test_denied_expired_and_replayed_approvals_all_block(database_url: str, denial: str | None) -> None:
    executor = DatabaseMigrateExecutor(approval_validator=lambda _r: (False, denial))
    receipt = executor.execute(_request(database_url))
    assert receipt.result == "BLOCKED"
    assert receipt.failure_reason == (denial or "Approval odrzucone")
    assert read_current_revision(database_url) is None


# --------------------------------------------------------------------------
# state and target refusals
# --------------------------------------------------------------------------


def test_unknown_target_revision_is_refused(database_url: str) -> None:
    receipt = _approving().execute(_request(database_url, target_revision="nie-ma-takiej"))
    assert receipt.result == "BLOCKED"
    assert "Nieznana rewizja docelowa" in (receipt.failure_reason or "")
    assert read_current_revision(database_url) is None


def test_base_resolves_to_no_revision_and_is_refused(database_url: str) -> None:
    receipt = _approving().execute(_request(database_url, target_revision="base"))
    assert receipt.result == "BLOCKED"
    assert "Nieznana rewizja docelowa" in (receipt.failure_reason or "")


def test_stale_expected_current_revision_is_refused(database_url: str) -> None:
    receipt = _approving().execute(_request(database_url, expected_current_revision="deadbeef"))
    assert receipt.result == "BLOCKED"
    assert "Nieaktualna rewizja startowa" in (receipt.failure_reason or "")
    assert read_current_revision(database_url) is None


def test_missing_alembic_backend_is_refused(database_url: str, tmp_path: Path) -> None:
    empty = tmp_path / "no-alembic"
    empty.mkdir()
    receipt = _approving().execute(_request(database_url, repository=str(empty)))
    assert receipt.result == "BLOCKED"
    assert "Brak alembic.ini" in (receipt.failure_reason or "")


def test_repository_that_is_not_a_directory_is_refused(database_url: str, tmp_path: Path) -> None:
    receipt = _approving().execute(_request(database_url, repository=str(tmp_path / "nie-ma")))
    assert receipt.result == "BLOCKED"
    assert "nie jest katalogiem" in (receipt.failure_reason or "")


# --------------------------------------------------------------------------
# verifier authority
# --------------------------------------------------------------------------


def test_verifier_disagreement_fails_even_after_a_real_migration(database_url: str) -> None:
    executor = DatabaseMigrateExecutor(
        approval_validator=lambda _r: (True, None),
        verifier=lambda _req, _exp: (False, {}, "Verifier nie potwierdza rewizji"),
    )
    receipt = executor.execute(_request(database_url))
    assert receipt.result == "FAIL"
    assert receipt.execution_performed is True
    assert receipt.postcondition_verified is False
    assert receipt.failure_reason == "Verifier nie potwierdza rewizji"
    # the migration really did run; only the verdict is FAIL
    assert read_current_revision(database_url) is not None


def test_verifier_failure_without_reason_still_reports_one(database_url: str) -> None:
    executor = DatabaseMigrateExecutor(
        approval_validator=lambda _r: (True, None),
        verifier=lambda _req, _exp: (False, {}, None),
    )
    receipt = executor.execute(_request(database_url))
    assert receipt.failure_reason == "Weryfikacja rewizji nie powiodła się"


def test_verifier_detects_a_revision_that_did_not_move(database_url: str) -> None:
    request = _request(database_url)
    ok, observed, reason = default_migration_verifier(request, "20260809_0004")
    assert ok is False
    assert observed["revision_after"] is None
    assert "nie zgadza się z oczekiwaną" in (reason or "")


def test_verifier_reports_an_unreadable_database(monkeypatch: pytest.MonkeyPatch) -> None:
    def exploding(*_a: object, **_k: object) -> None:
        raise SQLAlchemyError("brak połączenia")

    monkeypatch.setattr(db_mod, "create_engine", exploding)
    request = _request("sqlite:///nieistotne.db")
    ok, observed, reason = default_migration_verifier(request, "abc")
    assert ok is False
    assert observed == {}
    assert "Nie można odczytać rewizji" in (reason or "")
    with pytest.raises(MigrationBackendError, match="Nie można odczytać rewizji"):
        read_current_revision("sqlite:///nieistotne.db")


# --------------------------------------------------------------------------
# contract validation and process bounds
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("overrides", "match"),
    [
        ({"timeout_seconds": 0}, "większe od zera"),
        ({"timeout_seconds": MIGRATE_MAX_TIMEOUT_SECONDS + 1}, "twardy limit"),
        ({"database_url": "sqlite:///a\nb"}, "znak sterujący"),
    ],
)
def test_malformed_requests_are_refused(overrides: dict[str, object], match: str) -> None:
    payload: dict[str, object] = {
        "repository": REPO,
        "database_url": "sqlite:///x.db",
        "target_revision": "head",
        "reason": "test",
        "idempotency_key": KEY,
    }
    payload.update(overrides)
    with pytest.raises(ValidationError, match=match):
        MigrationRequest(**payload)  # type: ignore[arg-type]


def test_an_explicit_timeout_within_the_cap_is_accepted(database_url: str) -> None:
    """The default never reaches the validator, so a valid explicit value is
    checked separately -- otherwise only the rejections would be exercised."""
    request = _request(database_url, timeout_seconds=60)
    assert request.timeout_seconds == 60


def test_timeout_is_reported_without_an_exit_code(database_url: str, monkeypatch: pytest.MonkeyPatch) -> None:
    def exploding(*_a: object, **_k: object) -> None:
        raise subprocess.TimeoutExpired(cmd="alembic", timeout=1)

    monkeypatch.setattr(db_mod.subprocess, "run", exploding)
    receipt = _approving().execute(_request(database_url))
    assert receipt.result == "FAIL"
    assert receipt.target_state["timed_out"] is True
    assert receipt.target_state["exit_code"] is None


def test_fingerprint_is_stable_and_content_sensitive(database_url: str) -> None:
    first = _request(database_url)
    same = _request(database_url)
    other = _request(database_url, reason="inny powód migracji")
    assert first.fingerprint() == same.fingerprint()
    assert first.fingerprint() != other.fingerprint()


def test_alembic_config_and_target_resolution_use_the_project_sources() -> None:
    config = alembic_config(Path(REPO), "sqlite:///:memory:")
    assert resolve_target_revision(config, "head")
    with pytest.raises(MigrationStateError, match="Nieznana rewizja"):
        resolve_target_revision(config, "zupelnie-nieznana")
