"""``database.migrate`` -- schema migration through the project's own mechanism.

No capability in this repository may execute arbitrary SQL, so this one does
not accept any. It drives Alembic -- the migration mechanism this project
already uses in ``app/start.py`` -- against migration sources that live in the
repository, and the only thing a request may choose is *which revision to move
to*, from a set Alembic itself resolves.

The exit code of a migration is a claim. The verifier ignores it and opens its
own connection to read ``alembic_version`` back out of the database, so a
migration that reported success while leaving the schema on the old revision
fails here rather than being believed.

Rollback is deliberately not automated. Alembic can downgrade, but a downgrade
that has already dropped a column cannot restore its data, so claiming an
automatic rollback would be exactly the kind of promise this layer exists to
refuse. The pre-migration revision is recorded as a manual recovery reference.
"""

from __future__ import annotations

import os
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path

from alembic.config import Config
from alembic.script import ScriptDirectory
from pydantic import Field, JsonValue, field_validator
from sqlalchemy import create_engine
from sqlalchemy.exc import SQLAlchemyError

from app.runtime_v2.capabilities.contracts import (
    CapabilityExecutionError,
    CapabilityExecutionReceipt,
    canonical_sha256,
    new_operation_id,
)
from app.runtime_v2.contracts import StrictModel

CAPABILITY_ID = "database.migrate"

MIGRATE_DEFAULT_TIMEOUT_SECONDS = 300
MIGRATE_MAX_TIMEOUT_SECONDS = 3600
MIGRATE_MAX_OUTPUT_CHARS = 20_000


class MigrationError(CapabilityExecutionError):
    """Base failure for migration. Always fail-closed."""


class MigrationBackendError(MigrationError):
    """The declared workspace has no usable Alembic backend."""


class MigrationStateError(MigrationError):
    """Observed revision state contradicts the request (stale or unknown target)."""


class MigrationApprovalError(MigrationError):
    """Approval is missing, denied, expired or replayed."""


class ApprovalAssertion(StrictModel):
    """What the caller claims about its approval. Never trusted on its own."""

    token: str = Field(min_length=8)
    actor_id: str = Field(min_length=1)
    operation_hash: str = Field(min_length=64, max_length=64)
    environment: str = Field(min_length=2, max_length=40)
    commit_sha: str = Field(min_length=7, max_length=64)


class MigrationRequest(StrictModel):
    repository: str = Field(min_length=1)
    database_url: str = Field(min_length=5)
    target_revision: str = Field(min_length=1)
    reason: str = Field(min_length=3)
    environment: str = Field(default="development", min_length=2, max_length=40)
    expected_current_revision: str | None = None
    timeout_seconds: int = MIGRATE_DEFAULT_TIMEOUT_SECONDS
    approval: ApprovalAssertion | None = None
    mission_id: str | None = Field(default=None, min_length=3)
    idempotency_key: str = Field(min_length=8, max_length=128)

    @field_validator("timeout_seconds")
    @classmethod
    def bounded_timeout(cls, value: int) -> int:
        if value <= 0:
            raise ValueError("timeout_seconds musi być większe od zera")
        if value > MIGRATE_MAX_TIMEOUT_SECONDS:
            raise ValueError(f"timeout_seconds przekracza twardy limit {MIGRATE_MAX_TIMEOUT_SECONDS}s")
        return value

    @field_validator("database_url")
    @classmethod
    def no_shell_in_url(cls, value: str) -> str:
        if any(char in value for char in "\x00\n\r"):
            raise ValueError("database_url zawiera znak sterujący")
        return value

    def fingerprint(self) -> str:
        return canonical_sha256(self.model_dump(mode="json"))


ApprovalValidator = Callable[[MigrationRequest], tuple[bool, str | None]]
VerifierResult = tuple[bool, dict[str, JsonValue], str | None]
MigrationVerifier = Callable[[MigrationRequest, str | None], VerifierResult]


def deny_without_validator(_request: MigrationRequest) -> tuple[bool, str | None]:
    """Default approval validator: refuse.

    A migration capability whose default is "allowed" would be backing by
    accident. The real validator is supplied by whatever wires this executor
    into Runtime v2's approval system.
    """
    return False, "Brak walidatora approval -- database.migrate odmawia domyślnie"


def alembic_config(workspace: Path, database_url: str) -> Config:
    ini = workspace / "alembic.ini"
    if not ini.is_file():
        raise MigrationBackendError(f"Brak alembic.ini w workspace: {workspace}")
    config = Config(str(ini))
    config.set_main_option("script_location", str(workspace / "migrations"))
    config.set_main_option("sqlalchemy.url", database_url.replace("%", "%%"))
    return config


def read_current_revision(database_url: str) -> str | None:
    """Read ``alembic_version`` straight from the database.

    Deliberately opens its own engine rather than reusing anything the
    migration used, so the verifier's observation is independent of the
    migration's own session.
    """
    from alembic.runtime.migration import MigrationContext

    engine = None
    try:
        engine = create_engine(database_url)
        with engine.connect() as connection:
            return MigrationContext.configure(connection).get_current_revision()
    except SQLAlchemyError as exc:
        raise MigrationBackendError(f"Nie można odczytać rewizji z bazy: {exc}") from exc
    finally:
        # The verifier opens its own engine on every call; without disposal each
        # observation would leak a pooled connection.
        if engine is not None:
            engine.dispose()


def resolve_target_revision(config: Config, target: str) -> str:
    """Resolve a requested revision through Alembic itself.

    An unknown target is rejected here, before anything touches the database.
    """
    try:
        script = ScriptDirectory.from_config(config)
        revision = script.get_revision(target)
    except Exception as exc:  # noqa: BLE001 - alembic raises several unrelated types
        raise MigrationStateError(f"Nieznana rewizja docelowa {target!r}: {exc}") from exc
    if revision is None:
        raise MigrationStateError(f"Nieznana rewizja docelowa: {target!r}")
    return str(revision.revision)


def default_migration_verifier(request: MigrationRequest, expected: str | None) -> VerifierResult:
    """Independent postcondition: what does the database actually say now?"""
    observed: dict[str, JsonValue] = {}
    try:
        actual = read_current_revision(request.database_url)
    except MigrationBackendError as exc:
        return False, observed, str(exc)
    observed["revision_after"] = actual
    observed["revision_expected"] = expected
    if actual != expected:
        return False, observed, f"Rewizja po migracji {actual!r} nie zgadza się z oczekiwaną {expected!r}"
    return True, observed, None


class DatabaseMigrateExecutor:
    """Fail-closed executor for ``database.migrate``."""

    identity = "osa-runtime:database-migrate-executor:v1"
    verifier_identity = "osa-runtime:database-revision-postcondition-verifier:v1"
    capability_id = CAPABILITY_ID

    def __init__(
        self,
        approval_validator: ApprovalValidator = deny_without_validator,
        verifier: MigrationVerifier = default_migration_verifier,
    ) -> None:
        self.approval_validator = approval_validator
        self.verifier = verifier

    def execute(self, request: MigrationRequest) -> CapabilityExecutionReceipt:
        operation_id = new_operation_id()
        operation_hash = canonical_sha256(
            {"capability": CAPABILITY_ID, "request": request.model_dump(mode="json")}
        )
        source_state: dict[str, JsonValue] = {
            "database_url_sha256": canonical_sha256(request.database_url),
            "environment": request.environment,
            "target_revision_requested": request.target_revision,
        }

        try:
            workspace = Path(request.repository).expanduser().resolve()
            if not workspace.is_dir():
                raise MigrationBackendError(f"Repository nie jest katalogiem: {request.repository}")
            config = alembic_config(workspace, request.database_url)
            resolved_target = resolve_target_revision(config, request.target_revision)
            before = read_current_revision(request.database_url)
            source_state["revision_before"] = before
            source_state["target_revision_resolved"] = resolved_target
            if request.expected_current_revision is not None and request.expected_current_revision != before:
                raise MigrationStateError(
                    f"Nieaktualna rewizja startowa: oczekiwano "
                    f"{request.expected_current_revision!r}, jest {before!r}"
                )
            if request.approval is None:
                raise MigrationApprovalError("database.migrate wymaga approval -- brak w żądaniu")
            granted, denial = self.approval_validator(request)
            if not granted:
                raise MigrationApprovalError(denial or "Approval odrzucone")
        except MigrationError as exc:
            return self._blocked(request, operation_id, operation_hash, source_state, str(exc))

        outcome = self._run_alembic(workspace, request, resolved_target)
        verified, observed, failure = self.verifier(request, resolved_target)
        target_state: dict[str, JsonValue] = {**outcome, "observed": observed}
        return CapabilityExecutionReceipt(
            capability_id=CAPABILITY_ID,
            operation_id=operation_id,
            operation_hash=operation_hash,
            mission_id=request.mission_id,
            executor_identity=self.identity,
            verifier_identity=self.verifier_identity,
            request_fingerprint=request.fingerprint(),
            source_state=source_state,
            target_state=target_state,
            execution_performed=True,
            postcondition_verified=verified,
            result="PASS" if verified else "FAIL",
            failure_reason=None if verified else (failure or "Weryfikacja rewizji nie powiodła się"),
            evidence_digest=canonical_sha256({"source": source_state, "target": target_state}),
            rollback_reference=(
                f"manual-recovery:revision={before}" if before else "manual-recovery:revision=base"
            ),
            verification_method="independent-alembic-version-reread",
            exact_assertion=(
                "Rewizja odczytana ponownie z bazy przez osobne połączenie i porównana z rewizją "
                "docelową rozwiązaną przez Alembic; exit code migracji nie jest dowodem."
            ),
        )

    def _blocked(
        self,
        request: MigrationRequest,
        operation_id: str,
        operation_hash: str,
        source_state: dict[str, JsonValue],
        reason: str,
    ) -> CapabilityExecutionReceipt:
        target_state: dict[str, JsonValue] = {"migrated": False}
        return CapabilityExecutionReceipt(
            capability_id=CAPABILITY_ID,
            operation_id=operation_id,
            operation_hash=operation_hash,
            mission_id=request.mission_id,
            executor_identity=self.identity,
            verifier_identity=None,
            request_fingerprint=request.fingerprint(),
            source_state=source_state,
            target_state=target_state,
            execution_performed=False,
            postcondition_verified=False,
            result="BLOCKED",
            failure_reason=reason,
            evidence_digest=canonical_sha256({"source": source_state, "target": target_state}),
            verification_method="fail-closed-precondition",
            exact_assertion="Migracja odrzucona zanim cokolwiek dotknęło bazy.",
        )

    @staticmethod
    def _run_alembic(
        workspace: Path, request: MigrationRequest, resolved_target: str
    ) -> dict[str, JsonValue]:
        """Invoke the project's own Alembic, argv-only and with a real timeout."""
        argv = [sys.executable, "-m", "alembic", "-c", "alembic.ini", "upgrade", resolved_target]
        environment = {
            "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
            "HOME": os.environ.get("HOME", "/tmp"),
            "LANG": "C.UTF-8",
            "PYTHONDONTWRITEBYTECODE": "1",
            "OSA_DATABASE_URL": request.database_url,
        }
        started = time.monotonic()
        try:
            completed = subprocess.run(
                argv,
                cwd=str(workspace),
                capture_output=True,
                text=True,
                check=False,
                timeout=request.timeout_seconds,
                env=environment,
                shell=False,
            )
        except subprocess.TimeoutExpired:
            return {
                "command": ["python", "-m", "alembic", "upgrade", resolved_target],
                "exit_code": None,
                "timed_out": True,
                "duration_seconds": time.monotonic() - started,
                "stdout": "",
                "stderr": "",
            }
        return {
            "command": ["python", "-m", "alembic", "upgrade", resolved_target],
            "exit_code": completed.returncode,
            "timed_out": False,
            "duration_seconds": time.monotonic() - started,
            "stdout": completed.stdout[:MIGRATE_MAX_OUTPUT_CHARS],
            "stderr": completed.stderr[:MIGRATE_MAX_OUTPUT_CHARS],
        }
