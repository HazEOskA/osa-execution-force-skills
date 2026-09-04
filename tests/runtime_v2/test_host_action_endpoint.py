from __future__ import annotations

from typing import Any

import pytest
from fastapi import HTTPException

import app.main as main
from app.runtime_v2.contracts import SkillStatus, TransitionType
from app.runtime_v2.engine import BackendPlatformEngineeringExecutor


MISSION_ID = "mission-host-boundary"
EXECUTION_ID = "execution-host-boundary"
ACTION_ID = "action-host-boundary"
BASE_SHA = "a" * 40
RESULT_SHA = "b" * 40


def _snapshot() -> dict[str, Any]:
    return {
        "mission_id": MISSION_ID,
        "execution_id": EXECUTION_ID,
        "mission_version": 2,
        "state": "HOST_ACTION_REQUIRED",
        "context": {
            "mission_id": MISSION_ID,
            "execution_id": EXECUTION_ID,
            "pending_host_action": {
                "action_id": ACTION_ID,
                "mission_id": MISSION_ID,
                "skill_id": "backend.platform-engineering",
                "operation": "implement_backend_change",
                "repository": "HazEOskA/osa-agent-e2e-fixture",
                "expected_source_commit": BASE_SHA,
                "allowed_scope": ["src/api/app.py"],
                "instructions": "Change src/api/app.py and run tests.",
                "required_evidence": ["tests"],
                "attempt": 1,
            },
        },
    }


def _worker_result() -> dict[str, Any]:
    return {
        "action_id": ACTION_ID,
        "mission_id": MISSION_ID,
        "status": "SUCCEEDED",
        "changed_files": ["src/api/app.py"],
        "commands_run": ["pytest -q"],
        "test_results": [{"status": "PASS", "exit_code": 0}],
        "source_commit_before": BASE_SHA,
        "source_commit_after": RESULT_SHA,
        "host_identity": "osa-host:code-author-v0.1",
        "host_metadata": {"runtime_verification_required": True},
        "attempt": 1,
    }


def _input(**changes: Any) -> main.ExecuteHostActionV2In:
    values: dict[str, Any] = {
        "expected_action_id": ACTION_ID,
        "expected_mission_version": 2,
        "expected_execution_id": EXECUTION_ID,
    }
    values.update(changes)
    return main.ExecuteHostActionV2In(**values)


def test_execute_host_action_runs_worker_then_uses_canonical_resume(monkeypatch):
    snapshot = _snapshot()
    result = _worker_result()
    captured: dict[str, Any] = {}

    monkeypatch.setattr(main, "get_mission_v2", lambda mission_id, db: snapshot)
    monkeypatch.setattr(main, "run_code_author", lambda value: result)

    def fake_resume(mission_id, value, *, principal, worker_id, db):
        captured.update(
            mission_id=mission_id,
            value=value,
            principal=principal,
            worker_id=worker_id,
            db=db,
        )
        return {"mission_id": mission_id, "state": "COMPLETED"}

    monkeypatch.setattr(main, "resume_mission_v2", fake_resume)
    database = object()
    response = main.execute_host_action_v2(
        MISSION_ID,
        _input(),
        principal="osa",
        worker_id=None,
        db=database,
    )

    assert response["state"] == "COMPLETED"
    assert captured["mission_id"] == MISSION_ID
    assert captured["principal"] == "osa"
    assert captured["worker_id"] == "osa-code-author-v0.1"
    assert captured["db"] is database
    resume = captured["value"]
    assert resume.expected_mission_version == 2
    assert resume.expected_execution_id == EXECUTION_ID
    assert resume.host_action_result.action_id == ACTION_ID
    assert resume.host_action_result.source_commit_after == RESULT_SHA


def test_execute_host_action_refuses_non_pending_state(monkeypatch):
    snapshot = _snapshot() | {"state": "COMPLETED"}
    monkeypatch.setattr(main, "get_mission_v2", lambda mission_id, db: snapshot)
    with pytest.raises(HTTPException) as caught:
        main.execute_host_action_v2(MISSION_ID, _input(), principal="osa", db=object())
    assert caught.value.status_code == 409
    assert caught.value.detail["code"] == "HOST_ACTION_NOT_PENDING"


def test_execute_host_action_refuses_missing_or_different_action(monkeypatch):
    snapshot = _snapshot()
    snapshot["context"] = {}
    monkeypatch.setattr(main, "get_mission_v2", lambda mission_id, db: snapshot)
    with pytest.raises(HTTPException) as caught:
        main.execute_host_action_v2(MISSION_ID, _input(), principal="osa", db=object())
    assert caught.value.detail["code"] == "HOST_ACTION_BINDING_MISMATCH"

    snapshot["context"] = {"pending_host_action": {"action_id": "different"}}
    with pytest.raises(HTTPException) as caught:
        main.execute_host_action_v2(MISSION_ID, _input(), principal="osa", db=object())
    assert caught.value.detail["code"] == "HOST_ACTION_BINDING_MISMATCH"


@pytest.mark.parametrize(
    "changes",
    [
        {"expected_mission_version": 1},
        {"expected_execution_id": "different-execution"},
    ],
)
def test_execute_host_action_refuses_stale_snapshot(monkeypatch, changes):
    monkeypatch.setattr(main, "get_mission_v2", lambda mission_id, db: _snapshot())
    with pytest.raises(HTTPException) as caught:
        main.execute_host_action_v2(
            MISSION_ID,
            _input(**changes),
            principal="osa",
            db=object(),
        )
    assert caught.value.detail["code"] == "HOST_ACTION_SNAPSHOT_STALE"


def test_execute_host_action_reports_worker_blocker(monkeypatch):
    monkeypatch.setattr(main, "get_mission_v2", lambda mission_id, db: _snapshot())

    def blocked(snapshot):
        raise main.CodeAuthorError("Vertex unavailable")

    monkeypatch.setattr(main, "run_code_author", blocked)
    with pytest.raises(HTTPException) as caught:
        main.execute_host_action_v2(MISSION_ID, _input(), principal="osa", db=object())
    assert caught.value.status_code == 503
    assert caught.value.detail == {
        "code": "HOST_WORKER_BLOCKED",
        "reason": "Vertex unavailable",
    }


def test_execute_host_action_refuses_worker_identity_drift(monkeypatch):
    monkeypatch.setattr(main, "get_mission_v2", lambda mission_id, db: _snapshot())
    result = _worker_result() | {"action_id": "different"}
    monkeypatch.setattr(main, "run_code_author", lambda snapshot: result)
    with pytest.raises(HTTPException) as caught:
        main.execute_host_action_v2(MISSION_ID, _input(), principal="osa", db=object())
    assert caught.value.status_code == 500
    assert caught.value.detail["code"] == "HOST_WORKER_IDENTITY_DRIFT"


def test_host_action_request_uses_hydra_scope_and_exact_remote_commit():
    result = BackendPlatformEngineeringExecutor._request_host_action(
        {
            "mission_id": MISSION_ID,
            "commit_sha": BASE_SHA,
        },
        {"change_items": [{"requirement": "change src/api/app.py"}]},
        "HazEOskA/osa-agent-e2e-fixture",
        {
            "backend.platform-engineering.allowed_scope": ["src/api/app.py"],
            "backend.platform-engineering.test_command": ["pytest", "-q"],
        },
        [{"requirement": "change src/api/app.py"}],
    )

    assert result.status is SkillStatus.BLOCKED
    assert result.transition_intent.kind is TransitionType.HOST_ACTION_REQUIRED
    request = result.memory_patch.set_pending_host_action
    assert request is not None
    assert request.allowed_scope == ["src/api/app.py"]
    assert request.expected_source_commit == BASE_SHA
