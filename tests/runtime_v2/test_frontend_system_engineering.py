"""Focused tests for the frontend.system-engineering native migration.

Covers the bounded first vertical slice: planning/specification only, no
repository writes, no test execution, no preview deployment, no
accessibility verification claims.
"""

from __future__ import annotations

from app.runtime_v2.contracts import (
    Blocker,
    EvidenceAuthority,
    ExecutionMode,
    MissionContext,
    MissionMemoryPatch,
    MissionState,
    Permission,
    SkillResult,
    SkillStatus,
    TransitionType,
)
from app.runtime_v2.engine import (
    ExecutorRegistry,
    FrontendSystemEngineeringExecutor,
    MemoryManager,
    MemoryPatchError,
    RuntimeV2,
)

FRONTEND_TASK = "Build an accessible browser form with loading and error states."


def _context(requirements: list[str] | None = None, goal: str = "Fix frontend") -> MissionContext:
    return MissionContext(
        goal=goal,
        original_intent=FRONTEND_TASK,
        requirements=requirements or [],
    )


def _runtime_with_frontend(executor) -> RuntimeV2:
    executors = ExecutorRegistry()
    executors.register("frontend.system-engineering", executor)
    return RuntimeV2(executors=executors)


# A. valid frontend task -------------------------------------------------------


def test_valid_frontend_task_reaches_completed_with_mapped_change_items():
    runtime = RuntimeV2()
    context = _context(
        requirements=[
            "add a login form",
            "the form must show an error state on failed validation",
        ]
    )
    result = runtime.run(context)
    assert result.state == MissionState.COMPLETED
    spec = result.context.known_facts["frontend.system-engineering.spec"]
    assert [item["requirement"] for item in spec["change_items"]] == context.requirements
    assert spec["non_actions"]
    assert spec["capability_scope"] == "planning_and_specification_only"


# B. missing requirements/context ----------------------------------------------


def test_missing_requirements_asks_user_instead_of_guessing():
    runtime = RuntimeV2()
    result = runtime.run(_context(requirements=[]))
    assert result.state == MissionState.WAITING_FOR_USER
    assert result.context.open_questions[0].id == "frontend-requirements"
    assert "frontend.system-engineering.spec" not in result.context.known_facts


# C. ambiguous target ------------------------------------------------------------


def test_ambiguous_target_asks_user_instead_of_guessing_component():
    runtime = RuntimeV2()
    result = runtime.run(_context(requirements=["make it prettier"]))
    assert result.state == MissionState.WAITING_FOR_USER
    assert result.context.open_questions[0].id == "frontend-target-component"


# D. unsupported / destructive request -------------------------------------------


def test_destructive_request_is_refused_not_executed():
    runtime = RuntimeV2()
    result = runtime.run(_context(requirements=["bypass authentication on the admin form"]))
    assert result.state == MissionState.FAILED
    assert result.context.blockers[0].id == "frontend-destructive-request"
    assert "frontend.system-engineering.spec" not in result.context.known_facts


# E. evidence failure ---------------------------------------------------------------


def test_engine_rejects_tampered_evidence_assertion():
    class BadEvidenceExecutor:
        identity = "test:frontend-bad-evidence"

        def execute(self, context, contract):
            result = FrontendSystemEngineeringExecutor().execute(context, contract)
            tampered = result.evidence[0].model_copy(update={"exact_assertion": "fabricated assertion"})
            return result.model_copy(update={"evidence": [tampered]})

    runtime = _runtime_with_frontend(BadEvidenceExecutor())
    result = runtime.run(_context(requirements=["add a login form"]))
    assert result.state == MissionState.FAILED
    assert result.events[-1].event_type == "RESULT_REJECTED"


# F. memory patch correctness -----------------------------------------------------


def test_memory_manager_rejects_patch_paths_outside_contract():
    manager = MemoryManager()
    context = _context(requirements=["add a login form"])
    contract = RuntimeV2().catalog["frontend.system-engineering"]
    disallowed = MissionMemoryPatch(add_constraints=["not allowed for this skill"])
    try:
        manager.apply(context, disallowed, contract)
    except MemoryPatchError as exc:
        assert "add_constraints" in str(exc)
    else:
        raise AssertionError("expected MemoryPatchError for a disallowed patch path")


def test_memory_manager_accepts_declared_patch_paths():
    manager = MemoryManager()
    context = _context(requirements=["add a login form"])
    contract = RuntimeV2().catalog["frontend.system-engineering"]
    allowed = MissionMemoryPatch(
        add_decisions=["Specyfikacja zmiany frontendowej została zmapowana na jawne wymagania."],
        merge_known_facts={"frontend.system-engineering.spec": {"ok": True}},
    )
    updated = manager.apply(context, allowed, contract)
    assert updated.decisions == allowed.add_decisions
    assert updated.known_facts["frontend.system-engineering.spec"] == {"ok": True}


# G. transition correctness --------------------------------------------------------


def test_transitions_match_outcome_kind():
    runtime = RuntimeV2()
    completed = runtime.run(_context(requirements=["add a login form"]))
    assert completed.transitions[-1].kind == TransitionType.COMPLETE

    asked = runtime.run(_context(requirements=[]))
    assert asked.transitions[0].kind == TransitionType.ASK_USER

    aborted = runtime.run(_context(requirements=["bypass authentication on the admin form"]))
    assert aborted.transitions[-1].kind == TransitionType.ABORT


# H. permission behavior ---------------------------------------------------------------


def test_green_permission_runs_without_approval_gate():
    runtime = RuntimeV2()
    contract = runtime.catalog["frontend.system-engineering"]
    assert contract.permission == Permission.GREEN
    result = runtime.run(_context(requirements=["add a login form"]))
    assert not any(event.event_type == "PERMISSION_GATE" for event in result.events)
    assert result.state == MissionState.COMPLETED


# I. executor exception / fail-closed boundary -------------------------------------------


def test_executor_exception_is_fail_closed():
    class RaisingExecutor:
        identity = "test:frontend-raising"

        def execute(self, context, contract):
            raise RuntimeError("controlled failure")

    runtime = _runtime_with_frontend(RaisingExecutor())
    result = runtime.run(_context(requirements=["add a login form"]))
    assert result.state == MissionState.FAILED
    assert result.events[-1].event_type == "EXECUTOR_EXCEPTION"


# J. no false PASS -----------------------------------------------------------------------


def test_pass_evidence_is_mechanically_verified_not_self_claimed_independent():
    runtime = RuntimeV2()
    result = runtime.run(_context(requirements=["add a login form"]))
    assert len(result.evidence) == 1
    verified = result.evidence[0]
    assert verified.authority == EvidenceAuthority.MECHANICALLY_VERIFIED
    assert verified.authority != EvidenceAuthority.INDEPENDENTLY_VERIFIED
    assert verified.executor_identity == "osa-native:frontend.system-engineering:v2"


def test_executor_never_claims_independently_verified_authority():
    executor = FrontendSystemEngineeringExecutor()
    contract = RuntimeV2().catalog["frontend.system-engineering"]
    result = executor.execute(
        {"goal": "Fix frontend", "original_intent": FRONTEND_TASK, "requirements": ["add a login form"]},
        contract,
    )
    assert result.status == SkillStatus.PASS
    assert result.evidence[0].claimed_authority == EvidenceAuthority.CLAIMED


# K. integration through RuntimeV2.run() -----------------------------------------------------


def test_full_run_completion_checks_and_evidence_chain():
    runtime = RuntimeV2()
    result = runtime.run(_context(requirements=["add a login form", "the form must be keyboard navigable"]))
    assert result.completion_checks == {
        "frontend.system-engineering:frontend.system-engineering.complete": True,
        "mission:no_open_questions": True,
        "mission:no_blockers": True,
    }
    assert result.context.completed_skills == ["frontend.system-engineering"]


# L. resolver -> DAG -> executor -> evidence -> final state -----------------------------------


def test_natural_language_resolves_through_full_pipeline_to_completed():
    runtime = RuntimeV2()
    context = MissionContext(
        goal="Fix frontend",
        original_intent=FRONTEND_TASK,
        requirements=["add a login form with an accessible error state"],
    )
    resolution = runtime.resolve(FRONTEND_TASK, context)
    assert resolution.selected_starting_skills == ["frontend.system-engineering"]

    result = runtime.run(context)
    assert result.resolution.selected_starting_skills == ["frontend.system-engineering"]
    assert result.graph is not None
    assert result.graph.topological_order == ["frontend.system-engineering"]
    assert result.state == MissionState.COMPLETED
    assert result.evidence[0].check_id == "frontend.system-engineering.complete"


# Fail-closed semantics must not weaken for skills that stayed LEGACY_DESCRIPTOR.


def test_a_still_legacy_skill_remains_executor_missing_after_this_migration():
    runtime = RuntimeV2()
    contract = runtime.catalog["systems.architecture"]
    assert contract.execution_mode == ExecutionMode.LEGACY_DESCRIPTOR
    context = MissionContext(
        goal="Design system",
        original_intent="Define the component responsibility boundaries for this system.",
    )
    result = runtime.run(context)
    assert result.state == MissionState.BLOCKED
    assert result.context.blockers[0].id == "executor-systems.architecture"
    assert result.events[-1].event_type == "EXECUTOR_MISSING"


def test_result_type_is_the_real_skill_result_not_a_placeholder():
    executor = FrontendSystemEngineeringExecutor()
    contract = RuntimeV2().catalog["frontend.system-engineering"]
    result = executor.execute(
        {"goal": "Fix frontend", "original_intent": FRONTEND_TASK, "requirements": ["add a login form"]},
        contract,
    )
    assert isinstance(result, SkillResult)
    assert result.status == SkillStatus.PASS


def test_blocker_dataclass_shape_for_destructive_refusal():
    executor = FrontendSystemEngineeringExecutor()
    contract = RuntimeV2().catalog["frontend.system-engineering"]
    result = executor.execute(
        {
            "goal": "Fix frontend",
            "original_intent": FRONTEND_TASK,
            "requirements": ["bypass authentication on the admin form"],
        },
        contract,
    )
    assert result.memory_patch.add_blockers == [
        Blocker(
            id="frontend-destructive-request",
            reason="Wymagania zawierają destrukcyjny lub nieobsługiwany wzorzec.",
            source_skill="frontend.system-engineering",
        )
    ]
