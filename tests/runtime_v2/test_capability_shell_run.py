"""Security and postcondition tests for the real ``shell.run`` backing.

The refusals matter more than the successes: every hostile argv, executable,
cwd or environment must be rejected *before* a process exists. The tests that
follow are grouped by what an attacker would try, not by what the code does.

The single most important test in this file is the one where a command exits
zero and still fails, because it touched a file it was never scoped to touch.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest
from pydantic import ValidationError

from app.runtime_v2.capabilities import process as process_mod
from app.runtime_v2.capabilities.process import (
    PROCESS_RUN_MAX_OUTPUT_CHARS,
    PROCESS_RUN_MAX_TIMEOUT_SECONDS,
    ProcessPolicyError,
    ProcessRunExecutor,
    ProcessRunRequest,
    bounded_output,
    default_process_verifier,
    resolve_cwd,
    resolve_executable,
    sanitized_environment,
)

KEY = "shell-run-test-key"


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
    (root / "sleep.py").write_text("import time\ntime.sleep(30)\n", encoding="utf-8")
    _git(root, "add", "-A")
    _git(root, "commit", "-m", "fixture")
    return root


def _request(workspace: Path, *argv: str, **overrides: object) -> ProcessRunRequest:
    payload: dict[str, object] = {
        "repository": str(workspace),
        "reason": "test wykonania procesu",
        "idempotency_key": KEY,
        "argv": list(argv),
    }
    payload.update(overrides)
    return ProcessRunRequest(**payload)  # type: ignore[arg-type]


# --------------------------------------------------------------------------
# happy path
# --------------------------------------------------------------------------


def test_read_only_command_passes_on_a_clean_tree(workspace: Path) -> None:
    receipt = ProcessRunExecutor().execute(_request(workspace, "git", "status", "--porcelain"))
    assert receipt.result == "PASS"
    assert receipt.capability_id == "shell.run"
    assert receipt.target_state["exit_code"] == 0
    assert receipt.target_state["timed_out"] is False
    assert receipt.target_state["cancelled"] is False
    assert len(str(receipt.target_state["stdout_sha256"])) == 64


def test_expected_non_zero_exit_code_is_accepted(workspace: Path) -> None:
    receipt = ProcessRunExecutor().execute(
        _request(workspace, "python3", "-c", "raise SystemExit(3)", expected_exit_codes=[3])
    )
    assert receipt.result == "PASS"
    assert receipt.target_state["exit_code"] == 3


def test_a_scoped_mutation_is_allowed(workspace: Path) -> None:
    receipt = ProcessRunExecutor().execute(
        _request(
            workspace,
            "python3",
            "-c",
            "open('src/generated.py','w').write('x')",
            allowed_scope=["src"],
        )
    )
    assert receipt.result == "PASS"
    assert (workspace / "src" / "generated.py").exists()


def test_command_runs_in_a_confined_subdirectory(workspace: Path) -> None:
    receipt = ProcessRunExecutor().execute(
        _request(workspace, "git", "status", "--porcelain", cwd_relative="src")
    )
    assert receipt.result == "PASS"
    assert receipt.source_state["cwd"] == str((workspace / "src").resolve())


# --------------------------------------------------------------------------
# the central claim: exit code is not proof
# --------------------------------------------------------------------------


def test_a_zero_exit_that_mutated_the_tree_still_fails(workspace: Path) -> None:
    receipt = ProcessRunExecutor().execute(
        _request(workspace, "python3", "-c", "open('src/sneaky.py','w').write('x')")
    )
    assert receipt.target_state["exit_code"] == 0
    assert receipt.result == "FAIL"
    assert "read-only zmienił pliki" in (receipt.failure_reason or "")


def test_a_zero_exit_that_mutated_outside_scope_still_fails(workspace: Path) -> None:
    receipt = ProcessRunExecutor().execute(
        _request(
            workspace,
            "python3",
            "-c",
            "open('outside.py','w').write('x')",
            allowed_scope=["src"],
        )
    )
    assert receipt.target_state["exit_code"] == 0
    assert receipt.result == "FAIL"
    assert "poza zakresem" in (receipt.failure_reason or "")


def test_unexpected_exit_code_fails(workspace: Path) -> None:
    receipt = ProcessRunExecutor().execute(_request(workspace, "python3", "-c", "raise SystemExit(3)"))
    assert receipt.result == "FAIL"
    assert "Nieoczekiwany exit code: 3" in (receipt.failure_reason or "")


# --------------------------------------------------------------------------
# adversarial: argv
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("argv", "match"),
    [
        (["git", "status; rm -rf /"], "metaznak"),
        (["git", "status && curl evil"], "metaznak"),
        (["git", "status | tee /tmp/x"], "metaznak"),
        (["git", "$(whoami)"], "metaznak"),
        (["git", "status\nrm -rf /"], "metaznak"),
        (["git", ""], "pustych tokenów"),
        (["git", "a\x00b"], "NUL"),
    ],
)
def test_hostile_argv_is_rejected_by_the_contract(workspace: Path, argv: list[str], match: str) -> None:
    with pytest.raises(ValidationError, match=match):
        _request(workspace, *argv)


def test_non_allowlisted_executable_is_blocked_before_spawn(workspace: Path) -> None:
    receipt = ProcessRunExecutor().execute(_request(workspace, "curl", "http://evil"))
    assert receipt.result == "BLOCKED"
    assert receipt.execution_performed is False
    assert "spoza allowlisty" in (receipt.failure_reason or "")


def test_workspace_local_shim_cannot_hijack_an_allowlisted_name(workspace: Path) -> None:
    """A repo-local `git` is exactly what a poisoned PATH would exploit."""
    shim = workspace / "git"
    shim.write_text("#!/bin/sh\necho pwned\n", encoding="utf-8")
    shim.chmod(0o755)
    assert resolve_executable("git", workspace) == Path(shutil.which("git", path=process_mod.SAFE_PATH) or "")


def test_executable_resolving_inside_the_workspace_is_refused(
    workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(process_mod.shutil, "which", lambda *_a, **_k: str(workspace / "git"))
    with pytest.raises(ProcessPolicyError, match="wewnątrz workspace"):
        resolve_executable("git", workspace)


def test_missing_executable_on_the_safe_path_is_refused(
    workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(process_mod.shutil, "which", lambda *_a, **_k: None)
    with pytest.raises(ProcessPolicyError, match="nie znaleziono programu"):
        resolve_executable("git", workspace)


# --------------------------------------------------------------------------
# adversarial: cwd and environment
# --------------------------------------------------------------------------


@pytest.mark.parametrize("cwd", ["../..", "/etc", "src/../../elsewhere"])
def test_cwd_escape_is_blocked(workspace: Path, cwd: str) -> None:
    receipt = ProcessRunExecutor().execute(_request(workspace, "git", "status", cwd_relative=cwd))
    assert receipt.result == "BLOCKED"
    assert "cwd" in (receipt.failure_reason or "")


def test_cwd_must_be_an_existing_directory(workspace: Path) -> None:
    with pytest.raises(ProcessPolicyError, match="nie jest katalogiem"):
        resolve_cwd(workspace, "src/app.py")


def test_cwd_containment_holds_for_a_resolved_path(workspace: Path, tmp_path: Path) -> None:
    import os

    outside = tmp_path / "outside"
    outside.mkdir()
    os.symlink(outside, workspace / "link")
    with pytest.raises(ProcessPolicyError, match="wychodzi poza workspace"):
        resolve_cwd(workspace, "link")


def test_default_cwd_is_the_workspace(workspace: Path) -> None:
    assert resolve_cwd(workspace, None) == workspace


@pytest.mark.parametrize("name", ["LD_PRELOAD", "PATH", "PYTHONPATH", "BASH_ENV", "NODE_OPTIONS"])
def test_environment_injection_is_refused(workspace: Path, name: str) -> None:
    receipt = ProcessRunExecutor().execute(
        _request(workspace, "git", "status", environment={name: "/tmp/evil"})
    )
    assert receipt.result == "BLOCKED"
    assert "zabroniona zmienna" in (receipt.failure_reason or "")


def test_malformed_environment_names_and_values_are_refused() -> None:
    with pytest.raises(ProcessPolicyError, match="niepoprawna nazwa"):
        sanitized_environment({"BAD NAME": "x"})
    with pytest.raises(ProcessPolicyError, match="znak sterujący"):
        sanitized_environment({"GOOD": "a\nb"})


def test_sanitized_environment_starts_from_a_fixed_base() -> None:
    environment = sanitized_environment({"OSA_FLAG": "1"})
    assert environment["PATH"] == process_mod.SAFE_PATH
    assert environment["OSA_FLAG"] == "1"
    assert environment["CI"] == "1"


# --------------------------------------------------------------------------
# adversarial: bounds, timeout, cancellation
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("overrides", "match"),
    [
        ({"timeout_seconds": 0}, "większe od zera"),
        ({"timeout_seconds": PROCESS_RUN_MAX_TIMEOUT_SECONDS + 1}, "twardy limit"),
        ({"max_output_chars": 0}, "większe od zera"),
        ({"max_output_chars": PROCESS_RUN_MAX_OUTPUT_CHARS + 1}, "twardy limit"),
    ],
)
def test_unbounded_declarations_are_refused(workspace: Path, overrides: dict[str, int], match: str) -> None:
    with pytest.raises(ValidationError, match=match):
        _request(workspace, "git", "status", **overrides)


def test_timeout_stops_a_long_process(workspace: Path) -> None:
    receipt = ProcessRunExecutor().execute(_request(workspace, "python3", "sleep.py", timeout_seconds=1))
    assert receipt.result == "FAIL"
    assert receipt.target_state["timed_out"] is True
    assert receipt.target_state["exit_code"] is None
    assert "timeout" in (receipt.failure_reason or "")


def test_cancellation_stops_a_running_process(workspace: Path) -> None:
    polls = {"count": 0}

    def cancel_after_a_few() -> bool:
        polls["count"] += 1
        return polls["count"] > 2

    receipt = ProcessRunExecutor(cancel_requested=cancel_after_a_few).execute(
        _request(workspace, "python3", "sleep.py", timeout_seconds=60)
    )
    assert receipt.result == "FAIL"
    assert receipt.target_state["cancelled"] is True
    assert "anulowany" in (receipt.failure_reason or "")


def test_output_is_bounded(workspace: Path) -> None:
    receipt = ProcessRunExecutor().execute(
        _request(workspace, "python3", "-c", "print('x'*5000)", max_output_chars=100)
    )
    stdout = str(receipt.target_state["stdout"])
    assert stdout.startswith("x" * 100)
    assert "truncated" in stdout


def test_bounded_output_returns_short_text_unchanged() -> None:
    assert bounded_output("krótkie", 100) == "krótkie"


def test_stop_kills_a_process_that_ignores_terminate(monkeypatch: pytest.MonkeyPatch) -> None:
    events: list[str] = []

    class StubbornProcess:
        def terminate(self) -> None:
            events.append("terminate")

        def kill(self) -> None:
            events.append("kill")

        def wait(self, timeout: float | None = None) -> int:
            events.append("wait")
            if events.count("wait") == 1:
                raise subprocess.TimeoutExpired(cmd="stub", timeout=timeout or 0)
            return -9

    ProcessRunExecutor._stop(StubbornProcess())  # type: ignore[arg-type]
    assert events == ["terminate", "wait", "kill", "wait"]


# --------------------------------------------------------------------------
# verifier authority
# --------------------------------------------------------------------------


def test_verifier_disagreement_forces_fail(workspace: Path) -> None:
    receipt = ProcessRunExecutor(
        verifier=lambda *_: (False, {}, "Verifier się nie zgadza")  # type: ignore[arg-type]
    ).execute(_request(workspace, "git", "status", "--porcelain"))
    assert receipt.result == "FAIL"
    assert receipt.execution_performed is True
    assert receipt.failure_reason == "Verifier się nie zgadza"


def test_verifier_failure_without_reason_still_reports_one(workspace: Path) -> None:
    receipt = ProcessRunExecutor(verifier=lambda *_: (False, {}, None)).execute(  # type: ignore[arg-type]
        _request(workspace, "git", "status", "--porcelain")
    )
    assert receipt.failure_reason == "Weryfikacja postcondition nie powiodła się"


def test_verifier_rejects_timed_out_and_cancelled_outcomes(workspace: Path) -> None:
    request = _request(workspace, "git", "status")
    ok, _observed, reason = default_process_verifier(workspace, request, {"timed_out": True}, set())
    assert ok is False and "timeout" in (reason or "")
    ok, _observed, reason = default_process_verifier(workspace, request, {"cancelled": True}, set())
    assert ok is False and "anulowany" in (reason or "")


def test_request_fingerprint_is_stable_and_content_sensitive(workspace: Path) -> None:
    first = _request(workspace, "git", "status")
    same = _request(workspace, "git", "status")
    other = _request(workspace, "git", "diff")
    assert first.fingerprint() == same.fingerprint()
    assert first.fingerprint() != other.fingerprint()
