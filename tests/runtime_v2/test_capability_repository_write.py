"""Security and postcondition tests for the real ``repository.write`` backing.

This capability is the first one that can change the repository, so the tests
that matter most are the refusals. Every hostile path here must be rejected
*before* any byte reaches the filesystem -- a rejection afterwards would mean
the mutation already happened.

The containment tests deliberately weaken one guard at a time to prove the
next guard still holds on its own. A barrier that is only ever exercised
behind another barrier has not actually been tested.
"""

from __future__ import annotations

import base64
import json
import os
import subprocess
import tempfile
from pathlib import Path

import pytest
from pydantic import ValidationError

from app.runtime_v2.capabilities import repository as repo_mod
from app.runtime_v2.capabilities.contracts import (
    CapabilityExecutionReceipt,
    WorkspaceResolutionError,
    canonical_sha256,
    content_sha256,
    current_commit,
    new_operation_id,
    resolve_workspace,
    run_git,
    utc_now,
)
from app.runtime_v2.capabilities.repository import (
    MAX_FILE_BYTES,
    RepositoryPathError,
    RepositoryWriteExecutor,
    RepositoryWriteOperation,
    RepositoryWriteRequest,
    RepositoryWriteRollbackPlan,
    default_repository_verifier,
    git_changed_paths,
    load_rollback_plan,
    path_within_scope,
    repository_file_state,
    resolve_repo_relative,
)

KEY = "repository-write-test-key"


def _git(root: Path, *arguments: str) -> None:
    subprocess.run(
        ["git", "-c", "user.name=OSA", "-c", "user.email=osa@example.invalid", *arguments],
        cwd=root,
        check=True,
        capture_output=True,
        text=True,
    )


@pytest.fixture
def workspace(tmp_path: Path) -> Path:
    root = tmp_path / "workspace"
    (root / "src").mkdir(parents=True)
    _git(root, "init", "--initial-branch", "main")
    (root / "src" / "app.py").write_text("original\n", encoding="utf-8")
    (root / "README.md").write_text("readme\n", encoding="utf-8")
    _git(root, "add", "-A")
    _git(root, "commit", "-m", "fixture")
    return root


def _request(
    workspace: Path, *operations: RepositoryWriteOperation, **overrides: object
) -> RepositoryWriteRequest:
    payload: dict[str, object] = {
        "repository": str(workspace),
        "reason": "test mutacji repozytorium",
        "allowed_scope": ["src"],
        "idempotency_key": KEY,
        "operations": list(operations),
    }
    payload.update(overrides)
    return RepositoryWriteRequest(**payload)  # type: ignore[arg-type]


# --------------------------------------------------------------------------
# happy path + independent verification
# --------------------------------------------------------------------------


def test_update_and_create_are_applied_and_independently_verified(workspace: Path) -> None:
    executor = RepositoryWriteExecutor()
    receipt = executor.execute(
        _request(
            workspace,
            RepositoryWriteOperation(kind="update", path="src/app.py", content="zmienione\n"),
            RepositoryWriteOperation(kind="create", path="src/nowy.py", content="print(1)\n"),
        )
    )
    assert receipt.result == "PASS"
    assert receipt.execution_performed is True
    assert receipt.postcondition_verified is True
    assert receipt.verifier_identity == RepositoryWriteExecutor.verifier_identity
    assert receipt.capability_id == "repository.write"
    assert (workspace / "src" / "app.py").read_text(encoding="utf-8") == "zmienione\n"
    assert (workspace / "src" / "nowy.py").read_text(encoding="utf-8") == "print(1)\n"
    assert receipt.target_state["observed"]["git_changed_delta"] == ["src/app.py", "src/nowy.py"]


def test_delete_is_applied_and_verified(workspace: Path) -> None:
    executor = RepositoryWriteExecutor()
    receipt = executor.execute(
        _request(workspace, RepositoryWriteOperation(kind="delete", path="src/app.py"))
    )
    assert receipt.result == "PASS"
    assert not (workspace / "src" / "app.py").exists()


def test_expected_sha256_matching_current_state_is_accepted(workspace: Path) -> None:
    digest = content_sha256(b"original\n")
    receipt = RepositoryWriteExecutor().execute(
        _request(
            workspace,
            RepositoryWriteOperation(
                kind="update", path="src/app.py", content="nowe\n", expected_sha256=digest
            ),
        )
    )
    assert receipt.result == "PASS"


def test_matching_expected_source_commit_is_accepted(workspace: Path) -> None:
    head = current_commit(workspace)
    assert head is not None
    receipt = RepositoryWriteExecutor().execute(
        _request(
            workspace,
            RepositoryWriteOperation(kind="update", path="src/app.py", content="nowe\n"),
            expected_source_commit=head,
        )
    )
    assert receipt.result == "PASS"


def test_rollback_plan_restores_previous_state(workspace: Path, tmp_path: Path) -> None:
    backup = tmp_path / "backups"
    executor = RepositoryWriteExecutor(backup_root=backup)
    receipt = executor.execute(
        _request(
            workspace,
            RepositoryWriteOperation(kind="update", path="src/app.py", content="zmienione\n"),
            RepositoryWriteOperation(kind="create", path="src/nowy.py", content="x\n"),
        )
    )
    assert receipt.rollback_reference is not None
    assert Path(receipt.rollback_reference).parent == backup

    load_rollback_plan(receipt.rollback_reference).restore()
    assert (workspace / "src" / "app.py").read_text(encoding="utf-8") == "original\n"
    assert not (workspace / "src" / "nowy.py").exists()


def test_rollback_plan_restores_a_deleted_file(workspace: Path) -> None:
    executor = RepositoryWriteExecutor()
    receipt = executor.execute(
        _request(workspace, RepositoryWriteOperation(kind="delete", path="src/app.py"))
    )
    assert receipt.rollback_reference is not None
    load_rollback_plan(receipt.rollback_reference).restore()
    assert (workspace / "src" / "app.py").read_text(encoding="utf-8") == "original\n"


# --------------------------------------------------------------------------
# adversarial: containment
# --------------------------------------------------------------------------


def test_path_traversal_is_blocked_before_any_write(workspace: Path, tmp_path: Path) -> None:
    receipt = RepositoryWriteExecutor().execute(
        _request(
            workspace,
            RepositoryWriteOperation(kind="create", path="../pwned.txt", content="x"),
            allowed_scope=[".."],
        )
    )
    assert receipt.result == "BLOCKED"
    assert "'..'" in (receipt.failure_reason or "")
    assert receipt.execution_performed is False
    assert not (tmp_path / "pwned.txt").exists()


def test_absolute_path_is_blocked_even_when_scope_allows_it(workspace: Path) -> None:
    receipt = RepositoryWriteExecutor().execute(
        _request(
            workspace,
            RepositoryWriteOperation(kind="create", path="/etc/pwned", content="x"),
            allowed_scope=["/etc"],
        )
    )
    assert receipt.result == "BLOCKED"
    assert "względna" in (receipt.failure_reason or "")


def test_symlink_escape_is_blocked_even_when_scope_allows_it(workspace: Path, tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    os.symlink(outside, workspace / "src" / "escape")
    receipt = RepositoryWriteExecutor().execute(
        _request(
            workspace,
            RepositoryWriteOperation(kind="create", path="src/escape/pwned", content="x"),
            allowed_scope=["src/escape"],
        )
    )
    assert receipt.result == "BLOCKED"
    assert "symlink" in (receipt.failure_reason or "")
    assert not (outside / "pwned").exists()


def test_containment_check_holds_when_the_symlink_guard_is_bypassed(
    workspace: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Defence in depth: disable the symlink guard and the resolved-path
    containment check must still refuse the escape on its own."""
    outside = tmp_path / "outside"
    outside.mkdir()
    os.symlink(outside, workspace / "src" / "escape")
    monkeypatch.setattr(repo_mod, "_reject_symlinked_components", lambda *_: None)
    with pytest.raises(RepositoryPathError, match="wychodzi poza workspace"):
        resolve_repo_relative(workspace, "src/escape/pwned")


def test_out_of_scope_path_is_blocked(workspace: Path) -> None:
    receipt = RepositoryWriteExecutor().execute(
        _request(workspace, RepositoryWriteOperation(kind="create", path="README.md", content="x"))
    )
    assert receipt.result == "BLOCKED"
    assert "allowed_scope" in (receipt.failure_reason or "")
    assert (workspace / "README.md").read_text(encoding="utf-8") == "readme\n"


def test_nul_byte_in_path_is_rejected(workspace: Path) -> None:
    receipt = RepositoryWriteExecutor().execute(
        _request(workspace, RepositoryWriteOperation(kind="create", path="src/a\x00b", content="x"))
    )
    assert receipt.result == "BLOCKED"
    assert "NUL" in (receipt.failure_reason or "")


def test_empty_relative_path_is_rejected(workspace: Path) -> None:
    with pytest.raises(RepositoryPathError, match="pusta"):
        resolve_repo_relative(workspace, ".")


# --------------------------------------------------------------------------
# adversarial: stale / wrong source state
# --------------------------------------------------------------------------


def test_stale_expected_sha256_blocks_the_write(workspace: Path) -> None:
    receipt = RepositoryWriteExecutor().execute(
        _request(
            workspace,
            RepositoryWriteOperation(kind="update", path="src/app.py", content="y", expected_sha256="0" * 64),
        )
    )
    assert receipt.result == "BLOCKED"
    assert "Nieaktualny" in (receipt.failure_reason or "")
    assert (workspace / "src" / "app.py").read_text(encoding="utf-8") == "original\n"


def test_wrong_expected_source_commit_blocks_the_write(workspace: Path) -> None:
    receipt = RepositoryWriteExecutor().execute(
        _request(
            workspace,
            RepositoryWriteOperation(kind="update", path="src/app.py", content="y"),
            expected_source_commit="a" * 40,
        )
    )
    assert receipt.result == "BLOCKED"
    assert "Źródłowy commit" in (receipt.failure_reason or "")


def test_create_on_existing_file_is_blocked(workspace: Path) -> None:
    receipt = RepositoryWriteExecutor().execute(
        _request(workspace, RepositoryWriteOperation(kind="create", path="src/app.py", content="y"))
    )
    assert receipt.result == "BLOCKED"
    assert "istniejącym" in (receipt.failure_reason or "")


@pytest.mark.parametrize("kind", ["update", "delete"])
def test_mutation_of_missing_file_is_blocked(workspace: Path, kind: str) -> None:
    content = "y" if kind == "update" else None
    receipt = RepositoryWriteExecutor().execute(
        _request(workspace, RepositoryWriteOperation(kind=kind, path="src/brak.py", content=content))
    )
    assert receipt.result == "BLOCKED"
    assert "nieistniejącym" in (receipt.failure_reason or "")


def test_a_blocked_batch_applies_none_of_its_operations(workspace: Path) -> None:
    """The second operation is illegal, so the first must not land either."""
    receipt = RepositoryWriteExecutor().execute(
        _request(
            workspace,
            RepositoryWriteOperation(kind="update", path="src/app.py", content="zmienione\n"),
            RepositoryWriteOperation(kind="create", path="src/app.py.bak", content="x"),
            allowed_scope=["src/app.py"],
        )
    )
    assert receipt.result == "BLOCKED"
    assert (workspace / "src" / "app.py").read_text(encoding="utf-8") == "original\n"
    assert not (workspace / "src" / "app.py.bak").exists()


# --------------------------------------------------------------------------
# adversarial: verifier authority
# --------------------------------------------------------------------------


def test_verifier_disagreement_forces_fail_even_after_a_real_write(workspace: Path) -> None:
    """The executor really did write. The verifier says no. FAIL wins."""

    def hostile_verifier(*_: object) -> tuple[bool, dict[str, object], str]:
        return False, {"reason": "verifier disagrees"}, "Verifier nie potwierdził stanu"

    receipt = RepositoryWriteExecutor(verifier=hostile_verifier).execute(  # type: ignore[arg-type]
        _request(workspace, RepositoryWriteOperation(kind="update", path="src/app.py", content="x\n"))
    )
    assert receipt.result == "FAIL"
    assert receipt.execution_performed is True
    assert receipt.postcondition_verified is False
    assert receipt.failure_reason == "Verifier nie potwierdził stanu"


def test_verifier_failure_without_reason_still_reports_a_reason(workspace: Path) -> None:
    receipt = RepositoryWriteExecutor(verifier=lambda *_: (False, {}, None)).execute(  # type: ignore[arg-type]
        _request(workspace, RepositoryWriteOperation(kind="update", path="src/app.py", content="x\n"))
    )
    assert receipt.result == "FAIL"
    assert receipt.failure_reason == "Weryfikacja postcondition nie powiodła się"


def test_receipt_cannot_claim_pass_without_independent_verification() -> None:
    base = {
        "capability_id": "repository.write",
        "operation_id": new_operation_id(),
        "operation_hash": "0" * 64,
        "executor_identity": "x:executor:v1",
        "request_fingerprint": "1" * 64,
        "source_state": {},
        "target_state": {},
        "evidence_digest": "2" * 64,
    }
    with pytest.raises(ValidationError, match="niezależnej weryfikacji"):
        CapabilityExecutionReceipt(
            **base,
            execution_performed=True,
            postcondition_verified=False,
            result="PASS",
            verifier_identity="x:verifier:v1",
        )
    with pytest.raises(ValidationError, match="execution_performed"):
        CapabilityExecutionReceipt(
            **base,
            execution_performed=False,
            postcondition_verified=True,
            result="PASS",
            verifier_identity="x:verifier:v1",
        )
    with pytest.raises(ValidationError, match="verifier_identity"):
        CapabilityExecutionReceipt(
            **base,
            execution_performed=True,
            postcondition_verified=True,
            result="PASS",
        )
    with pytest.raises(ValidationError, match="innego niż PASS"):
        CapabilityExecutionReceipt(
            **base,
            execution_performed=True,
            postcondition_verified=True,
            result="FAIL",
            verifier_identity="x:verifier:v1",
            failure_reason="cokolwiek",
        )
    with pytest.raises(ValidationError, match="failure_reason"):
        CapabilityExecutionReceipt(
            **base,
            execution_performed=False,
            postcondition_verified=False,
            result="BLOCKED",
        )
    with pytest.raises(ValidationError, match="SHA-256"):
        CapabilityExecutionReceipt(
            **{**base, "operation_hash": "nie-sha"},
            execution_performed=False,
            postcondition_verified=False,
            result="BLOCKED",
            failure_reason="powód",
        )


# --------------------------------------------------------------------------
# verifier unit behaviour
# --------------------------------------------------------------------------


def test_verifier_detects_a_missing_file_after_create(workspace: Path) -> None:
    request = _request(workspace, RepositoryWriteOperation(kind="create", path="src/x.py", content="a"))
    ok, observed, reason = default_repository_verifier(workspace, request, set())
    assert ok is False
    assert "nie istnieje" in (reason or "")
    assert observed["files"]["src/x.py"]["exists"] is False


def test_verifier_detects_content_mismatch(workspace: Path) -> None:
    request = _request(workspace, RepositoryWriteOperation(kind="update", path="src/app.py", content="inne"))
    ok, _observed, reason = default_repository_verifier(workspace, request, set())
    assert ok is False
    assert "nie zgadza się" in (reason or "")


def test_verifier_detects_a_file_that_survived_delete(workspace: Path) -> None:
    request = _request(workspace, RepositoryWriteOperation(kind="delete", path="src/app.py"))
    ok, _observed, reason = default_repository_verifier(workspace, request, set())
    assert ok is False
    assert "nadal istnieje" in (reason or "")


def test_verifier_blocks_an_out_of_scope_mutation_it_did_not_request(workspace: Path) -> None:
    """A file changed behind the executor's back must still fail the check."""
    (workspace / "src" / "app.py").write_text("zmienione\n", encoding="utf-8")
    (workspace / "README.md").write_text("skazony\n", encoding="utf-8")
    request = _request(
        workspace, RepositoryWriteOperation(kind="update", path="src/app.py", content="zmienione\n")
    )
    ok, observed, reason = default_repository_verifier(workspace, request, set())
    assert ok is False
    assert "poza zadeklarowanym zakresem" in (reason or "")
    assert observed["out_of_scope"] == ["README.md"]


# --------------------------------------------------------------------------
# request / operation contract validation
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("payload", "match"),
    [
        ({"kind": "create", "path": "a", "content": None}, "create wymaga content"),
        ({"kind": "update", "path": "a", "content": None}, "update wymaga content"),
        ({"kind": "delete", "path": "a", "content": "x"}, "delete nie może deklarować content"),
        (
            {"kind": "create", "path": "a", "content": "x", "expected_sha256": "0" * 64},
            "create nie może deklarować expected_sha256",
        ),
        ({"kind": "update", "path": "a", "content": "x", "expected_sha256": "zz"}, "SHA-256"),
        ({"kind": "create", "path": "a", "content": "x" * (MAX_FILE_BYTES + 1)}, "przekracza limit"),
    ],
)
def test_operation_contract_rejects_malformed_declarations(payload: dict[str, object], match: str) -> None:
    with pytest.raises(ValidationError, match=match):
        RepositoryWriteOperation(**payload)  # type: ignore[arg-type]


def test_duplicate_paths_in_one_request_are_rejected(workspace: Path) -> None:
    with pytest.raises(ValidationError, match="unikalne"):
        _request(
            workspace,
            RepositoryWriteOperation(kind="update", path="src/app.py", content="a"),
            RepositoryWriteOperation(kind="delete", path="src/app.py"),
        )


def test_request_fingerprint_is_stable_and_content_sensitive(workspace: Path) -> None:
    first = _request(workspace, RepositoryWriteOperation(kind="update", path="src/app.py", content="a"))
    same = _request(workspace, RepositoryWriteOperation(kind="update", path="src/app.py", content="a"))
    other = _request(workspace, RepositoryWriteOperation(kind="update", path="src/app.py", content="b"))
    assert first.fingerprint() == same.fingerprint()
    assert first.fingerprint() != other.fingerprint()


# --------------------------------------------------------------------------
# helpers
# --------------------------------------------------------------------------


def test_path_within_scope_matches_entry_and_descendants() -> None:
    assert path_within_scope("src/app.py", ["src"]) is True
    assert path_within_scope("src", ["src"]) is True
    assert path_within_scope("docs/x.md", ["src"]) is False


def test_git_changed_paths_parses_renames_quotes_and_blanks(
    workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    payload = '?? src/new.py\n R  src/old.py -> src/renamed.py\n\n M "src/quoted.py"\nXY\n'
    monkeypatch.setattr(repo_mod, "run_git", lambda *_a, **_k: payload)
    assert git_changed_paths(workspace) == {"src/new.py", "src/renamed.py", "src/quoted.py"}


def test_repository_file_state_reports_absence_and_presence(workspace: Path) -> None:
    missing = repository_file_state(workspace, "src/brak.py")
    assert missing == {"path": "src/brak.py", "exists": False, "sha256": None, "size": None}
    present = repository_file_state(workspace, "src/app.py")
    assert present["exists"] is True
    assert present["sha256"] == content_sha256(b"original\n")
    assert present["size"] == 9


def test_rollback_plan_restores_nested_and_absent_entries(tmp_path: Path) -> None:
    root = tmp_path / "plan"
    (root / "deep").mkdir(parents=True)
    (root / "deep" / "keep.txt").write_text("nowe", encoding="utf-8")
    plan = RepositoryWriteRollbackPlan(
        workspace=str(root),
        entries={
            "deep/keep.txt": base64.b64encode(b"stare").decode(),
            "deep/gone.txt": None,
            "fresh/created.txt": base64.b64encode(b"tresc").decode(),
        },
        created_paths=["deep/extra.txt"],
    )
    (root / "deep" / "extra.txt").write_text("do usuniecia", encoding="utf-8")
    plan.restore()
    assert (root / "deep" / "keep.txt").read_text(encoding="utf-8") == "stare"
    assert not (root / "deep" / "gone.txt").exists()
    assert (root / "fresh" / "created.txt").read_text(encoding="utf-8") == "tresc"
    assert not (root / "deep" / "extra.txt").exists()


def test_default_backup_root_is_used_when_none_is_given(workspace: Path) -> None:
    receipt = RepositoryWriteExecutor().execute(
        _request(workspace, RepositoryWriteOperation(kind="update", path="src/app.py", content="a\n"))
    )
    assert receipt.rollback_reference is not None
    assert (
        Path(receipt.rollback_reference).parent
        == Path(tempfile.gettempdir()) / "osa-repository-write-rollback"
    )


def test_atomic_write_removes_its_temp_file_when_replace_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "target.txt"
    target.write_text("stare", encoding="utf-8")

    def exploding_replace(*_a: object, **_k: object) -> None:
        raise OSError("replace failed")

    monkeypatch.setattr(repo_mod.os, "replace", exploding_replace)
    with pytest.raises(OSError, match="replace failed"):
        RepositoryWriteExecutor._atomic_write(target, b"nowe")
    assert target.read_text(encoding="utf-8") == "stare"
    assert not list(tmp_path.glob(".osa-write-*"))


# --------------------------------------------------------------------------
# workspace resolution contract
# --------------------------------------------------------------------------


def test_resolve_workspace_rejects_blank_and_non_directory(tmp_path: Path) -> None:
    with pytest.raises(WorkspaceResolutionError, match="puste"):
        resolve_workspace("   ")
    with pytest.raises(WorkspaceResolutionError, match="nie jest katalogiem"):
        resolve_workspace(str(tmp_path / "nie-ma"))


def test_resolve_workspace_rejects_a_directory_outside_git(tmp_path: Path) -> None:
    plain = tmp_path / "plain"
    plain.mkdir()
    with pytest.raises(WorkspaceResolutionError, match="zakończył się kodem"):
        resolve_workspace(str(plain))


def test_resolve_workspace_rejects_an_empty_top_level(
    workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(repo_mod, "resolve_workspace", resolve_workspace)
    monkeypatch.setattr("app.runtime_v2.capabilities.contracts.run_git", lambda *_a, **_k: "   \n")
    with pytest.raises(WorkspaceResolutionError, match="git top-level"):
        resolve_workspace(str(workspace))


def test_run_git_reports_a_missing_executable(workspace: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def exploding_run(*_a: object, **_k: object) -> None:
        raise OSError("git nie istnieje")

    monkeypatch.setattr(subprocess, "run", exploding_run)
    with pytest.raises(WorkspaceResolutionError, match="nie powiodło się"):
        run_git(workspace, "status")


def test_current_commit_returns_none_without_commits(tmp_path: Path) -> None:
    empty = tmp_path / "empty"
    empty.mkdir()
    _git(empty, "init", "--initial-branch", "main")
    assert current_commit(empty) is None


def test_load_rollback_plan_round_trips_through_disk(tmp_path: Path) -> None:
    reference = tmp_path / "plan.json"
    payload = {"workspace": str(tmp_path), "entries": {}, "created_paths": []}
    reference.write_text(json.dumps(payload), encoding="utf-8")
    assert load_rollback_plan(str(reference)).workspace == str(tmp_path)


def test_contract_helpers_are_deterministic_and_typed() -> None:
    assert canonical_sha256({"a": 1, "b": 2}) == canonical_sha256({"b": 2, "a": 1})
    assert len(content_sha256(b"x")) == 64
    assert utc_now().tzinfo is not None
    assert new_operation_id() != new_operation_id()
