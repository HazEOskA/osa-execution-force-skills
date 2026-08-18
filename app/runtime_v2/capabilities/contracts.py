"""Typed contracts shared by every Runtime v2 capability executor.

Section 17 of the execution-hands contract: a mutating operation returns a
typed receipt, and a receipt is *not* self-certifying. ``execution_performed``
records what the executor did; ``postcondition_verified`` records what an
independent verifier observed afterwards. The two are separate fields on
purpose -- collapsing them is exactly the fabrication this layer prevents.
"""

from __future__ import annotations

import hashlib
import json
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal
from uuid import uuid4

from pydantic import Field, JsonValue, field_validator, model_validator

from app.registry_compiler import WZOR_SHA256
from app.runtime_v2.contracts import StrictModel


class CapabilityExecutionError(RuntimeError):
    """A capability could not be executed. Always fail-closed, never partial-truth."""


class WorkspaceResolutionError(CapabilityExecutionError):
    """The declared repository is not a usable Git workspace."""


def canonical_sha256(value: object) -> str:
    """Stable digest of a JSON-serialisable value.

    Sorted keys and fixed separators so the same logical state always hashes to
    the same string, which is what makes stale/replay detection meaningful.
    """
    encoded = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(encoded).hexdigest()


def content_sha256(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def utc_now() -> datetime:
    return datetime.now(UTC)


def new_operation_id() -> str:
    return str(uuid4())


def run_git(workspace: Path, *arguments: str, timeout_seconds: int = 30) -> str:
    """Run a read-only git command inside ``workspace`` and return its stdout.

    argv-only and ``shell=False``: no capability may reach a system shell
    through this helper.
    """
    try:
        completed = subprocess.run(
            ["git", *arguments],
            cwd=workspace,
            capture_output=True,
            text=True,
            check=False,
            timeout=timeout_seconds,
            shell=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise WorkspaceResolutionError(f"Polecenie git nie powiodło się: {exc}") from exc
    if completed.returncode != 0:
        detail = (completed.stderr or completed.stdout or "").strip()
        raise WorkspaceResolutionError(
            f"git {' '.join(arguments)} zakończył się kodem {completed.returncode}: {detail}"
        )
    return completed.stdout


def resolve_workspace(repository: str) -> Path:
    """Resolve a declared repository path to its real Git top level.

    Every capability confines itself to the value returned here, so this is the
    single place where "where am I allowed to act" is decided.
    """
    if not repository or not repository.strip():
        raise WorkspaceResolutionError("Repository nie może być puste")
    candidate = Path(repository).expanduser()
    if not candidate.is_dir():
        raise WorkspaceResolutionError(f"Repository nie jest katalogiem: {repository}")
    top_level = run_git(candidate, "rev-parse", "--show-toplevel").strip()
    if not top_level:
        raise WorkspaceResolutionError(f"Repository nie ma git top-level: {repository}")
    return Path(top_level).resolve()


def current_commit(workspace: Path) -> str | None:
    """HEAD commit SHA, or None for a repository without commits."""
    try:
        return run_git(workspace, "rev-parse", "HEAD").strip() or None
    except WorkspaceResolutionError:
        return None


class CapabilityExecutionReceipt(StrictModel):
    """Typed execution receipt (section 17).

    ``result`` is the executor's outcome. It is only allowed to be ``PASS``
    when an independent verifier also confirmed the postcondition, which the
    model validator below enforces rather than trusting the caller.
    """

    capability_id: str = Field(min_length=3)
    operation_id: str = Field(min_length=8)
    operation_hash: str
    mission_id: str | None = Field(default=None, min_length=3)
    executor_identity: str = Field(min_length=3)
    verifier_identity: str | None = Field(default=None, min_length=3)
    request_fingerprint: str
    source_state: dict[str, JsonValue]
    target_state: dict[str, JsonValue]
    execution_performed: bool
    postcondition_verified: bool
    result: Literal["PASS", "FAIL", "BLOCKED"]
    failure_reason: str | None = Field(default=None, min_length=3)
    evidence_digest: str
    rollback_reference: str | None = Field(default=None, min_length=3)
    verification_method: str | None = Field(default=None, min_length=3)
    exact_assertion: str | None = Field(default=None, min_length=3)
    timestamp: datetime = Field(default_factory=utc_now)
    replayed: bool = False

    @field_validator("operation_hash", "request_fingerprint", "evidence_digest")
    @classmethod
    def valid_digest(cls, value: str) -> str:
        if not WZOR_SHA256.fullmatch(value):
            raise ValueError("Digest w receipt musi być SHA-256")
        return value

    @model_validator(mode="after")
    def pass_requires_independent_verification(self) -> CapabilityExecutionReceipt:
        """A receipt cannot claim PASS on the executor's word alone.

        This is the structural half of CLAIM != PROOF: even a buggy or hostile
        executor cannot mint a passing receipt without a verifier that both ran
        and agreed.
        """
        if self.result == "PASS":
            if not self.execution_performed:
                raise ValueError("PASS wymaga execution_performed")
            if not self.postcondition_verified:
                raise ValueError("PASS wymaga niezależnej weryfikacji postcondition")
            if not self.verifier_identity:
                raise ValueError("PASS wymaga verifier_identity")
        if self.result != "PASS" and self.postcondition_verified and self.execution_performed:
            raise ValueError("Zweryfikowane wykonanie nie może raportować wyniku innego niż PASS")
        if self.result in {"FAIL", "BLOCKED"} and not self.failure_reason:
            raise ValueError("FAIL/BLOCKED wymaga failure_reason")
        return self
