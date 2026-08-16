"""Security tests for the real tests.run backing.

tests_run is the one capability in this repository that spawns a process, so
its refusals matter more than its successes. Every test here checks that a
dangerous argv is rejected *before* anything is executed -- rejection after a
spawn would already be too late.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

# Imported under an alias: this repository's pytest config collects `test*`,
# and the bare name `tests_run` would be picked up as a test case.
from app.runtime_v2.engine import (
    TESTS_RUN_DEFAULT_TIMEOUT_SECONDS,
    TESTS_RUN_MAX_TIMEOUT_SECONDS,
    TestsRunError,
    _bounded_output,
    resolve_tests_run_timeout,
)
from app.runtime_v2.engine import tests_run as run_tests


@pytest.fixture
def runnable_repo(tmp_path: Path) -> Path:
    root = tmp_path / "tests-run-fixture"
    root.mkdir()
    subprocess.run(
        ["git", "init", "--initial-branch", "tests-run"],
        cwd=root,
        check=True,
        capture_output=True,
        text=True,
    )
    (root / "README.md").write_text("fixture\n", encoding="utf-8")
    subprocess.run(["git", "add", "-A"], cwd=root, check=True)
    subprocess.run(
        [
            "git",
            "-c",
            "user.name=OSA Tests",
            "-c",
            "user.email=osa-tests@example.invalid",
            "commit",
            "-m",
            "fixture",
        ],
        cwd=root,
        check=True,
        capture_output=True,
        text=True,
    )
    return root


# --- refusals happen before any process is spawned ---------------------------


@pytest.mark.parametrize("argv", [[], [""], ["python", ""], [" "]])
def test_empty_or_blank_argv_is_rejected(runnable_repo, argv):
    with pytest.raises(TestsRunError):
        run_tests(str(runnable_repo), argv)


def test_executable_outside_the_allowlist_is_rejected(runnable_repo):
    with pytest.raises(TestsRunError, match="not allowlisted"):
        run_tests(str(runnable_repo), ["curl", "https://example.invalid"])


def test_absolute_path_to_an_unlisted_binary_is_rejected(runnable_repo):
    with pytest.raises(TestsRunError, match="not allowlisted"):
        run_tests(str(runnable_repo), ["/bin/sh", "-c", "echo hi"])


@pytest.mark.parametrize(
    "token",
    [
        "a;rm -rf /",
        "a&&b",
        "a|b",
        "a>out.txt",
        "a<in.txt",
        "$(whoami)",
        "`whoami`",
        "a&b",
    ],
)
def test_shell_metacharacters_are_rejected(runnable_repo, token):
    """Chaining, piping, redirection and substitution must never reach a shell.

    shell=False already prevents interpretation, but an argument carrying these
    characters signals an attempt to shell out, so it is refused outright
    rather than passed through as an inert literal.
    """
    with pytest.raises(TestsRunError, match="forbidden shell metacharacter"):
        run_tests(str(runnable_repo), ["python3", "-c", token])


def test_rejection_happens_without_spawning(monkeypatch, runnable_repo):
    spawned: list[object] = []
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: spawned.append(a))
    with pytest.raises(TestsRunError):
        run_tests(str(runnable_repo), ["curl", "http://example.invalid"])
    assert spawned == [], "a refused argv must never reach subprocess.run"


# --- real execution -----------------------------------------------------------


def test_successful_run_reports_pass_with_bounded_structured_output(runnable_repo):
    result = run_tests(str(runnable_repo), ["python3", "-c", "print('ok')"])
    assert result["status"] == "PASS"
    assert result["exit_code"] == 0
    assert "ok" in result["stdout"]
    assert result["timed_out"] is False
    assert result["cwd"] == str(runnable_repo.resolve())
    assert result["command"] == ["python3", "-c", "print('ok')"]
    assert isinstance(result["duration_seconds"], float)


def test_failing_run_reports_fail_and_does_not_raise(runnable_repo):
    result = run_tests(str(runnable_repo), ["python3", "-c", "raise SystemExit(3)"])
    assert result["status"] == "FAIL"
    assert result["exit_code"] == 3
    assert result["timed_out"] is False


def test_timeout_is_reported_as_fail_not_as_success(runnable_repo):
    result = run_tests(
        str(runnable_repo),
        ["python3", "-c", "__import__('time').sleep(5)"],
        timeout_seconds=1,
    )
    assert result["timed_out"] is True
    assert result["status"] == "FAIL"
    assert result["exit_code"] is None


def test_output_is_bounded(runnable_repo):
    result = run_tests(
        str(runnable_repo),
        ["python3", "-c", "print('x' * 5000)"],
        max_output_chars=200,
    )
    assert len(result["stdout"]) < 400
    assert "truncated" in result["stdout"]


def test_environment_is_sanitized(runnable_repo, monkeypatch):
    monkeypatch.setenv("OSA_SECRET_TOKEN", "super-secret-value")
    result = run_tests(
        str(runnable_repo),
        ["python3", "-c", "print(__import__('os').environ.get('OSA_SECRET_TOKEN', 'ABSENT'))"],
    )
    assert "ABSENT" in result["stdout"]
    assert "super-secret-value" not in result["stdout"]


def test_cwd_is_the_repository_top_level_not_the_caller(runnable_repo):
    nested = runnable_repo / "deep" / "nested"
    nested.mkdir(parents=True)
    result = run_tests(str(nested), ["python3", "-c", "print(__import__('os').getcwd())"])
    assert result["stdout"].strip() == str(runnable_repo.resolve())


def test_unreadable_repository_fails_closed(tmp_path):
    """No repository means no confinable cwd, so nothing may be spawned."""
    from app.runtime_v2.engine import RuntimeV2Error

    with pytest.raises((TestsRunError, RuntimeV2Error, OSError)):
        run_tests(str(tmp_path / "not-a-repo"), ["python3", "-c", "print(1)"])


# --- bounded output helper -----------------------------------------------------


def test_bounded_output_passes_short_text_through():
    assert _bounded_output("short", 100) == "short"


def test_bounded_output_truncates_and_says_how_much():
    out = _bounded_output("y" * 500, 100)
    assert out.startswith("y" * 100)
    assert "truncated 400 chars" in out


# --- independent git diff verification -----------------------------------------
#
# The other half of "OSA does not trust the host": changed_files is re-derived
# from Git, never read from the claim.


def _commit_all(root: Path, message: str) -> str:
    subprocess.run(["git", "add", "-A"], cwd=root, check=True)
    subprocess.run(
        [
            "git",
            "-c",
            "user.name=OSA Tests",
            "-c",
            "user.email=osa-tests@example.invalid",
            "commit",
            "-m",
            message,
        ],
        cwd=root,
        check=True,
        capture_output=True,
        text=True,
    )
    return subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=root, text=True).strip()


def test_uncommitted_edits_are_seen_by_the_verifier(runnable_repo):
    from app.runtime_v2.engine import verify_host_action_git_diff

    (runnable_repo / "app.py").write_text("print(1)\n", encoding="utf-8")
    result = verify_host_action_git_diff(str(runnable_repo), None, ["app.py"], ["app.py"])
    assert result["actual_changed_files"] == ["app.py"]
    assert result["claim_matches_reality"] is True
    assert result["scope_confined"] is True
    assert result["passed"] is True


def test_committed_changes_since_base_are_seen(runnable_repo):
    from app.runtime_v2.engine import verify_host_action_git_diff

    base = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=runnable_repo, text=True).strip()
    (runnable_repo / "feature.py").write_text("x = 1\n", encoding="utf-8")
    _commit_all(runnable_repo, "host work")
    result = verify_host_action_git_diff(str(runnable_repo), base, ["feature.py"], ["feature.py"])
    assert "feature.py" in result["actual_changed_files"]
    assert result["passed"] is True


def test_understated_claim_is_caught(runnable_repo):
    """The host says it touched one file; Git shows two."""
    from app.runtime_v2.engine import verify_host_action_git_diff

    (runnable_repo / "declared.py").write_text("a = 1\n", encoding="utf-8")
    (runnable_repo / "undeclared.py").write_text("b = 2\n", encoding="utf-8")
    result = verify_host_action_git_diff(
        str(runnable_repo), None, ["declared.py", "undeclared.py"], ["declared.py"]
    )
    assert result["claim_matches_reality"] is False
    assert result["passed"] is False
    assert "undeclared.py" in result["actual_changed_files"]
    assert "undeclared.py" not in result["claimed_changed_files"]


def test_out_of_scope_change_is_caught(runnable_repo):
    from app.runtime_v2.engine import verify_host_action_git_diff

    (runnable_repo / "allowed.py").write_text("a = 1\n", encoding="utf-8")
    (runnable_repo / "secret.py").write_text("b = 2\n", encoding="utf-8")
    result = verify_host_action_git_diff(
        str(runnable_repo), None, ["allowed.py"], ["allowed.py", "secret.py"]
    )
    assert result["scope_confined"] is False
    assert result["passed"] is False
    assert "secret.py" in result["out_of_scope_files"]


def test_renamed_file_is_attributed_to_its_new_path(runnable_repo):
    """Porcelain renders renames as `orig -> path`; the new path is what changed."""
    from app.runtime_v2.engine import verify_host_action_git_diff

    (runnable_repo / "before.py").write_text("a = 1\n", encoding="utf-8")
    _commit_all(runnable_repo, "add before")
    subprocess.run(["git", "mv", "before.py", "after.py"], cwd=runnable_repo, check=True)
    result = verify_host_action_git_diff(str(runnable_repo), None, [], ["after.py"])
    assert "after.py" in result["actual_changed_files"]


def test_empty_scope_allows_anything_but_still_checks_the_claim(runnable_repo):
    from app.runtime_v2.engine import verify_host_action_git_diff

    (runnable_repo / "anywhere.py").write_text("a = 1\n", encoding="utf-8")
    result = verify_host_action_git_diff(str(runnable_repo), None, [], ["anywhere.py"])
    assert result["scope_confined"] is True
    assert result["claim_matches_reality"] is True


def test_scope_matching_is_prefix_bounded_not_substring():
    """`app` must not authorise `application_secrets.py`.

    Substring matching here would silently widen every host action's scope to
    any path that merely starts with the same characters.
    """
    from app.runtime_v2.engine import _path_within_scope

    assert _path_within_scope("anything.py", []) is True
    assert _path_within_scope("app/main.py", ["app"]) is True
    assert _path_within_scope("app/main.py", ["app/"]) is True
    assert _path_within_scope("app", ["app"]) is True
    assert _path_within_scope("application_secrets.py", ["app"]) is False
    assert _path_within_scope("other/main.py", ["app"]) is False


# --- configurable-but-bounded timeout ---------------------------------------


def test_default_timeout_is_used_when_nothing_is_declared():
    assert resolve_tests_run_timeout(None) == TESTS_RUN_DEFAULT_TIMEOUT_SECONDS


def test_valid_declared_timeout_is_accepted_verbatim():
    assert resolve_tests_run_timeout(900) == 900
    assert resolve_tests_run_timeout(TESTS_RUN_MAX_TIMEOUT_SECONDS) == TESTS_RUN_MAX_TIMEOUT_SECONDS


@pytest.mark.parametrize("value", ["600", 600.0, True, False, [600], {"seconds": 600}])
def test_non_integer_timeout_is_rejected(value):
    with pytest.raises(TestsRunError):
        resolve_tests_run_timeout(value)


@pytest.mark.parametrize("value", [0, -1, -3600])
def test_zero_or_negative_timeout_is_rejected(value):
    with pytest.raises(TestsRunError):
        resolve_tests_run_timeout(value)


def test_timeout_above_the_hard_cap_is_rejected():
    with pytest.raises(TestsRunError):
        resolve_tests_run_timeout(TESTS_RUN_MAX_TIMEOUT_SECONDS + 1)


def test_tests_run_rejects_an_invalid_timeout_before_spawning(runnable_repo):
    with pytest.raises(TestsRunError):
        run_tests(str(runnable_repo), ["python3", "-c", "print('never')"], timeout_seconds=0)
    with pytest.raises(TestsRunError):
        run_tests(
            str(runnable_repo),
            ["python3", "-c", "print('never')"],
            timeout_seconds=TESTS_RUN_MAX_TIMEOUT_SECONDS + 1,
        )


def test_a_long_running_suite_survives_a_declared_timeout_that_covers_it(runnable_repo):
    """The defect this guards: a suite slower than the 120s default used to be
    unverifiable. A declared timeout must actually be honoured by the spawn."""
    (runnable_repo / "slow_suite.py").write_text(
        "import time\ntime.sleep(2)\nprint('slow-suite-ok')\n", encoding="utf-8"
    )
    result = run_tests(
        str(runnable_repo),
        ["python3", "slow_suite.py"],
        timeout_seconds=60,
    )
    assert result["timed_out"] is False
    assert result["status"] == "PASS"
    assert "slow-suite-ok" in result["stdout"]
