from __future__ import annotations

from app.runtime_v2.contracts import MissionContext, Permission
from app.runtime_v2.self_healing import (
    RepairDisposition,
    RuntimeFailureOrigin,
    RuntimeIncident,
    build_repair_host_action,
    classify_failure_origin,
    plan_self_repair,
)


def context(**changes) -> MissionContext:
    base = MissionContext(
        goal="Wykonaj misję i zachowaj evidence-first RuntimeV2.",
        original_intent="Dokończ zadanie bez DRIFTU.",
        repository="HazEOskA/osa-execution-force-skills",
        branch="feat/example",
        commit_sha="abcdef1234567890",
    )
    return base.model_copy(update=changes)


def incident(**changes) -> RuntimeIncident:
    values = {
        "incident_id": "incident-1234567890",
        "event_type": "EXECUTOR_EXCEPTION",
        "error_type": "TimeoutError",
        "message": "Executor timed out while calling the bounded tool.",
        "source_skill": "testing.strategy",
    }
    values.update(changes)
    return RuntimeIncident(**values)


def test_runtime_error_ma_pierwszenstwo_nad_ogolnym_executor_exception():
    value = incident(error_type="StateTransitionError", message="RuntimeV2 state transition failed")
    assert classify_failure_origin(value) == RuntimeFailureOrigin.RUNTIME


def test_trivy_cve_jest_klasyfikowane_jako_infra():
    value = incident(
        event_type="IMAGE_SCAN_FAILED",
        error_type=None,
        blocker_code="TRIVY_HIGH_CVE",
        message="Trivy found CVE-2026-53612 in the Debian base image.",
    )
    assert classify_failure_origin(value) == RuntimeFailureOrigin.INFRA


def test_security_gate_nigdy_nie_jest_self_repair_ready():
    value = incident(
        event_type="PERMISSION_GATE",
        error_type=None,
        blocker_code="APPROVAL_REQUIRED",
        message="Permission YELLOW requires approval before mutation.",
    )
    plan = plan_self_repair(value, context(), allowed_paths=["app/runtime_v2/engine.py"])
    assert plan.origin == RuntimeFailureOrigin.SECURITY_GATE
    assert plan.disposition == RepairDisposition.BLOCKED
    assert plan.repair_eligible is False
    assert plan.execution_ready is False
    assert plan.permission == Permission.YELLOW


def test_unknown_incident_abstains_instead_of_inventing_repair():
    value = incident(
        event_type="MYSTERY_FAILURE",
        error_type=None,
        blocker_code=None,
        message="Nie ma wystarczającego evidence do klasyfikacji.",
    )
    plan = plan_self_repair(value, context(), allowed_paths=["app/runtime_v2/engine.py"])
    assert plan.origin == RuntimeFailureOrigin.UNKNOWN
    assert plan.disposition == RepairDisposition.ABSTAIN
    assert plan.execution_ready is False


def test_eligible_incident_bez_allowlist_scope_jest_blocked():
    plan = plan_self_repair(incident(), context(), allowed_paths=[])
    assert plan.origin == RuntimeFailureOrigin.TOOL
    assert plan.repair_eligible is True
    assert plan.execution_ready is False
    assert plan.disposition == RepairDisposition.BLOCKED
    assert "allowlist" in plan.reason


def test_ready_repair_buduje_bounded_host_action_i_resume_contract():
    value = incident(
        event_type="EXECUTOR_EXCEPTION",
        error_type="TimeoutError",
        message="Bounded executor timed out.",
    )
    plan, request = build_repair_host_action(
        value,
        context(),
        skill_id="testing.strategy",
        allowed_paths=["app/runtime_v2/engine.py", "tests/test_runtime_v2.py"],
    )

    assert plan.origin == RuntimeFailureOrigin.TOOL
    assert plan.disposition == RepairDisposition.READY
    assert plan.repair_eligible is True
    assert plan.execution_ready is True
    assert plan.maximum_attempts == 1
    assert plan.resume_original_mission is True
    assert plan.branch_name == "repair/runtime-incident-123"
    assert plan.allowed_paths == ["app/runtime_v2/engine.py", "tests/test_runtime_v2.py"]
    assert "security-gate-bypass" in plan.forbidden_operations
    assert "second-router-or-registry" in plan.forbidden_operations

    assert request is not None
    assert request.operation == "runtime.self-repair"
    assert request.repository == "HazEOskA/osa-execution-force-skills"
    assert request.expected_source_commit == "abcdef1234567890"
    assert request.allowed_scope == plan.allowed_paths
    assert request.required_evidence == plan.required_evidence
    assert "Nie merge'uj" in request.instructions
    assert "maximum_attempts=1" in request.constraints


def test_repository_problem_nie_przejmuje_self_healing_runtime():
    value = incident(
        event_type="GIT_DIFF_FAILED",
        error_type=None,
        blocker_code="WORKTREE_DIRTY",
        message="Repository worktree differs from expected source snapshot.",
    )
    plan = plan_self_repair(value, context(), allowed_paths=["README.md"])
    assert plan.origin == RuntimeFailureOrigin.REPOSITORY
    assert plan.disposition == RepairDisposition.ABSTAIN
    assert plan.repair_eligible is False
