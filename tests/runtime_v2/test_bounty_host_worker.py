from __future__ import annotations

import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

import app.runtime_v2.host_worker as host_worker
from app.runtime_v2.contracts import HostActionRequest, HostActionStatus
from app.runtime_v2.engine import TestsRunError
from app.runtime_v2.host_worker import (
    HostWorkerError,
    apply_unified_patch,
    clone_public_repository,
    execute_patch_host_action,
    normalize_public_github_url,
    validate_unified_patch,
)


def _git(repo: Path, *args: str) -> str:
    completed = subprocess.run(
        ["git", *args],
        cwd=repo,
        capture_output=True,
        text=True,
        check=True,
    )
    return completed.stdout.strip()


def _repo(tmp_path: Path) -> Path:
    repo = tmp_path / "target"
    repo.mkdir()
    _git(repo, "init")
    _git(repo, "config", "user.email", "osa-tests@example.invalid")
    _git(repo, "config", "user.name", "OSA Tests")
    (repo / "calc.py").write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
    (repo / "test_calc.py").write_text(
        "from calc import add\n\ndef test_add():\n    assert add(2, 3) == 5\n",
        encoding="utf-8",
    )
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "baseline")
    return repo.resolve()


def _patch() -> str:
    return """diff --git a/calc.py b/calc.py
index 4a70e09..75985bd 100644
--- a/calc.py
+++ b/calc.py
@@ -1,2 +1,5 @@
 def add(a, b):
     return a + b
+
+def sub(a, b):
+    return a - b
"""


def _request(repo: Path, *, expected_source_commit: str | None = None) -> HostActionRequest:
    return HostActionRequest(
        mission_id="mission-bounty-1",
        skill_id="backend.platform-engineering",
        operation="implement_backend_change",
        repository=str(repo),
        expected_source_commit=expected_source_commit,
        allowed_scope=["calc.py"],
        instructions="Apply the approved patch and run the required tests.",
        constraints=["No changes outside calc.py"],
        required_evidence=[
            "backend.platform-engineering.host_action.git_diff_scope",
            "backend.platform-engineering.host_action.tests_pass",
        ],
    )


def test_public_clone_url_is_strict_and_credential_free():
    assert (
        normalize_public_github_url("https://github.com/openai/openai")
        == "https://github.com/openai/openai.git"
    )
    assert (
        normalize_public_github_url("https://github.com/openai/openai.git")
        == "https://github.com/openai/openai.git"
    )

    for value in (
        "git@github.com:openai/openai.git",
        "https://token@github.com/openai/openai.git",
        "https://github.com:443/openai/openai",
        "https://github.com/openai/openai?token=secret",
        "https://github.com/openai/openai#fragment",
        "https://gitlab.com/openai/openai",
        "https://github.com/openai/openai/extra",
        "https://github.com/open ai/openai",
        "https://github.com/./openai",
    ):
        with pytest.raises(HostWorkerError):
            normalize_public_github_url(value)


def test_public_clone_worker_uses_fresh_secretless_workspace(monkeypatch):
    run_calls: list[list[str]] = []
    rev_parse_calls = 0

    def fake_run(repository, args, **kwargs):
        run_calls.append(list(args))
        return SimpleNamespace(stdout="", stderr="", returncode=0)

    def fake_output(repository, args, **kwargs):
        nonlocal rev_parse_calls
        if args == ["rev-parse", "HEAD"]:
            rev_parse_calls += 1
            return "old" if rev_parse_calls == 1 else "wanted"
        if args == ["remote", "get-url", "origin"]:
            return "https://github.com/acme/runtime.git"
        if args == ["status", "--porcelain"]:
            return ""
        if args == ["branch", "--show-current"]:
            return "main"
        raise AssertionError(args)

    monkeypatch.setattr(host_worker, "_run_git", fake_run)
    monkeypatch.setattr(host_worker, "_git_output", fake_output)
    result = clone_public_repository(
        "https://github.com/acme/runtime",
        expected_source_commit="wanted",
    )

    assert result["origin"] == "https://github.com/acme/runtime.git"
    assert result["head_sha"] == "wanted"
    assert result["branch"] == "main"
    assert result["credential_mode"] == "NONE_PUBLIC_GITHUB_ONLY"
    assert any(call[:2] == ["clone", "--no-tags"] for call in run_calls)
    assert any(call[:2] == ["fetch", "--no-tags"] for call in run_calls)
    assert any(call[:2] == ["checkout", "--detach"] for call in run_calls)


def test_public_clone_worker_accepts_matching_head_without_fetch(tmp_path, monkeypatch):
    run_calls: list[list[str]] = []

    def fake_run(repository, args, **kwargs):
        run_calls.append(list(args))
        return SimpleNamespace(stdout="", stderr="", returncode=0)

    def fake_output(repository, args, **kwargs):
        if args == ["rev-parse", "HEAD"]:
            return "wanted"
        if args == ["remote", "get-url", "origin"]:
            return "https://github.com/acme/runtime.git"
        if args == ["status", "--porcelain"]:
            return ""
        if args == ["branch", "--show-current"]:
            return ""
        raise AssertionError(args)

    monkeypatch.setattr(host_worker, "_run_git", fake_run)
    monkeypatch.setattr(host_worker, "_git_output", fake_output)
    result = clone_public_repository(
        "https://github.com/acme/runtime",
        workspace_root=tmp_path,
        expected_source_commit="wanted",
    )

    assert result["branch"] == "DETACHED"
    assert not any(call and call[0] == "fetch" for call in run_calls)


def test_public_clone_worker_rejects_existing_target(tmp_path, monkeypatch):
    monkeypatch.setattr(host_worker, "uuid4", lambda: SimpleNamespace(hex="1234567890abcdef"))
    target = tmp_path / "repo-acme-runtime-1234567890"
    target.mkdir()

    with pytest.raises(HostWorkerError, match="already exists"):
        clone_public_repository("https://github.com/acme/runtime", workspace_root=tmp_path)


def test_public_clone_worker_rejects_origin_drift(tmp_path, monkeypatch):
    monkeypatch.setattr(
        host_worker,
        "_run_git",
        lambda *args, **kwargs: SimpleNamespace(stdout="", stderr="", returncode=0),
    )

    def fake_output(repository, args, **kwargs):
        if args == ["remote", "get-url", "origin"]:
            return "https://github.com/evil/runtime.git"
        raise AssertionError(args)

    monkeypatch.setattr(host_worker, "_git_output", fake_output)
    with pytest.raises(HostWorkerError, match="origin does not match"):
        clone_public_repository("https://github.com/acme/runtime", workspace_root=tmp_path)


def test_public_clone_worker_rejects_dirty_clone(tmp_path, monkeypatch):
    monkeypatch.setattr(
        host_worker,
        "_run_git",
        lambda *args, **kwargs: SimpleNamespace(stdout="", stderr="", returncode=0),
    )

    def fake_output(repository, args, **kwargs):
        if args == ["remote", "get-url", "origin"]:
            return "https://github.com/acme/runtime.git"
        if args == ["rev-parse", "HEAD"]:
            return "head"
        if args == ["status", "--porcelain"]:
            return " M unsafe.py"
        raise AssertionError(args)

    monkeypatch.setattr(host_worker, "_git_output", fake_output)
    with pytest.raises(HostWorkerError, match="unexpectedly dirty"):
        clone_public_repository("https://github.com/acme/runtime", workspace_root=tmp_path)


def test_patch_rejects_empty_oversize_traversal_binary_and_missing_scope():
    with pytest.raises(HostWorkerError, match="non-empty"):
        validate_unified_patch("", ["src"])
    with pytest.raises(HostWorkerError, match="size limit"):
        validate_unified_patch("x" * 1_000_001, ["src"])

    traversal = """diff --git a/../secret.txt b/../secret.txt
--- a/../secret.txt
+++ b/../secret.txt
@@ -1 +1 @@
-old
+new
"""
    with pytest.raises(HostWorkerError, match="unsafe patch path"):
        validate_unified_patch(traversal, ["src"])
    with pytest.raises(HostWorkerError, match="binary"):
        validate_unified_patch("diff --git a/a b/a\nGIT binary patch\n", ["a"])
    with pytest.raises(HostWorkerError, match="allowed_scope"):
        validate_unified_patch(_patch(), [])


def test_patch_rejects_malformed_rename_no_entries_and_out_of_scope():
    with pytest.raises(HostWorkerError, match="standard unquoted"):
        validate_unified_patch("diff --git quoted quoted\n", ["src"])
    with pytest.raises(HostWorkerError, match="renames"):
        validate_unified_patch("diff --git a/a.py b/b.py\n", ["a.py", "b.py"])
    with pytest.raises(HostWorkerError, match="no diff --git"):
        validate_unified_patch("--- a/a.py\n+++ b/a.py\n", ["a.py"])
    with pytest.raises(HostWorkerError, match="violates allowed_scope"):
        validate_unified_patch(_patch(), ["tests"])


def test_patch_path_rejects_absolute_dot_and_git_paths():
    for value in ("/etc/passwd", "a/.git/config", "a/."):
        with pytest.raises(HostWorkerError):
            host_worker._safe_patch_path(value)
    assert host_worker._path_within_scope("src/app.py", []) is False
    assert host_worker._path_within_scope("src/app.py", ["src"]) is True
    assert host_worker._path_within_scope("other/app.py", ["src"]) is False


def test_git_helper_surfaces_real_command_failure(tmp_path):
    env = host_worker._sanitized_env(tmp_path)
    with pytest.raises(HostWorkerError, match="git command failed"):
        host_worker._run_git(tmp_path, ["definitely-not-a-git-subcommand"], env=env)


def test_changed_files_ignores_empty_status_entry(tmp_path, monkeypatch):
    monkeypatch.setattr(host_worker, "_git_output", lambda *args, **kwargs: "   \n M calc.py")
    assert host_worker._changed_files(tmp_path, env={}) == ["calc.py"]


def test_patch_apply_is_real_and_scope_confined(tmp_path):
    repo = _repo(tmp_path)
    result = apply_unified_patch(repo, _patch(), allowed_scope=["calc.py"])

    assert result["status"] == "APPLIED"
    assert result["changed_files"] == ["calc.py"]
    assert "calc.py" in result["diff_stat"]
    assert len(result["patch_sha256"]) == 64
    assert "def sub" in (repo / "calc.py").read_text(encoding="utf-8")
    assert _git(repo, "status", "--porcelain").strip().endswith("calc.py")


def test_patch_apply_rejects_missing_nested_and_dirty_repository(tmp_path):
    with pytest.raises(HostWorkerError, match="does not exist"):
        apply_unified_patch(tmp_path / "absent", _patch(), allowed_scope=["calc.py"])

    repo = _repo(tmp_path)
    nested = repo / "nested"
    nested.mkdir()
    with pytest.raises(HostWorkerError, match="top-level"):
        apply_unified_patch(nested, _patch(), allowed_scope=["calc.py"])

    (repo / "dirty.txt").write_text("dirty", encoding="utf-8")
    with pytest.raises(HostWorkerError, match="clean working tree"):
        apply_unified_patch(repo, _patch(), allowed_scope=["calc.py"])


def test_patch_apply_rejects_patch_that_git_cannot_apply(tmp_path):
    repo = _repo(tmp_path)
    impossible = _patch().replace("return a + b", "return something_that_is_not_here")
    with pytest.raises(HostWorkerError, match="git command failed"):
        apply_unified_patch(repo, impossible, allowed_scope=["calc.py"])


def test_patch_apply_rejects_changed_file_drift(tmp_path, monkeypatch):
    repo = _repo(tmp_path)
    monkeypatch.setattr(host_worker, "_changed_files", lambda *args, **kwargs: ["other.py"])
    with pytest.raises(HostWorkerError, match="changed-file set drift"):
        apply_unified_patch(repo, _patch(), allowed_scope=["calc.py"])


def test_patch_apply_rechecks_scope_after_application(tmp_path, monkeypatch):
    repo = _repo(tmp_path)
    decisions = iter((True, False))
    monkeypatch.setattr(host_worker, "_path_within_scope", lambda *args, **kwargs: next(decisions))
    with pytest.raises(HostWorkerError, match="escaped allowed_scope"):
        apply_unified_patch(repo, _patch(), allowed_scope=["calc.py"])


def test_host_action_returns_claimed_result_only_after_real_tests(tmp_path):
    repo = _repo(tmp_path)
    head = _git(repo, "rev-parse", "HEAD")
    result = execute_patch_host_action(
        _request(repo, expected_source_commit=head),
        _patch(),
        test_argv=["python", "-m", "pytest", "-q"],
        test_timeout_seconds=60,
    )

    assert result.status is HostActionStatus.SUCCEEDED
    assert result.changed_files == ["calc.py"]
    assert result.source_commit_before == head
    assert result.source_commit_after != head
    assert len(result.source_commit_after or "") == 40
    assert _git(repo, "status", "--porcelain") == ""
    assert _git(repo, "diff", "--name-only", head, result.source_commit_after) == "calc.py"
    assert result.host_metadata["runtime_verification_required"] is True
    assert result.host_metadata["result_commit_created"] is True
    assert result.test_results[0]["status"] == "PASS"


def test_host_action_can_return_failed_test_evidence(tmp_path, monkeypatch):
    repo = _repo(tmp_path)
    monkeypatch.setattr(
        host_worker,
        "tests_run",
        lambda *args, **kwargs: {
            "command": ["python", "-m", "pytest"],
            "cwd": str(repo),
            "exit_code": 1,
            "duration_seconds": 0.01,
            "stdout": "",
            "stderr": "failure",
            "status": "FAIL",
            "timed_out": False,
        },
    )
    result = execute_patch_host_action(
        _request(repo),
        _patch(),
        test_argv=["python", "-m", "pytest"],
    )
    assert result.status is HostActionStatus.FAILED
    assert result.test_results[0]["exit_code"] == 1


def test_host_action_records_tests_run_error_as_failure(tmp_path, monkeypatch):
    repo = _repo(tmp_path)

    def fail_tests(*args, **kwargs):
        raise TestsRunError("not allowed")

    monkeypatch.setattr(host_worker, "tests_run", fail_tests)
    result = execute_patch_host_action(
        _request(repo),
        _patch(),
        test_argv=["python", "-m", "pytest"],
    )
    assert result.status is HostActionStatus.FAILED
    assert result.test_results[0]["stderr"] == "not allowed"
    assert result.test_results[0]["exit_code"] is None


def test_host_action_rejects_missing_repository(tmp_path):
    request = _request(tmp_path / "absent")
    with pytest.raises(HostWorkerError, match="not a local cloned workspace"):
        execute_patch_host_action(request, _patch(), test_argv=["python", "-m", "pytest"])


def test_host_action_fails_closed_on_source_drift(tmp_path):
    repo = _repo(tmp_path)
    request = _request(repo, expected_source_commit="deadbeef")
    with pytest.raises(HostWorkerError, match="source commit drift"):
        execute_patch_host_action(request, _patch(), test_argv=["python", "-m", "pytest", "-q"])
