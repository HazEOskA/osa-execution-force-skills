"""``repository.write`` -- the first real mutation capability of Runtime v2.

The rule this module exists to enforce: *nothing* here trusts a claim that a
file was changed. The executor performs the mutation and records what it did;
an independent verifier then re-reads the filesystem and the real Git working
tree and decides, on its own evidence, whether the postcondition holds.

Confinement is structural rather than advisory. Every path is resolved against
the Git top level, symlinked components are refused outright, and any file that
Git reports as newly changed but which the request never declared in
``allowed_scope`` blocks the operation -- even when the executor itself thought
it behaved.
"""

from __future__ import annotations

import base64
import json
import os
import tempfile
from collections.abc import Callable
from pathlib import Path, PurePosixPath
from typing import Literal, cast

from pydantic import Field, JsonValue, field_validator, model_validator

from app.registry_compiler import WZOR_SHA256
from app.runtime_v2.capabilities.contracts import (
    CapabilityExecutionError,
    CapabilityExecutionReceipt,
    canonical_sha256,
    content_sha256,
    current_commit,
    new_operation_id,
    resolve_workspace,
    run_git,
)
from app.runtime_v2.contracts import StrictModel

CAPABILITY_ID = "repository.write"

# Bounded by construction. A capability that can write unbounded bytes cannot
# honestly promise a rollback snapshot, because the snapshot is the same size.
MAX_FILE_BYTES = 1_048_576
MAX_OPERATIONS = 50


class RepositoryWriteError(CapabilityExecutionError):
    """Base failure for repository mutation. Every subclass is fail-closed."""


class RepositoryPathError(RepositoryWriteError):
    """The declared path escapes the workspace or traverses a symlink."""


class RepositoryScopeError(RepositoryWriteError):
    """The declared path is legal but outside the operation's allowed scope."""


class RepositoryStateError(RepositoryWriteError):
    """Observed repository state contradicts the request (stale or wrong source)."""


def _reject_symlinked_components(workspace: Path, relative: str) -> None:
    """Refuse a path whose existing components include a symlink.

    ``Path.resolve`` alone would silently follow a symlink that happens to land
    back inside the workspace. Writing through a link is never something this
    capability needs, so the whole class of link-based redirection is removed
    instead of being reasoned about case by case.
    """
    current = workspace
    for part in PurePosixPath(relative).parts:
        current = current / part
        if current.is_symlink():
            raise RepositoryPathError(f"Ścieżka przechodzi przez symlink i jest odrzucona: {relative}")


def resolve_repo_relative(workspace: Path, relative: str) -> Path:
    """Resolve a repo-relative path, refusing anything that leaves the workspace."""
    if "\x00" in relative:
        raise RepositoryPathError("Ścieżka zawiera bajt NUL")
    pure = PurePosixPath(relative)
    if pure.is_absolute():
        raise RepositoryPathError(f"Ścieżka musi być względna wobec repozytorium: {relative}")
    if any(part == ".." for part in pure.parts):
        raise RepositoryPathError(f"Ścieżka zawiera '..' i jest odrzucona: {relative}")
    if not pure.parts:
        raise RepositoryPathError("Ścieżka nie może być pusta")
    _reject_symlinked_components(workspace, relative)
    candidate = (workspace / pure).resolve()
    workspace_resolved = workspace.resolve()
    if candidate != workspace_resolved and workspace_resolved not in candidate.parents:
        raise RepositoryPathError(f"Ścieżka wychodzi poza workspace: {relative}")
    return candidate


def path_within_scope(relative: str, allowed_scope: list[str]) -> bool:
    """True when ``relative`` is the scope entry itself or lives under one."""
    target = PurePosixPath(relative)
    for entry in allowed_scope:
        allowed = PurePosixPath(entry)
        if target == allowed or allowed in target.parents:
            return True
    return False


def git_changed_paths(workspace: Path) -> set[str]:
    """Paths Git currently reports as changed, from a real ``git status``."""
    output = run_git(workspace, "status", "--porcelain")
    changed: set[str] = set()
    for line in output.splitlines():
        if not line.strip():
            continue
        entry = line[3:] if len(line) > 3 else ""
        if " -> " in entry:
            entry = entry.split(" -> ", 1)[1]
        entry = entry.strip().strip('"')
        if entry:
            changed.add(entry)
    return changed


class RepositoryWriteOperation(StrictModel):
    """One declared mutation. ``expected_sha256`` is the optimistic-concurrency
    guard: supplying it turns a blind overwrite into a stale-state rejection."""

    kind: Literal["create", "update", "delete"]
    path: str = Field(min_length=1)
    content: str | None = None
    expected_sha256: str | None = None

    @field_validator("expected_sha256")
    @classmethod
    def valid_expected(cls, value: str | None) -> str | None:
        if value is not None and not WZOR_SHA256.fullmatch(value):
            raise ValueError("expected_sha256 musi być SHA-256")
        return value

    @model_validator(mode="after")
    def content_matches_kind(self) -> RepositoryWriteOperation:
        if self.kind in {"create", "update"}:
            if self.content is None:
                raise ValueError(f"{self.kind} wymaga content")
            if len(self.content.encode()) > MAX_FILE_BYTES:
                raise ValueError(f"content przekracza limit {MAX_FILE_BYTES} bajtów")
        if self.kind == "delete" and self.content is not None:
            raise ValueError("delete nie może deklarować content")
        if self.kind == "create" and self.expected_sha256 is not None:
            raise ValueError("create nie może deklarować expected_sha256")
        return self


class RepositoryWriteRequest(StrictModel):
    repository: str = Field(min_length=1)
    reason: str = Field(min_length=3)
    operations: list[RepositoryWriteOperation] = Field(min_length=1, max_length=MAX_OPERATIONS)
    allowed_scope: list[str] = Field(min_length=1)
    expected_source_commit: str | None = None
    mission_id: str | None = Field(default=None, min_length=3)
    idempotency_key: str = Field(min_length=8, max_length=128)

    @model_validator(mode="after")
    def unique_paths(self) -> RepositoryWriteRequest:
        seen = [operation.path for operation in self.operations]
        if len(seen) != len(set(seen)):
            raise ValueError("Ścieżki operacji muszą być unikalne")
        return self

    def fingerprint(self) -> str:
        return canonical_sha256(self.model_dump(mode="json"))


class RepositoryWriteRollbackPlan(StrictModel):
    """Everything needed to put the workspace back exactly as it was."""

    workspace: str
    entries: dict[str, str | None]
    created_paths: list[str]

    def restore(self) -> None:
        root = Path(self.workspace)
        for relative, encoded in sorted(self.entries.items()):
            target = root / relative
            if encoded is None:
                target.unlink(missing_ok=True)
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(base64.b64decode(encoded))
        for relative in self.created_paths:
            (root / relative).unlink(missing_ok=True)


def repository_file_state(workspace: Path, relative: str) -> dict[str, JsonValue]:
    """Observed state of one path -- never the state somebody claimed it had."""
    target = workspace / relative
    if not target.is_file():
        return {"path": relative, "exists": False, "sha256": None, "size": None}
    payload = target.read_bytes()
    return {
        "path": relative,
        "exists": True,
        "sha256": content_sha256(payload),
        "size": len(payload),
    }


VerifierResult = tuple[bool, dict[str, JsonValue], str | None]
RepositoryVerifier = Callable[[Path, RepositoryWriteRequest, set[str]], VerifierResult]


def default_repository_verifier(
    workspace: Path,
    request: RepositoryWriteRequest,
    changed_before: set[str],
) -> VerifierResult:
    """Independent postcondition check.

    Takes no argument from the executor describing what it believes happened --
    only the request that was asked for and the Git state observed beforehand.
    Everything else is re-read from disk.
    """
    observed: dict[str, JsonValue] = {}
    files: dict[str, JsonValue] = {}
    for operation in request.operations:
        state = repository_file_state(workspace, operation.path)
        files[operation.path] = state
        if operation.kind == "delete":
            if state["exists"]:
                observed["files"] = files
                return False, observed, f"Plik nadal istnieje po delete: {operation.path}"
            continue
        if not state["exists"]:
            observed["files"] = files
            return False, observed, f"Plik nie istnieje po {operation.kind}: {operation.path}"
        expected = content_sha256((operation.content or "").encode())
        if state["sha256"] != expected:
            observed["files"] = files
            return False, observed, f"Zawartość pliku nie zgadza się z żądaniem: {operation.path}"
    observed["files"] = files

    changed_after = git_changed_paths(workspace)
    delta = sorted(changed_after - changed_before)
    observed["git_changed_delta"] = cast(JsonValue, delta)
    out_of_scope = [item for item in delta if not path_within_scope(item, request.allowed_scope)]
    if out_of_scope:
        observed["out_of_scope"] = cast(JsonValue, out_of_scope)
        return False, observed, f"Mutacja poza zadeklarowanym zakresem: {', '.join(out_of_scope)}"
    return True, observed, None


class RepositoryWriteExecutor:
    """Fail-closed executor for ``repository.write``."""

    identity = "osa-runtime:repository-write-executor:v1"
    verifier_identity = "osa-runtime:repository-write-postcondition-verifier:v1"
    capability_id = CAPABILITY_ID

    def __init__(
        self,
        verifier: RepositoryVerifier = default_repository_verifier,
        backup_root: Path | None = None,
    ) -> None:
        self.verifier = verifier
        self.backup_root = backup_root

    def _blocked(
        self,
        request: RepositoryWriteRequest,
        operation_id: str,
        source_state: dict[str, JsonValue],
        reason: str,
    ) -> CapabilityExecutionReceipt:
        target_state: dict[str, JsonValue] = {"applied": False}
        return CapabilityExecutionReceipt(
            capability_id=CAPABILITY_ID,
            operation_id=operation_id,
            operation_hash=canonical_sha256(
                {"capability": CAPABILITY_ID, "request": request.model_dump(mode="json")}
            ),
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
            exact_assertion="Operacja odrzucona przed jakąkolwiek mutacją filesystemu.",
        )

    def execute(self, request: RepositoryWriteRequest) -> CapabilityExecutionReceipt:
        operation_id = new_operation_id()
        workspace = resolve_workspace(request.repository)
        head = current_commit(workspace)
        source_state: dict[str, JsonValue] = {
            "workspace": str(workspace),
            "source_commit": head,
            "files": {},
        }
        operation_hash = canonical_sha256(
            {"capability": CAPABILITY_ID, "request": request.model_dump(mode="json")}
        )

        if request.expected_source_commit is not None and request.expected_source_commit != head:
            return self._blocked(
                request,
                operation_id,
                source_state,
                f"Źródłowy commit nie zgadza się: oczekiwano {request.expected_source_commit}, jest {head}",
            )

        # Validate everything before mutating anything: a partially applied
        # batch would leave the workspace in a state no receipt describes.
        resolved: dict[str, Path] = {}
        pre_files: dict[str, JsonValue] = {}
        try:
            for operation in request.operations:
                if not path_within_scope(operation.path, request.allowed_scope):
                    raise RepositoryScopeError(f"Ścieżka poza allowed_scope: {operation.path}")
                resolved[operation.path] = resolve_repo_relative(workspace, operation.path)
                state = repository_file_state(workspace, operation.path)
                pre_files[operation.path] = state
                if operation.kind == "create" and state["exists"]:
                    raise RepositoryStateError(f"create na istniejącym pliku: {operation.path}")
                if operation.kind in {"update", "delete"} and not state["exists"]:
                    raise RepositoryStateError(f"{operation.kind} na nieistniejącym pliku: {operation.path}")
                if operation.expected_sha256 is not None and state["sha256"] != operation.expected_sha256:
                    raise RepositoryStateError(
                        f"Nieaktualny stan pliku {operation.path}: oczekiwano {operation.expected_sha256}"
                    )
        except RepositoryWriteError as exc:
            source_state["files"] = pre_files
            return self._blocked(request, operation_id, source_state, str(exc))
        source_state["files"] = pre_files

        changed_before = git_changed_paths(workspace)
        source_state["git_changed_before"] = cast(JsonValue, sorted(changed_before))

        rollback_plan = self._build_rollback_plan(workspace, request, pre_files)
        rollback_reference = self._persist_rollback_plan(rollback_plan, operation_id)

        self._apply(request, resolved)

        verified, observed, failure = self.verifier(workspace, request, changed_before)
        target_state: dict[str, JsonValue] = {
            "applied": True,
            "workspace": str(workspace),
            "observed": observed,
        }
        evidence_digest = canonical_sha256({"source": source_state, "target": target_state})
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
            failure_reason=None if verified else (failure or "Weryfikacja postcondition nie powiodła się"),
            evidence_digest=evidence_digest,
            rollback_reference=rollback_reference,
            verification_method="independent-filesystem-and-git-reread",
            exact_assertion=(
                "Zawartość każdego pliku odczytana ponownie z dysku po zapisie oraz delta "
                "git status ograniczona do allowed_scope."
            ),
        )

    def _build_rollback_plan(
        self,
        workspace: Path,
        request: RepositoryWriteRequest,
        pre_files: dict[str, JsonValue],
    ) -> RepositoryWriteRollbackPlan:
        entries: dict[str, str | None] = {}
        created: list[str] = []
        for operation in request.operations:
            state = pre_files[operation.path]
            assert isinstance(state, dict)
            if not state["exists"]:
                created.append(operation.path)
                continue
            payload = (workspace / operation.path).read_bytes()
            entries[operation.path] = base64.b64encode(payload).decode()
        return RepositoryWriteRollbackPlan(workspace=str(workspace), entries=entries, created_paths=created)

    def _persist_rollback_plan(self, plan: RepositoryWriteRollbackPlan, operation_id: str) -> str:
        root = self.backup_root or Path(tempfile.gettempdir()) / "osa-repository-write-rollback"
        root.mkdir(parents=True, exist_ok=True)
        target = root / f"{operation_id}.json"
        target.write_text(json.dumps(plan.model_dump(mode="json"), ensure_ascii=False), encoding="utf-8")
        return str(target)

    def _apply(self, request: RepositoryWriteRequest, resolved: dict[str, Path]) -> None:
        for operation in request.operations:
            target = resolved[operation.path]
            if operation.kind == "delete":
                target.unlink()
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            self._atomic_write(target, (operation.content or "").encode())

    @staticmethod
    def _atomic_write(target: Path, payload: bytes) -> None:
        """Write through a same-directory temp file and ``os.replace``.

        Same directory matters: ``os.replace`` is only atomic within one
        filesystem, so a temp file elsewhere would silently degrade to a
        copy-then-delete that can be interrupted halfway.
        """
        handle, temporary = tempfile.mkstemp(dir=str(target.parent), prefix=".osa-write-")
        try:
            with os.fdopen(handle, "wb") as stream:
                stream.write(payload)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, target)
        except BaseException:
            Path(temporary).unlink(missing_ok=True)
            raise


def load_rollback_plan(reference: str) -> RepositoryWriteRollbackPlan:
    """Rehydrate a persisted plan so a rollback is a real restore, not a promise."""
    payload = json.loads(Path(reference).read_text(encoding="utf-8"))
    return RepositoryWriteRollbackPlan.model_validate(payload)
