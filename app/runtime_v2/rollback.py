from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from pathlib import Path
from typing import Literal

from pydantic import Field, field_validator

from app.adapters import BladAdaptera, RuntimeAdapter, utworz_adapter
from app.registry_compiler import WZOR_ID, WZOR_SHA256, oblicz_checksum_pakietu
from app.runtime_v2.contracts import (
    JsonValue,
    RollbackExecutionReceipt,
    RollbackRequest,
    StrictModel,
)


def _canonical_sha(value: object) -> str:
    encoded = json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode()
    return hashlib.sha256(encoded).hexdigest()


class FilesystemSkillRestoreTarget(StrictModel):
    runtime: Literal["codex", "claude-code", "cursor", "osa-runtime", "cli"]
    skills_directory: str = Field(min_length=1)
    skill_id: str
    backup_path: str = Field(min_length=1)
    expected_checksum: str

    @field_validator("skill_id")
    @classmethod
    def valid_skill_id(cls, value: str) -> str:
        if not WZOR_ID.fullmatch(value):
            raise ValueError("Niepoprawny skill_id rollbacku")
        return value

    @field_validator("expected_checksum")
    @classmethod
    def valid_checksum(cls, value: str) -> str:
        if not WZOR_SHA256.fullmatch(value):
            raise ValueError("expected_checksum musi być SHA-256")
        return value


def filesystem_restore_pre_state(target: FilesystemSkillRestoreTarget) -> dict[str, JsonValue]:
    skills_directory = Path(target.skills_directory).expanduser().resolve()
    target_path = (skills_directory / target.skill_id).resolve()
    backup = Path(target.backup_path).expanduser().resolve()
    snapshot: dict[str, JsonValue] = {
        "skills_directory": str(skills_directory),
        "target_path": str(target_path),
        "target_exists": target_path.is_dir(),
        "backup_path": str(backup),
        "backup_exists": backup.is_dir(),
    }
    if target_path.is_dir():
        try:
            snapshot["target_checksum"] = oblicz_checksum_pakietu(target_path)
        except (OSError, UnicodeError, ValueError) as exc:
            snapshot["target_checksum_error"] = type(exc).__name__
    if backup.is_dir():
        try:
            snapshot["backup_checksum"] = oblicz_checksum_pakietu(backup)
        except (OSError, UnicodeError, ValueError) as exc:
            snapshot["backup_checksum_error"] = type(exc).__name__
    return snapshot


def rollback_state_fingerprint(state: dict[str, JsonValue]) -> str:
    return _canonical_sha(state)


AdapterFactory = Callable[[FilesystemSkillRestoreTarget], RuntimeAdapter]
PostconditionVerifier = Callable[
    [FilesystemSkillRestoreTarget], tuple[bool, dict[str, JsonValue], str | None]
]


def _default_adapter_factory(target: FilesystemSkillRestoreTarget) -> RuntimeAdapter:
    return utworz_adapter(target.runtime, Path(target.skills_directory))


def _default_verifier(
    target: FilesystemSkillRestoreTarget,
) -> tuple[bool, dict[str, JsonValue], str | None]:
    adapter = utworz_adapter(target.runtime, Path(target.skills_directory))
    try:
        report = adapter.sprawdz(target.skill_id, target.expected_checksum)
    except BladAdaptera as exc:
        return False, filesystem_restore_pre_state(target), str(exc)
    post_state = filesystem_restore_pre_state(target)
    verified = bool(
        report.wynik == "PASS"
        and report.checksum == target.expected_checksum
        and post_state.get("target_exists") is True
        and post_state.get("backup_exists") is False
    )
    return verified, post_state, None if verified else "Filesystem postcondition mismatch"


class TypedRollbackExecutor:
    """Fail-closed dispatcher for real repository-supported rollback adapters."""

    identity = "osa-runtime:typed-rollback-dispatcher:v2"
    verifier_identity = "osa-runtime:filesystem-postcondition-verifier:v2"

    def __init__(
        self,
        adapter_factory: AdapterFactory = _default_adapter_factory,
        verifier: PostconditionVerifier = _default_verifier,
    ) -> None:
        self.adapter_factory = adapter_factory
        self.verifier = verifier
        self._attempted_idempotency_keys: set[str] = set()

    def __call__(
        self,
        request: RollbackRequest,
        _context: object,
    ) -> RollbackExecutionReceipt:
        request_fingerprint = _canonical_sha(request.model_dump(mode="json"))
        if request.rollback_type != "FILESYSTEM_SKILL_RESTORE":
            return self._rejected(
                request,
                request_fingerprint,
                target_identity=f"unsupported:{request.rollback_type}",
                pre_state={},
                reason="Brak produkcyjnego adaptera dla żądanego typu rollbacku",
            )
        try:
            target = FilesystemSkillRestoreTarget.model_validate(request.target)
        except ValueError as exc:
            return self._rejected(
                request,
                request_fingerprint,
                target_identity="invalid:filesystem-skill-restore",
                pre_state={},
                reason=f"Niepoprawny typed target: {exc}",
            )

        target_identity = f"{target.runtime}:{Path(target.skills_directory).resolve()}:{target.skill_id}"
        pre_state = filesystem_restore_pre_state(target)
        if request.idempotency_key in self._attempted_idempotency_keys:
            return self._rejected(
                request,
                request_fingerprint,
                target_identity=target_identity,
                pre_state=pre_state,
                reason="Powtórzone żądanie rollbacku odrzucone bez ponownego wykonania",
            )
        self._attempted_idempotency_keys.add(request.idempotency_key)

        actual_pre_state_sha = rollback_state_fingerprint(pre_state)
        if request.expected_pre_state_sha256 is None:
            return self._rejected(
                request,
                request_fingerprint,
                target_identity=target_identity,
                pre_state=pre_state,
                reason="Filesystem rollback wymaga expected_pre_state_sha256",
            )
        if request.expected_pre_state_sha256 != actual_pre_state_sha:
            return self._rejected(
                request,
                request_fingerprint,
                target_identity=target_identity,
                pre_state=pre_state,
                reason="Stale rollback request: fingerprint pre-state jest niezgodny",
            )
        if pre_state.get("target_exists") is True or pre_state.get("backup_exists") is not True:
            return self._rejected(
                request,
                request_fingerprint,
                target_identity=target_identity,
                pre_state=pre_state,
                reason="Precondition wymaga nieobecnego targetu i istniejącego kontrolowanego backupu",
            )
        if pre_state.get("backup_checksum") != target.expected_checksum:
            return self._rejected(
                request,
                request_fingerprint,
                target_identity=target_identity,
                pre_state=pre_state,
                reason="Checksum backupu nie zgadza się z typed target",
            )

        command = (
            f"RuntimeAdapter.przywroc(skill_id={target.skill_id}, "
            f"backup={Path(target.backup_path).resolve()})"
        )
        try:
            adapter = self.adapter_factory(target)
            adapter.przywroc(target.skill_id, Path(target.backup_path))
        except (BladAdaptera, OSError, ValueError) as exc:
            post_state = filesystem_restore_pre_state(target)
            partial_failure = post_state != pre_state
            return RollbackExecutionReceipt(
                rollback_id=request.rollback_id,
                idempotency_key=request.idempotency_key,
                target_identity=target_identity,
                pre_state=pre_state,
                operation=command,
                post_state=post_state,
                request_fingerprint=request_fingerprint,
                execution_performed=partial_failure,
                postcondition_verified=False,
                executor_identity=self.identity,
                command=command if partial_failure else None,
                cwd=str(Path(target.skills_directory).resolve()) if partial_failure else None,
                exit_code=1 if partial_failure else None,
                failure_reason=f"Rollback operation failed: {exc}",
                partial_failure=partial_failure,
            )

        verified, post_state, failure_reason = self.verifier(target)
        return RollbackExecutionReceipt(
            rollback_id=request.rollback_id,
            idempotency_key=request.idempotency_key,
            target_identity=target_identity,
            pre_state=pre_state,
            operation=command,
            post_state=post_state,
            request_fingerprint=request_fingerprint,
            execution_performed=True,
            postcondition_verified=verified,
            executor_identity=self.identity,
            verifier_identity=self.verifier_identity if verified else None,
            verification_method="independent_adapter_checksum_replay" if verified else None,
            exact_assertion=(
                "Kontrolowany backup skilla został atomowo przywrócony i ma oczekiwany checksum."
                if verified
                else None
            ),
            artifact=str(Path(target.skills_directory).resolve() / target.skill_id) if verified else None,
            artifact_sha256=target.expected_checksum if verified else None,
            command=command,
            cwd=str(Path(target.skills_directory).resolve()),
            exit_code=0,
            failure_reason=failure_reason if not verified else None,
            partial_failure=not verified,
        )

    def _rejected(
        self,
        request: RollbackRequest,
        request_fingerprint: str,
        *,
        target_identity: str,
        pre_state: dict[str, JsonValue],
        reason: str,
    ) -> RollbackExecutionReceipt:
        return RollbackExecutionReceipt(
            rollback_id=request.rollback_id,
            idempotency_key=request.idempotency_key,
            target_identity=target_identity,
            pre_state=pre_state,
            operation=f"dispatch:{request.rollback_type}",
            post_state=pre_state,
            request_fingerprint=request_fingerprint,
            execution_performed=False,
            postcondition_verified=False,
            executor_identity=self.identity,
            failure_reason=reason,
        )
