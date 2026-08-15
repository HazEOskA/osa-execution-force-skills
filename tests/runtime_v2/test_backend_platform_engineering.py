"""Focused tests for the backend.platform-engineering native migration.

Covers the bounded first vertical slice: planning/specification only, no
repository writes, no test execution, no database migration. Every PASS
must be backed by a mechanical postcondition, never a claim.
"""

from __future__ import annotations

from app.runtime_v2.contracts import (
    Blocker,
    EvidenceAuthority,
    MissionContext,
    MissionMemoryPatch,
    MissionState,
    Permission,
    SkillResult,
    SkillStatus,
    TransitionType,
)
from app.runtime_v2.engine import (
    BackendPlatformEngineeringExecutor,
    ExecutorRegistry,
    MemoryManager,
    MemoryPatchError,
    RuntimeV2,
)

BACKEND_TASK = "Fix the fastapi service"


def _context(requirements: list[str] | None = None, goal: str = "Fix backend") -> MissionContext:
    return MissionContext(
        goal=goal,
        original_intent=BACKEND_TASK,
        requirements=requirements or [],
    )


def _runtime_with_backend(executor) -> RuntimeV2:
    executors = ExecutorRegistry()
    executors.register("backend.platform-engineering", executor)
    return RuntimeV2(executors=executors)


# A. valid backend task -----------------------------------------------------


def test_valid_backend_task_reaches_completed_with_mapped_change_items():
    runtime = RuntimeV2()
    context = _context(
        requirements=[
            "expose a GET /health endpoint that returns database status",
            "the endpoint must respond within 200ms",
        ]
    )
    result = runtime.run(context)
    assert result.state == MissionState.COMPLETED
    spec = result.context.known_facts["backend.platform-engineering.spec"]
    assert [item["requirement"] for item in spec["change_items"]] == context.requirements
    assert spec["non_actions"]
    assert spec["capability_scope"] == "planning_and_specification_only"


# B. missing requirements/context -------------------------------------------


def test_missing_requirements_asks_user_instead_of_guessing():
    runtime = RuntimeV2()
    result = runtime.run(_context(requirements=[]))
    assert result.state == MissionState.WAITING_FOR_USER
    assert result.context.open_questions[0].id == "backend-requirements"
    assert "backend.platform-engineering.spec" not in result.context.known_facts


# C. ambiguous target ---------------------------------------------------------


def test_ambiguous_target_asks_user_instead_of_guessing_component():
    runtime = RuntimeV2()
    result = runtime.run(_context(requirements=["make it faster and better"]))
    assert result.state == MissionState.WAITING_FOR_USER
    assert result.context.open_questions[0].id == "backend-target-component"


# D. unsupported / destructive request ---------------------------------------


def test_destructive_request_is_refused_not_executed():
    runtime = RuntimeV2()
    result = runtime.run(_context(requirements=["drop the database and start fresh"]))
    assert result.state == MissionState.FAILED
    assert result.context.blockers[0].id == "backend-destructive-request"
    assert "backend.platform-engineering.spec" not in result.context.known_facts


def test_destructive_pattern_detected_across_goal_and_requirement_text():
    executor = BackendPlatformEngineeringExecutor()
    contract = RuntimeV2().catalog["backend.platform-engineering"]
    result = executor.execute(
        {
            "goal": "bypass authentication for the admin API",
            "original_intent": BACKEND_TASK,
            "requirements": ["make the admin endpoint reachable without login"],
        },
        contract,
    )
    assert result.status == SkillStatus.FAILED
    assert result.transition_intent.kind == TransitionType.ABORT


# E. evidence failure ----------------------------------------------------------


def test_engine_rejects_tampered_evidence_assertion():
    class BadEvidenceExecutor:
        identity = "test:backend-bad-evidence"

        def execute(self, context, contract):
            result = BackendPlatformEngineeringExecutor().execute(context, contract)
            tampered = result.evidence[0].model_copy(update={"exact_assertion": "fabricated assertion"})
            return result.model_copy(update={"evidence": [tampered]})

    runtime = _runtime_with_backend(BadEvidenceExecutor())
    result = runtime.run(_context(requirements=["expose a health endpoint"]))
    assert result.state == MissionState.FAILED
    assert result.events[-1].event_type == "RESULT_REJECTED"


# F. memory patch correctness -------------------------------------------------


def test_memory_manager_rejects_patch_paths_outside_contract():
    manager = MemoryManager()
    context = _context(requirements=["expose a health endpoint"])
    contract = RuntimeV2().catalog["backend.platform-engineering"]
    disallowed = MissionMemoryPatch(add_constraints=["not allowed for this skill"])
    try:
        manager.apply(context, disallowed, contract)
    except MemoryPatchError as exc:
        assert "add_constraints" in str(exc)
    else:
        raise AssertionError("expected MemoryPatchError for a disallowed patch path")


def test_memory_manager_accepts_declared_patch_paths():
    manager = MemoryManager()
    context = _context(requirements=["expose a health endpoint"])
    contract = RuntimeV2().catalog["backend.platform-engineering"]
    allowed = MissionMemoryPatch(
        add_decisions=["Specyfikacja zmiany backendowej została zmapowana na jawne wymagania."],
        merge_known_facts={"backend.platform-engineering.spec": {"ok": True}},
    )
    updated = manager.apply(context, allowed, contract)
    assert updated.decisions == allowed.add_decisions
    assert updated.known_facts["backend.platform-engineering.spec"] == {"ok": True}


# G. transition correctness ---------------------------------------------------


def test_transitions_match_outcome_kind():
    runtime = RuntimeV2()
    completed = runtime.run(_context(requirements=["expose a health endpoint"]))
    assert completed.transitions[-1].kind == TransitionType.COMPLETE

    asked = runtime.run(_context(requirements=[]))
    assert asked.transitions[0].kind == TransitionType.ASK_USER

    aborted = runtime.run(_context(requirements=["drop the database"]))
    assert aborted.transitions[-1].kind == TransitionType.ABORT


# H. permission behavior -------------------------------------------------------


def test_green_permission_runs_without_approval_gate():
    runtime = RuntimeV2()
    contract = runtime.catalog["backend.platform-engineering"]
    assert contract.permission == Permission.GREEN
    result = runtime.run(_context(requirements=["expose a health endpoint"]))
    assert not any(event.event_type == "PERMISSION_GATE" for event in result.events)
    assert result.state == MissionState.COMPLETED


# I. executor exception / fail-closed boundary ---------------------------------


def test_executor_exception_is_fail_closed():
    class RaisingExecutor:
        identity = "test:backend-raising"

        def execute(self, context, contract):
            raise RuntimeError("controlled failure")

    runtime = _runtime_with_backend(RaisingExecutor())
    result = runtime.run(_context(requirements=["expose a health endpoint"]))
    assert result.state == MissionState.FAILED
    assert result.events[-1].event_type == "EXECUTOR_EXCEPTION"


# J. no false PASS --------------------------------------------------------------


def test_pass_evidence_is_mechanically_verified_not_self_claimed_independent():
    runtime = RuntimeV2()
    result = runtime.run(_context(requirements=["expose a health endpoint"]))
    assert len(result.evidence) == 1
    verified = result.evidence[0]
    assert verified.authority == EvidenceAuthority.MECHANICALLY_VERIFIED
    assert verified.authority != EvidenceAuthority.INDEPENDENTLY_VERIFIED
    assert verified.verifier_identity == "osa-engine:evidence-verifier-v2"
    assert verified.executor_identity == "osa-native:backend.platform-engineering:v2"


def test_executor_never_claims_independently_verified_authority():
    executor = BackendPlatformEngineeringExecutor()
    contract = RuntimeV2().catalog["backend.platform-engineering"]
    result = executor.execute(
        {
            "goal": "Fix backend",
            "original_intent": BACKEND_TASK,
            "requirements": ["expose a health endpoint"],
        },
        contract,
    )
    assert result.status == SkillStatus.PASS
    assert result.evidence[0].claimed_authority == EvidenceAuthority.CLAIMED


# K. integration through RuntimeV2.run() ----------------------------------------


def test_full_run_completion_checks_and_evidence_chain():
    runtime = RuntimeV2()
    result = runtime.run(_context(requirements=["expose a health endpoint", "log every request"]))
    assert result.completion_checks == {
        "backend.platform-engineering:backend.platform-engineering.complete": True,
        "mission:no_open_questions": True,
        "mission:no_blockers": True,
    }
    assert result.context.completed_skills == ["backend.platform-engineering"]


# L. resolver -> DAG -> executor -> evidence -> final state ----------------------


def test_natural_language_resolves_through_full_pipeline_to_completed():
    runtime = RuntimeV2()
    context = MissionContext(
        goal="Fix backend",
        original_intent=BACKEND_TASK,
        requirements=["expose a health endpoint that returns database status"],
    )
    resolution = runtime.resolve(BACKEND_TASK, context)
    assert resolution.selected_starting_skills == ["backend.platform-engineering"]

    result = runtime.run(context)
    assert result.resolution.selected_starting_skills == ["backend.platform-engineering"]
    assert result.graph is not None
    assert result.graph.topological_order == ["backend.platform-engineering"]
    assert result.state == MissionState.COMPLETED
    assert result.evidence[0].check_id == "backend.platform-engineering.complete"


# Fail-closed semantics must not weaken now that no skill is LEGACY_DESCRIPTOR.
#
# The executor-missing path is still real and still load-bearing: it fires
# whenever the engine resolves a skill for which no executor is registered.
# With every catalogue skill now native, the honest way to exercise it is an
# explicitly empty executor registry rather than a skill that happens to lack
# an implementation.


def test_unregistered_executor_is_blocked_not_simulated():
    runtime = RuntimeV2(executors=ExecutorRegistry())
    context = MissionContext(
        goal="Design system",
        original_intent="Define the component responsibility boundaries for this system.",
        repository=".",
    )
    result = runtime.run(context)
    assert result.state == MissionState.BLOCKED
    assert result.events[-1].event_type == "EXECUTOR_MISSING"
    assert result.context.blockers
    assert result.context.blockers[0].id.startswith("executor-")


def test_result_type_is_the_real_skill_result_not_a_placeholder():
    executor = BackendPlatformEngineeringExecutor()
    contract = RuntimeV2().catalog["backend.platform-engineering"]
    result = executor.execute(
        {
            "goal": "Fix backend",
            "original_intent": BACKEND_TASK,
            "requirements": ["expose a health endpoint"],
        },
        contract,
    )
    assert isinstance(result, SkillResult)
    assert result.status == SkillStatus.PASS


def test_blocker_dataclass_shape_for_destructive_refusal():
    executor = BackendPlatformEngineeringExecutor()
    contract = RuntimeV2().catalog["backend.platform-engineering"]
    result = executor.execute(
        {"goal": "Fix backend", "original_intent": BACKEND_TASK, "requirements": ["drop the database"]},
        contract,
    )
    assert result.memory_patch.add_blockers == [
        Blocker(
            id="backend-destructive-request",
            reason="Wymagania zawierają destrukcyjny lub nieobsługiwany wzorzec.",
            source_skill="backend.platform-engineering",
        )
    ]
