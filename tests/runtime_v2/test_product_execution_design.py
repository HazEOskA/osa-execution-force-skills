"""Focused tests for the product.execution-design native migration.

Covers the bounded first vertical slice: deterministic execution-flow
specification only, no implementation, no user research, no market
validation. Every PASS must be backed by a mechanical postcondition.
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
    MemoryManager,
    MemoryPatchError,
    ProductExecutionDesignExecutor,
    RuntimeV2,
)

PRODUCT_TASK = "Define the feature flow measurable criteria for checkout."


def _context(requirements: list[str] | None = None, goal: str = "Design flow") -> MissionContext:
    return MissionContext(
        goal=goal,
        original_intent=PRODUCT_TASK,
        requirements=requirements or [],
    )


def _runtime_with_product(executor) -> RuntimeV2:
    executors = ExecutorRegistry()
    executors.register("product.execution-design", executor)
    return RuntimeV2(executors=executors)


# A. valid product task -------------------------------------------------------


def test_valid_task_reaches_completed_with_mapped_steps():
    runtime = RuntimeV2()
    context = _context(
        requirements=[
            "deliver a validated checkout flow that reduces cart abandonment",
            "ensure the flow tracks completion rate",
        ]
    )
    result = runtime.run(context)
    assert result.state == MissionState.COMPLETED
    spec = result.context.known_facts["product.execution-design.spec"]
    assert [item["requirement"] for item in spec["steps"]] == context.requirements
    assert all(item["measurable_outcome"] and item["success_criteria"] for item in spec["steps"])
    assert spec["non_scope"]
    assert spec["capability_scope"] == "planning_and_specification_only"


# B. missing requirements/context ---------------------------------------------


def test_missing_requirements_asks_user_instead_of_guessing():
    runtime = RuntimeV2()
    result = runtime.run(_context(requirements=[]))
    assert result.state == MissionState.WAITING_FOR_USER
    assert result.context.open_questions[0].id == "product-requirements"
    assert "product.execution-design.spec" not in result.context.known_facts


# C. non-measurable requirement (ambiguous outcome) ----------------------------


def test_non_measurable_requirement_asks_user_instead_of_inventing_criteria():
    runtime = RuntimeV2()
    result = runtime.run(_context(requirements=["make it nicer"]))
    assert result.state == MissionState.WAITING_FOR_USER
    assert result.context.open_questions[0].id == "product-non-measurable-requirement"


# D. destructive / unsupported request ------------------------------------------


def test_destructive_request_is_refused_not_executed():
    runtime = RuntimeV2()
    result = runtime.run(_context(requirements=["drop the database and start fresh"]))
    assert result.state == MissionState.FAILED
    assert result.context.blockers[0].id == "product-destructive-request"
    assert "product.execution-design.spec" not in result.context.known_facts


# E. evidence failure ------------------------------------------------------------


def test_engine_rejects_tampered_evidence_assertion():
    class BadEvidenceExecutor:
        identity = "test:product-bad-evidence"

        def execute(self, context, contract):
            result = ProductExecutionDesignExecutor().execute(context, contract)
            tampered = result.evidence[0].model_copy(update={"exact_assertion": "fabricated assertion"})
            return result.model_copy(update={"evidence": [tampered]})

    runtime = _runtime_with_product(BadEvidenceExecutor())
    result = runtime.run(_context(requirements=["deliver a validated checkout flow"]))
    assert result.state == MissionState.FAILED
    assert result.events[-1].event_type == "RESULT_REJECTED"


# F. memory patch correctness -----------------------------------------------------


def test_memory_manager_rejects_patch_paths_outside_contract():
    manager = MemoryManager()
    context = _context(requirements=["deliver a validated checkout flow"])
    contract = RuntimeV2().catalog["product.execution-design"]
    disallowed = MissionMemoryPatch(add_constraints=["not allowed for this skill"])
    try:
        manager.apply(context, disallowed, contract)
    except MemoryPatchError as exc:
        assert "add_constraints" in str(exc)
    else:
        raise AssertionError("expected MemoryPatchError for a disallowed patch path")


def test_memory_manager_accepts_declared_patch_paths():
    manager = MemoryManager()
    context = _context(requirements=["deliver a validated checkout flow"])
    contract = RuntimeV2().catalog["product.execution-design"]
    allowed = MissionMemoryPatch(
        add_decisions=["Przepływ wykonania został zmapowany na jawne, mierzalne wymagania."],
        merge_known_facts={"product.execution-design.spec": {"ok": True}},
    )
    updated = manager.apply(context, allowed, contract)
    assert updated.decisions == allowed.add_decisions
    assert updated.known_facts["product.execution-design.spec"] == {"ok": True}


# G. transition correctness ----------------------------------------------------


def test_transitions_match_outcome_kind():
    runtime = RuntimeV2()
    completed = runtime.run(_context(requirements=["deliver a validated checkout flow"]))
    assert completed.transitions[-1].kind == TransitionType.COMPLETE

    asked = runtime.run(_context(requirements=[]))
    assert asked.transitions[0].kind == TransitionType.ASK_USER

    aborted = runtime.run(_context(requirements=["drop the database"]))
    assert aborted.transitions[-1].kind == TransitionType.ABORT


# H. permission behavior --------------------------------------------------------


def test_green_permission_runs_without_approval_gate():
    runtime = RuntimeV2()
    contract = runtime.catalog["product.execution-design"]
    assert contract.permission == Permission.GREEN
    result = runtime.run(_context(requirements=["deliver a validated checkout flow"]))
    assert not any(event.event_type == "PERMISSION_GATE" for event in result.events)
    assert result.state == MissionState.COMPLETED


# I. executor exception / fail-closed boundary -----------------------------------


def test_executor_exception_is_fail_closed():
    class RaisingExecutor:
        identity = "test:product-raising"

        def execute(self, context, contract):
            raise RuntimeError("controlled failure")

    runtime = _runtime_with_product(RaisingExecutor())
    result = runtime.run(_context(requirements=["deliver a validated checkout flow"]))
    assert result.state == MissionState.FAILED
    assert result.events[-1].event_type == "EXECUTOR_EXCEPTION"


# J. no false PASS -----------------------------------------------------------------


def test_pass_evidence_is_mechanically_verified_not_self_claimed_independent():
    runtime = RuntimeV2()
    result = runtime.run(_context(requirements=["deliver a validated checkout flow"]))
    assert len(result.evidence) == 1
    verified = result.evidence[0]
    assert verified.authority == EvidenceAuthority.MECHANICALLY_VERIFIED
    assert verified.authority != EvidenceAuthority.INDEPENDENTLY_VERIFIED
    assert verified.executor_identity == "osa-native:product.execution-design:v2"


def test_executor_never_claims_independently_verified_authority():
    executor = ProductExecutionDesignExecutor()
    contract = RuntimeV2().catalog["product.execution-design"]
    result = executor.execute(
        {
            "goal": "Design flow",
            "original_intent": PRODUCT_TASK,
            "requirements": ["deliver a validated checkout flow"],
        },
        contract,
    )
    assert result.status == SkillStatus.PASS
    assert result.evidence[0].claimed_authority == EvidenceAuthority.CLAIMED


# K. integration through RuntimeV2.run() -------------------------------------------


def test_full_run_completion_checks_and_evidence_chain():
    runtime = RuntimeV2()
    result = runtime.run(
        _context(requirements=["deliver a validated checkout flow", "ensure the flow tracks completion rate"])
    )
    assert result.completion_checks == {
        "product.execution-design:product.execution-design.complete": True,
        "mission:no_open_questions": True,
        "mission:no_blockers": True,
    }
    assert result.context.completed_skills == ["product.execution-design"]


# L. resolver -> DAG -> executor -> evidence -> final state --------------------------


def test_natural_language_resolves_through_full_pipeline_to_completed():
    runtime = RuntimeV2()
    context = MissionContext(
        goal="Design flow",
        original_intent=PRODUCT_TASK,
        requirements=["deliver a validated checkout flow that reduces cart abandonment"],
    )
    resolution = runtime.resolve(PRODUCT_TASK, context)
    assert resolution.selected_starting_skills == ["product.execution-design"]

    result = runtime.run(context)
    assert result.resolution.selected_starting_skills == ["product.execution-design"]
    assert result.graph is not None
    assert result.graph.topological_order == ["product.execution-design"]
    assert result.state == MissionState.COMPLETED
    assert result.evidence[0].check_id == "product.execution-design.complete"


# Fail-closed semantics must not weaken for skills that stayed LEGACY_DESCRIPTOR.


def test_a_still_legacy_skill_remains_executor_missing_after_this_migration():
    runtime = RuntimeV2()
    contract = runtime.catalog["frontend.system-engineering"]
    assert contract.execution_mode == ExecutionMode.LEGACY_DESCRIPTOR
    context = MissionContext(
        goal="Fix frontend",
        original_intent="Build an accessible browser form with loading and error states.",
    )
    result = runtime.run(context)
    assert result.state == MissionState.BLOCKED
    assert result.context.blockers[0].id == "executor-frontend.system-engineering"
    assert result.events[-1].event_type == "EXECUTOR_MISSING"


def test_result_type_is_the_real_skill_result_not_a_placeholder():
    executor = ProductExecutionDesignExecutor()
    contract = RuntimeV2().catalog["product.execution-design"]
    result = executor.execute(
        {
            "goal": "Design flow",
            "original_intent": PRODUCT_TASK,
            "requirements": ["deliver a validated checkout flow"],
        },
        contract,
    )
    assert isinstance(result, SkillResult)
    assert result.status == SkillStatus.PASS


def test_blocker_dataclass_shape_for_destructive_refusal():
    executor = ProductExecutionDesignExecutor()
    contract = RuntimeV2().catalog["product.execution-design"]
    result = executor.execute(
        {"goal": "Design flow", "original_intent": PRODUCT_TASK, "requirements": ["drop the database"]},
        contract,
    )
    assert result.memory_patch.add_blockers == [
        Blocker(
            id="product-destructive-request",
            reason="Wymagania zawierają destrukcyjny lub nieobsługiwany wzorzec.",
            source_skill="product.execution-design",
        )
    ]
