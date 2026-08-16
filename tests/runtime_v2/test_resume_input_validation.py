"""Resume input validation: what the runtime refuses to accept back.

`prepare_resume` is the boundary where something outside OSA -- a user, an
approver, a host -- hands work back in. Every refusal here is the difference
between resuming a mission and letting an outsider rewrite it: an answer that
is not usable context, a host result for a wait that is not open, an action
that was already resolved, or a persisted evidence row that no longer matches
the command it claims to belong to.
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
    UserResponseInput,
)
from app.runtime_v2.engine import EvidenceError, RuntimeV2, StateTransitionError


def _command(snapshot, answers: dict, key: str = "idem-resume-1") -> MissionResumeCommand:
    return MissionResumeCommand(
        kind=ResumeInputKind.USER_RESPONSE,
        expected_mission_version=snapshot.mission_version,
        expected_execution_id=snapshot.context.execution_id,
        idempotency_key=key,
        user_response=UserResponseInput(actor_id="operator-1", answers=answers),
    )


@pytest.fixture
def waiting_snapshot(runtime_v2: RuntimeV2):
    """A mission parked on a question whose answer lands in `requirements`."""
    context = MissionContext(
        goal="Zweryfikuj resume",
        original_intent="Create a test strategy for this runtime",
        requirements=[],
    )
    snapshot = runtime_v2.run(context)
    assert snapshot.state == MissionState.WAITING_FOR_USER
    assert snapshot.context.open_questions
    return snapshot


def _question_id(snapshot) -> str:
    return snapshot.context.open_questions[0].id


@pytest.mark.parametrize("answer", [[], [""], ["   "], [7], ""])
def test_a_requirements_answer_that_is_not_usable_text_is_refused(runtime_v2, waiting_snapshot, answer):
    command = _command(waiting_snapshot, {_question_id(waiting_snapshot): answer})
    with pytest.raises(StateTransitionError, match="requirements response"):
        runtime_v2.prepare_resume(waiting_snapshot, command)


def test_a_usable_requirements_answer_is_merged_into_the_mission(runtime_v2, waiting_snapshot):
    command = _command(waiting_snapshot, {_question_id(waiting_snapshot): ["resolver abstains"]})
    prepared = runtime_v2.prepare_resume(waiting_snapshot, command)
    assert "resolver abstains" in prepared.context.requirements
    assert not prepared.context.open_questions


def _retarget(snapshot, path: str):
    """Point the open question at a different context path, so one waiting
    mission can exercise every branch of the answer router."""
    updated = snapshot.model_copy(deep=True)
    question = updated.context.open_questions[0]
    updated.context.open_questions[0] = question.model_copy(update={"required_context_path": path})
    return updated


@pytest.mark.parametrize("answer", [[], [""], ["  "], [7]])
def test_a_constraints_answer_that_is_not_usable_text_is_refused(runtime_v2, waiting_snapshot, answer):
    snapshot = _retarget(waiting_snapshot, "constraints")
    command = _command(snapshot, {_question_id(snapshot): answer})
    with pytest.raises(StateTransitionError, match="constraints response"):
        runtime_v2.prepare_resume(snapshot, command)


def test_a_usable_constraints_answer_is_merged(runtime_v2, waiting_snapshot):
    snapshot = _retarget(waiting_snapshot, "constraints")
    command = _command(snapshot, {_question_id(snapshot): ["no destructive operations"]})
    prepared = runtime_v2.prepare_resume(snapshot, command)
    assert "no destructive operations" in prepared.context.constraints


@pytest.mark.parametrize("answer", ["", "   ", 7, ["/tmp"]])
def test_a_repository_answer_that_is_not_a_path_is_refused(runtime_v2, waiting_snapshot, answer):
    snapshot = _retarget(waiting_snapshot, "repository")
    command = _command(snapshot, {_question_id(snapshot): answer})
    with pytest.raises(StateTransitionError, match="repository response"):
        runtime_v2.prepare_resume(snapshot, command)


def test_a_usable_repository_answer_is_recorded(runtime_v2, waiting_snapshot):
    snapshot = _retarget(waiting_snapshot, "repository")
    command = _command(snapshot, {_question_id(snapshot): "."})
    prepared = runtime_v2.prepare_resume(snapshot, command)
    assert prepared.context.repository == "."


def test_a_known_fact_answer_is_recorded_under_its_declared_key(runtime_v2, waiting_snapshot):
    snapshot = _retarget(waiting_snapshot, "known_facts.operator.choice")
    command = _command(snapshot, {_question_id(snapshot): "option-b"})
    prepared = runtime_v2.prepare_resume(snapshot, command)
    assert prepared.context.known_facts["operator.choice"] == "option-b"


def test_a_known_fact_answer_that_contradicts_the_mission_is_refused(runtime_v2, waiting_snapshot):
    snapshot = _retarget(waiting_snapshot, "known_facts.operator.choice")
    snapshot.context.known_facts["operator.choice"] = "option-a"
    command = _command(snapshot, {_question_id(snapshot): "option-b"})
    with pytest.raises(StateTransitionError, match="conflicts with known fact"):
        runtime_v2.prepare_resume(snapshot, command)


def test_an_answer_with_no_declared_path_is_stored_under_the_question_id(runtime_v2, waiting_snapshot):
    snapshot = _retarget(waiting_snapshot, None)
    question_id = _question_id(snapshot)
    command = _command(snapshot, {question_id: {"free": "form"}})
    prepared = runtime_v2.prepare_resume(snapshot, command)
    assert prepared.context.known_facts[f"mission.user-response.{question_id}"] == {"free": "form"}


# --- host action result resume ----------------------------------------------


def _git(repo: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-c", "user.name=OSA", "-c", "user.email=osa@example.invalid", *args],
        cwd=repo,
        check=True,
        capture_output=True,
        text=True,
    )


REQUIREMENT = (
    "Implement the change: add a subtract function to the backend service in server/app.py , "
    "and add a covering check in checks/app_checks.py"
)


@pytest.fixture
def host_snapshot(tmp_path: Path):
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q")
    (repo / "server").mkdir()
    (repo / "checks").mkdir()
    (repo / "server" / "app.py").write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
    (repo / "checks" / "app_checks.py").write_text(
        "from server.app import add\n\ndef test_add():\n    assert add(2, 2) == 4\n", encoding="utf-8"
    )
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "initial")
    runtime = RuntimeV2()
    context = MissionContext(
        goal="Add a subtract function to the backend service",
        original_intent=REQUIREMENT,
        requirements=[REQUIREMENT],
        repository=str(repo),
        known_facts={"backend.platform-engineering.test_command": ["pytest", "checks/app_checks.py", "-q"]},
    )
    snapshot = runtime.run(context, environment="development")
    assert snapshot.state == MissionState.HOST_ACTION_REQUIRED
    return runtime, snapshot


def _host_result(pending, mission_id: str, **overrides) -> HostActionResult:
    payload = {
        "action_id": pending.action_id,
        "mission_id": mission_id,
        "status": HostActionStatus.SUCCEEDED,
        "changed_files": ["server/app.py"],
        "commands_run": ["pytest checks/app_checks.py -q"],
        "source_commit_before": pending.expected_source_commit,
        "source_commit_after": "0" * 40,
        "host_identity": "claude-code:test",
        "attempt": pending.attempt,
    }
    payload.update(overrides)
    return HostActionResult(**payload)


def _host_command(snapshot, result: HostActionResult, key="idem-host-1") -> MissionResumeCommand:
    return MissionResumeCommand(
        kind=ResumeInputKind.HOST_ACTION_RESULT,
        expected_mission_version=snapshot.mission_version,
        expected_execution_id=snapshot.context.execution_id,
        idempotency_key=key,
        host_action_result=result,
    )


def test_a_host_result_cannot_resume_a_wait_that_is_not_a_host_action(runtime_v2, waiting_snapshot):
    result = HostActionResult(
        action_id="action-1",
        mission_id=waiting_snapshot.context.mission_id,
        status=HostActionStatus.SUCCEEDED,
        changed_files=["app/main.py"],
        commands_run=["pytest -q"],
        host_identity="claude-code:test",
        attempt=1,
    )
    with pytest.raises(StateTransitionError, match="HOST_ACTION_RESULT cannot resume this wait"):
        runtime_v2.prepare_resume(waiting_snapshot, _host_command(waiting_snapshot, result))


def test_a_host_result_with_no_pending_action_is_refused(host_snapshot):
    runtime, snapshot = host_snapshot
    pending = snapshot.context.pending_host_action
    result = _host_result(pending, snapshot.context.mission_id)
    stripped = snapshot.model_copy(deep=True)
    stripped.context.pending_host_action = None
    with pytest.raises(StateTransitionError, match="No pending host action to resume"):
        runtime.prepare_resume(stripped, _host_command(stripped, result))


def test_an_action_already_in_the_ledger_cannot_be_resolved_twice(host_snapshot):
    runtime, snapshot = host_snapshot
    pending = snapshot.context.pending_host_action
    result = _host_result(pending, snapshot.context.mission_id)
    replayed = snapshot.model_copy(deep=True)
    replayed.context.host_action_ledger[pending.action_id] = result.model_dump(mode="json")
    with pytest.raises(StateTransitionError, match="already resolved"):
        runtime.prepare_resume(replayed, _host_command(replayed, result))


def test_persisted_input_evidence_that_does_not_match_the_command_is_refused(host_snapshot):
    runtime, snapshot = host_snapshot
    pending = snapshot.context.pending_host_action
    result = _host_result(pending, snapshot.context.mission_id)
    command = _host_command(snapshot, result)
    prepared = runtime.prepare_resume(snapshot, command)
    tampered = prepared.input_evidence.model_copy(update={"exact_assertion": "fabricated assertion"})
    with pytest.raises(EvidenceError, match="does not match the command"):
        runtime.prepare_resume(snapshot, command, input_evidence=tampered)


def test_matching_persisted_input_evidence_is_accepted(host_snapshot):
    runtime, snapshot = host_snapshot
    pending = snapshot.context.pending_host_action
    result = _host_result(pending, snapshot.context.mission_id)
    command = _host_command(snapshot, result)
    prepared = runtime.prepare_resume(snapshot, command)
    again = runtime.prepare_resume(snapshot, command, input_evidence=prepared.input_evidence)
    assert again.input_evidence.evidence_id == prepared.input_evidence.evidence_id


def test_a_prepared_resume_for_another_mission_cannot_drive_this_snapshot(host_snapshot, waiting_snapshot):
    runtime, snapshot = host_snapshot
    pending = snapshot.context.pending_host_action
    result = _host_result(pending, snapshot.context.mission_id)
    prepared = runtime.prepare_resume(snapshot, _host_command(snapshot, result))
    foreign = prepared.__class__(
        context=waiting_snapshot.context.model_copy(deep=True),
        contract=prepared.contract,
        resolution_task=prepared.resolution_task,
        input_evidence=prepared.input_evidence,
    )
    with pytest.raises(StateTransitionError, match="Prepared resume identity does not match"):
        runtime.resume(snapshot, _host_command(snapshot, result), prepared=foreign)
