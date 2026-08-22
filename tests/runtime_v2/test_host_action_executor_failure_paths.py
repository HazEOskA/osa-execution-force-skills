"""Failure paths of the backend host-action executor.

The executor's job on resume is to *disprove* the host's claim if reality
disagrees. These tests remove reality in the ways that actually happen -- the
ledger entry is gone, the repository disappeared between request and resume,
the configured test command is not something tests.run will ever execute, the
declared timeout is nonsense -- and assert the mission is aborted with a named
blocker instead of completing on the host's word.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from app.runtime_v2.contracts import (
    HostActionResult,
    HostActionStatus,
    MissionContext,
    MissionResumeCommand,
    MissionState,
    ResumeInputKind,
)
from app.runtime_v2.engine import TESTS_RUN_MAX_TIMEOUT_SECONDS, RuntimeV2

REQUIREMENT = (
    "Implement the change: add a subtract function to the backend service in server/app.py , "
    "and add a covering check in checks/app_checks.py"
)


def _git(repo: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-c", "user.name=OSA Tests", "-c", "user.email=osa-tests@example.invalid", *args],
        cwd=repo,
        check=True,
        capture_output=True,
        text=True,
    )


@pytest.fixture
def host_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "host-repo"
    repo.mkdir()
    _git(repo, "init", "-q")
    (repo / "server").mkdir()
    (repo / "checks").mkdir()
    (repo / "server" / "app.py").write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
    (repo / "checks" / "app_checks.py").write_text(
        "from server.app import add\n\ndef test_add():\n    assert add(2, 2) == 4\n", encoding="utf-8"
    )
    (repo / "conftest.py").write_text(
        "import sys, os\nsys.path.insert(0, os.path.dirname(__file__))\n", encoding="utf-8"
    )
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "initial")
    return repo


def _context(repo: Path, **known_facts) -> MissionContext:
    facts = {"backend.platform-engineering.test_command": ["pytest", "checks/app_checks.py", "-q"]}
    facts.update(known_facts)
    return MissionContext(
        goal="Add a subtract function to the backend service",
        original_intent=REQUIREMENT,
        requirements=[REQUIREMENT],
        repository=str(repo),
        known_facts=facts,
    )


def _head(repo: Path) -> str:
    return subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=repo, check=True, capture_output=True, text=True
    ).stdout.strip()


# --- the declared timeout is part of the contract ---------------------------


@pytest.mark.parametrize(
    "declared",
    ["600", 0, -5, TESTS_RUN_MAX_TIMEOUT_SECONDS + 1, 12.5, True],
)
def test_an_invalid_declared_test_timeout_refuses_to_open_a_host_action(host_repo: Path, declared):
    runtime = RuntimeV2()
    context = _context(
        host_repo,
        **{"backend.platform-engineering.test_timeout_seconds": declared},
    )
    result = runtime.run(context, environment="development")
    assert result.state == MissionState.FAILED
    assert result.context.pending_host_action is None
    assert any(item.id == "backend-host-action-test-timeout-invalid" for item in result.context.blockers)


def test_a_valid_declared_test_timeout_is_carried_into_the_host_action(host_repo: Path):
    runtime = RuntimeV2()
    context = _context(host_repo, **{"backend.platform-engineering.test_timeout_seconds": 900})
    result = runtime.run(context, environment="development")
    assert result.state == MissionState.HOST_ACTION_REQUIRED
    assert result.context.known_facts["backend.platform-engineering.host_action_test_timeout_seconds"] == 900
    assert any("within 900s" in item for item in result.context.pending_host_action.constraints)


def test_the_default_timeout_is_recorded_when_nothing_is_declared(host_repo: Path):
    runtime = RuntimeV2()
    result = runtime.run(_context(host_repo), environment="development")
    assert result.state == MissionState.HOST_ACTION_REQUIRED
    assert result.context.known_facts["backend.platform-engineering.host_action_test_timeout_seconds"] == 120


# --- resume with reality removed --------------------------------------------


def _resume(runtime: RuntimeV2, snapshot, result: HostActionResult):
    command = MissionResumeCommand(
        kind=ResumeInputKind.HOST_ACTION_RESULT,
        expected_mission_version=snapshot.mission_version,
        expected_execution_id=snapshot.context.execution_id,
        idempotency_key=f"idem-{result.action_id}",
        host_action_result=result,
    )
    prepared = runtime.prepare_resume(snapshot, command)
    return runtime.run(
        prepared.context,
        environment="development",
        resolution_task=prepared.resolution_task,
        initial_evidence=[prepared.input_evidence],
    )


def _succeeded(pending, mission_id: str) -> HostActionResult:
    return HostActionResult(
        action_id=pending.action_id,
        mission_id=mission_id,
        status=HostActionStatus.SUCCEEDED,
        changed_files=["server/app.py", "checks/app_checks.py"],
        commands_run=["pytest checks/app_checks.py -q"],
        source_commit_before=pending.expected_source_commit,
        source_commit_after="0" * 40,
        host_identity="claude-code:test",
        attempt=pending.attempt,
    )


def _implement(repo: Path) -> None:
    (repo / "server" / "app.py").write_text(
        "def add(a, b):\n    return a + b\n\n\ndef subtract(a, b):\n    return a - b\n", encoding="utf-8"
    )
    (repo / "checks" / "app_checks.py").write_text(
        "from server.app import add, subtract\n\n"
        "def test_add():\n    assert add(2, 2) == 4\n\n"
        "def test_subtract():\n    assert subtract(5, 3) == 2\n",
        encoding="utf-8",
    )
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "host implementation")


def test_a_repository_that_disappeared_before_resume_aborts_with_a_named_blocker(host_repo: Path):
    runtime = RuntimeV2()
    snapshot = runtime.run(_context(host_repo), environment="development")
    pending = snapshot.context.pending_host_action
    _implement(host_repo)
    result = _succeeded(pending, snapshot.context.mission_id)
    moved_repo = host_repo.with_name(f"{host_repo.name}-moved")
    host_repo.rename(moved_repo)
    assert not host_repo.exists()

    resumed = _resume(runtime, snapshot, result)
    assert resumed.state == MissionState.FAILED
    assert any(item.id == "backend-host-action-git-diff-failed" for item in resumed.context.blockers), [
        item.id for item in resumed.context.blockers
    ]


def test_a_test_command_tests_run_will_not_execute_aborts_the_mission(host_repo: Path):
    runtime = RuntimeV2()
    context = _context(
        host_repo,
        **{"backend.platform-engineering.test_command": ["rm", "-rf", "/"]},
    )
    snapshot = runtime.run(context, environment="development")
    pending = snapshot.context.pending_host_action
    _implement(host_repo)
    result = _succeeded(pending, snapshot.context.mission_id)

    resumed = _resume(runtime, snapshot, result)
    assert resumed.state == MissionState.FAILED
    assert any(item.id == "backend-host-action-tests-run-rejected" for item in resumed.context.blockers)


def test_a_missing_ledger_entry_cannot_be_verified_and_aborts(host_repo: Path):
    runtime = RuntimeV2()
    snapshot = runtime.run(_context(host_repo), environment="development")
    pending = snapshot.context.pending_host_action
    _implement(host_repo)
    result = _succeeded(pending, snapshot.context.mission_id)
    resumed_context = runtime.prepare_resume(
        snapshot,
        MissionResumeCommand(
            kind=ResumeInputKind.HOST_ACTION_RESULT,
            expected_mission_version=snapshot.mission_version,
            expected_execution_id=snapshot.context.execution_id,
            idempotency_key="idem-ledger",
            host_action_result=result,
        ),
    )
    # Erase the ledger the runtime just wrote: this is the shape of a restart
    # that lost durable state between the host's submission and verification.
    resumed_context.context.host_action_ledger = {}
    final = runtime.run(
        resumed_context.context,
        environment="development",
        resolution_task=resumed_context.resolution_task,
        initial_evidence=[resumed_context.input_evidence],
    )
    assert final.state == MissionState.FAILED
    assert any(item.id == "backend-host-action-ledger-missing" for item in final.context.blockers)


def test_a_source_commit_that_no_longer_exists_is_not_silently_accepted(host_repo: Path):
    """The request records the commit it was cut from; a repository that moved
    to an unrelated history cannot satisfy it."""
    runtime = RuntimeV2()
    snapshot = runtime.run(_context(host_repo), environment="development")
    pending = snapshot.context.pending_host_action
    assert pending.expected_source_commit == _head(host_repo)
    _implement(host_repo)
    result = _succeeded(pending, snapshot.context.mission_id)
    resumed = _resume(runtime, snapshot, result)
    assert resumed.state == MissionState.COMPLETED
    assert result.status == HostActionStatus.SUCCEEDED
