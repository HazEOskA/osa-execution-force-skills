from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from app.runtime_v2.contracts import HostActionRequest, HostActionStatus
from app.runtime_v2.host_worker import (
    HostWorkerError,
    apply_unified_patch,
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
        "https://github.com/openai/openai?token=secret",
        "https://gitlab.com/openai/openai",
        "https://github.com/openai/openai/extra",
    ):
        with pytest.raises(HostWorkerError):
            normalize_public_github_url(value)


def test_patch_rejects_traversal_binary_and_missing_scope():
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


def test_patch_rejects_out_of_scope_change():
    with pytest.raises(HostWorkerError, match="violates allowed_scope"):
        validate_unified_patch(_patch(), ["tests"])


def test_patch_apply_is_real_and_scope_confined(tmp_path):
    repo = _repo(tmp_path)
    result = apply_unified_patch(repo, _patch(), allowed_scope=["calc.py"])

    assert result["status"] == "APPLIED"
    assert result["changed_files"] == ["calc.py"]
    assert "def sub" in (repo / "calc.py").read_text(encoding="utf-8")
    assert _git(repo, "status", "--porcelain").strip().endswith("calc.py")


def test_host_action_returns_claimed_result_only_after_real_tests(tmp_path):
    repo = _repo(tmp_path)
    head = _git(repo, "rev-parse", "HEAD")
    request = HostActionRequest(
        mission_id="mission-bounty-1",
        skill_id="backend.platform-engineering",
        operation="implement_backend_change",
        repository=str(repo),
        expected_source_commit=head,
        allowed_scope=["calc.py"],
        instructions="Apply the approved patch and run the required tests.",
        constraints=["No changes outside calc.py"],
        required_evidence=[
            "backend.platform-engineering.host_action.git_diff_scope",
            "backend.platform-engineering.host_action.tests_pass",
        ],
    )

    result = execute_patch_host_action(
        request,
        _patch(),
        test_argv=["python", "-m", "pytest", "-q"],
        test_timeout_seconds=60,
    )

    assert result.status is HostActionStatus.SUCCEEDED
    assert result.changed_files == ["calc.py"]
    assert result.source_commit_before == head
    assert result.source_commit_after == head
    assert result.host_metadata["runtime_verification_required"] is True
    assert result.test_results[0]["status"] == "PASS"


def test_host_action_fails_closed_on_source_drift(tmp_path):
    repo = _repo(tmp_path)
    request = HostActionRequest(
        mission_id="mission-bounty-2",
        skill_id="backend.platform-engineering",
        operation="implement_backend_change",
        repository=str(repo),
        expected_source_commit="deadbeef",
        allowed_scope=["calc.py"],
        instructions="Apply the approved patch.",
        required_evidence=["backend.platform-engineering.host_action.git_diff_scope"],
    )
    with pytest.raises(HostWorkerError, match="source commit drift"):
        execute_patch_host_action(request, _patch(), test_argv=["python", "-m", "pytest", "-q"])
