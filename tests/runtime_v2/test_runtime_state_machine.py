from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass

from app.runtime_v2.contracts import (
    ApprovalGrant,
    Blocker,
    Budget,
    EvidencePromotionRequest,
    MissionMemoryPatch,
    MissionState,
    Permission,
    Prerequisite,
    RollbackExecutionReceipt,
    RollbackRequest,
    SkillResult,
    SkillStatus,
    TokenUsage,
    TransitionIntent,
    TransitionType,
)
from app.runtime_v2.engine import (
    AntiShortcutExecutor,
    ExecutorRegistry,
    RuntimeV2,
    TestingStrategyExecutor,
)


def _runtime_with(testing_executor, rollback_executor=None, audit_executor=None) -> RuntimeV2:
    executors = ExecutorRegistry()
    executors.register("testing.strategy", testing_executor)
    executors.register("audit.anti-shortcut", audit_executor or AntiShortcutExecutor())
    return RuntimeV2(executors=executors, rollback_executor=rollback_executor)


def _rollback_binding(request: RollbackRequest) -> dict:
    request_fingerprint = hashlib.sha256(
        json.dumps(
            request.model_dump(mode="json"),
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode()
    ).hexdigest()
    return {
        "rollback_id": request.rollback_id,
        "idempotency_key": request.idempotency_key,
        "target_identity": "fixture:rollback-target",
        "pre_state": {"value": "before"},
        "operation": "fixture rollback",
        "post_state": {"value": "after"},
        "request_fingerprint": request_fingerprint,
    }


def _verified_rollback(request, _context) -> RollbackExecutionReceipt:
    return RollbackExecutionReceipt(
        **_rollback_binding(request),
        execution_performed=True,
        postcondition_verified=True,
        executor_identity="test:rollback-executor",
        verifier_identity="test:rollback-postcondition-verifier",
        verification_method="fixture_postcondition_check",
        exact_assertion="Fixture rollback przywrócił stan początkowy.",
        artifact="fixture://rollback-receipt",
        artifact_sha256="a" * 64,
        command="fixture rollback",
        cwd="/fixture",
        exit_code=0,
    )


class RaisingExecutor:
    identity = "test:raising"

    def execute(self, context, contract):
        raise RuntimeError("controlled failure")


@dataclass
class TransitionExecutor:
    kind: TransitionType
    pass_after: int | None = None
    calls: int = 0
    identity: str = "test:transition"

    def execute(self, context, contract):
        self.calls += 1
        if self.pass_after is not None and self.calls >= self.pass_after:
            return TestingStrategyExecutor().execute(context, contract)
        # The transition_intent is only a proposal now -- RuntimePolicyEngine
        # decides. So this fixture drives the runtime by producing the *state*
        # each transition is derived from: a rollback request for ROLLBACK, a
        # recorded blocker for ABORT, a bare failure for RETRY/DEBUG.
        return SkillResult(
            status=SkillStatus.FAILED,
            transition_intent=TransitionIntent(kind=self.kind, reason=f"request {self.kind.value}"),
            memory_patch=(
                MissionMemoryPatch(
                    add_blockers=[
                        Blocker(
                            id="fixture-abort-blocker",
                            reason="controlled abort blocker",
                            source_skill=contract.skill_id,
                        )
                    ]
                )
                if self.kind == TransitionType.ABORT
                else MissionMemoryPatch()
            ),
            rollback_request=(
                RollbackRequest(
                    rollback_type="TEST",
                    target={"fixture": "rollback"},
                    reason="controlled rollback",
                )
                if self.kind == TransitionType.ROLLBACK
                else None
            ),
        )


class BudgetExecutor:
    identity = "test:budget"

    def execute(self, context, contract):
        result = TestingStrategyExecutor().execute(context, contract)
        return result.model_copy(update={"token_usage": TokenUsage(prompt_tokens=11, completion_tokens=0)})


class BadEvidenceExecutor:
    identity = "test:bad-evidence"

    def execute(self, context, contract):
        result = TestingStrategyExecutor().execute(context, contract)
        evidence = result.evidence[0].model_copy(update={"exact_assertion": "fabricated assertion"})
        return result.model_copy(update={"evidence": [evidence]})


class BadPatchExecutor:
    identity = "test:bad-patch"

    def execute(self, context, contract):
        result = TestingStrategyExecutor().execute(context, contract)
        return result.model_copy(update={"memory_patch": MissionMemoryPatch(add_constraints=["not allowed"])})


class BadTransitionExecutor:
    identity = "test:bad-transition"

    def execute(self, context, contract):
        result = TestingStrategyExecutor().execute(context, contract)
        return result.model_copy(
            update={
                "transition_intent": TransitionIntent(
                    kind=TransitionType.RETRY,
                    reason="not declared by testing contract",
                )
            }
        )


class BadPromotionAuditExecutor:
    identity = "test:bad-promotion-audit"

    def execute(self, context, contract):
        result = AntiShortcutExecutor().execute(context, contract)
        return result.model_copy(
            update={
                "evidence_promotions": [
                    EvidencePromotionRequest(
                        source_evidence_id="missing-evidence",
                        verification_method="controlled invalid promotion",
                    )
                ]
            }
        )


class PassWithoutMemoryExecutor:
    identity = "test:pass-without-memory"

    def execute(self, context, contract):
        result = TestingStrategyExecutor().execute(context, contract)
        return result.model_copy(
            update={
                "memory_patch": MissionMemoryPatch(
                    add_decisions=["producer intentionally omitted shared fact"]
                )
            }
        )


def test_runtime_vertical_slice_hash_chain_memory_transition_and_completion(runtime_v2, mission_context):
    result = runtime_v2.run(mission_context)
    assert result.state == MissionState.COMPLETED
    assert result.context.completed_skills == ["testing.strategy", "audit.anti-shortcut"]
    assert "testing.strategy.plan" in result.context.known_facts
    assert result.context.known_facts["audit.anti-shortcut.verdict"] == "PASS"
    assert [item.kind for item in result.transitions] == [
        TransitionType.NEXT_SKILL,
        TransitionType.COMPLETE,
    ]
    assert result.transitions[0].selected_destination == "audit.anti-shortcut"
    assert [item.authority.value for item in result.evidence] == [
        "MECHANICALLY_VERIFIED",
        "MECHANICALLY_VERIFIED",
        "INDEPENDENTLY_VERIFIED",
    ]
    assert result.evidence[-1].source_evidence_id == result.evidence[0].evidence_id
    assert result.evidence[-1].executor_identity == "osa-native:testing.strategy:v2"
    assert result.evidence[-1].verifier_identity == "osa-native:audit.anti-shortcut:v2"
    # 4 GOD LAYER boot/control events + 9 lifecycle events + 2 policy audit records.
    assert len(result.events) == 15
    decided = [item for item in result.events if item.event_type == "TRANSITION_DECIDED"]
    assert [item.payload["authority"] for item in decided] == [
        "RUNTIME_POLICY_ENGINE",
        "RUNTIME_POLICY_ENGINE",
    ]
    assert result.events[0].previous_hash == "0" * 64
    assert all(
        current.previous_hash == previous.event_hash
        for previous, current in zip(result.events[:-1], result.events[1:], strict=True)
    )
    assert all(result.completion_checks.values())


def test_transition_intent_wplywa_na_wybor_gotowego_skilla(runtime_v2):
    selected = runtime_v2._select_destination(
        TransitionIntent(
            kind=TransitionType.NEXT_SKILL,
            reason="Wybierz capability audytu",
            preferred_capability="mission.quality.audit",
        ),
        ["testing.strategy", "audit.anti-shortcut"],
    )
    assert selected == "audit.anti-shortcut"

    explicit = runtime_v2._select_destination(
        TransitionIntent(
            kind=TransitionType.NEXT_SKILL,
            reason="Jawny kandydat ma pierwszeństwo",
            preferred_capability="mission.quality.testing",
            candidate_destinations=["audit.anti-shortcut"],
        ),
        ["testing.strategy", "audit.anti-shortcut"],
    )
    assert explicit == "audit.anti-shortcut"


def test_runtime_abstains_and_testing_skill_asks_user(runtime_v2, mission_context):
    no_skill_context = mission_context.model_copy(deep=True)
    no_skill_context.original_intent = "Write a birthday poem about a bicycle"
    abstained = runtime_v2.run(no_skill_context)
    assert abstained.state == MissionState.WAITING_FOR_USER
    assert abstained.graph is None
    assert abstained.transitions[0].kind == TransitionType.ASK_USER
    assert abstained.context.open_questions[0].id == "resolver-abstain"

    ask_context = mission_context.model_copy(deep=True)
    ask_context.original_intent = "Create a test strategy for this runtime"
    ask_context.requirements = []
    asked = runtime_v2.run(ask_context)
    assert asked.state == MissionState.WAITING_FOR_USER
    assert asked.graph is not None
    assert asked.context.current_skill == "testing.strategy"
    assert asked.context.open_questions[0].id == "testing-requirements"


def test_runtime_waits_for_unresolved_graph_prerequisite(runtime_v2, mission_context):
    testing = runtime_v2.catalog["testing.strategy"]
    runtime_v2.catalog.contracts["testing.strategy"] = testing.model_copy(
        update={
            "prerequisites": [
                Prerequisite(
                    context_path="known_facts.operator_choice",
                    operator="non_empty",
                    reason="operator choice required",
                )
            ]
        }
    )
    result = runtime_v2.run(mission_context)
    assert result.state == MissionState.WAITING_FOR_USER
    assert result.events[-1].event_type == "PREREQUISITES_UNRESOLVED"


def test_permission_gate_stops_before_the_executor_runs(runtime_v2, mission_context):
    """The gate must hold before any executor work, and release only on approval.

    Previously this ended at EXECUTOR_MISSING because the gated skill had no
    implementation. security.application-defense is native now, so the second
    half asserts the real consequence instead: the approval releases the gate
    and the executor genuinely runs, failing closed on the repository it was
    never given rather than inventing an analysis.
    """
    mission_context.original_intent = "Run an appsec security review"
    waiting = runtime_v2.run(mission_context)
    assert waiting.state == MissionState.WAITING_FOR_APPROVAL
    assert waiting.transitions[0].kind == TransitionType.REQUIRE_APPROVAL
    assert waiting.transitions[0].permission_impact == Permission.YELLOW
    assert "SKILL_STARTED" not in [item.event_type for item in waiting.events]

    mission_context.approvals = [
        ApprovalGrant(
            approval_id="approval-1",
            skill_id="security.application-defense",
            permission=Permission.YELLOW,
            operation_hash="f" * 64,
            verified_by_engine=True,
        )
    ]
    approved = runtime_v2.run(mission_context)
    assert approved.state != MissionState.WAITING_FOR_APPROVAL
    assert "SKILL_STARTED" in [item.event_type for item in approved.events]
    assert "security.application-defense.analysis" not in approved.context.known_facts


def test_executor_exception_bad_evidence_bad_patch_and_transition_fail_closed(mission_context):
    raised = _runtime_with(RaisingExecutor()).run(mission_context.model_copy(deep=True))
    assert raised.state == MissionState.FAILED
    assert raised.events[-1].event_type == "EXECUTOR_EXCEPTION"

    rejected_evidence = _runtime_with(BadEvidenceExecutor()).run(mission_context.model_copy(deep=True))
    assert rejected_evidence.state == MissionState.FAILED
    assert rejected_evidence.events[-1].event_type == "RESULT_REJECTED"

    rejected_patch = _runtime_with(BadPatchExecutor()).run(mission_context.model_copy(deep=True))
    assert rejected_patch.state == MissionState.FAILED
    assert rejected_patch.events[-1].event_type == "RESULT_REJECTED"

    rejected_transition = _runtime_with(BadTransitionExecutor()).run(mission_context.model_copy(deep=True))
    assert rejected_transition.state == MissionState.FAILED
    assert rejected_transition.events[-1].event_type == "TRANSITION_REJECTED"

    rejected_promotion = _runtime_with(
        TestingStrategyExecutor(),
        audit_executor=BadPromotionAuditExecutor(),
    ).run(mission_context.model_copy(deep=True))
    assert rejected_promotion.state == MissionState.FAILED
    assert rejected_promotion.events[-1].event_type == "RESULT_REJECTED"


def test_budget_gate_blocks_after_verified_result(mission_context):
    mission_context.budget = Budget(maximum_tokens=10)
    result = _runtime_with(BudgetExecutor()).run(mission_context)
    assert result.state == MissionState.BLOCKED
    assert result.context.token_usage.total_tokens == 11
    assert result.events[-1].event_type == "BUDGET_EXCEEDED"


def test_retry_success_exhaustion_and_step_limit(mission_context):
    retry_once = TransitionExecutor(kind=TransitionType.RETRY, pass_after=2)
    runtime = _runtime_with(retry_once)
    testing = runtime.catalog["testing.strategy"]
    runtime.catalog.contracts["testing.strategy"] = testing.model_copy(
        update={"allowed_transitions": [*testing.allowed_transitions, TransitionType.RETRY]}
    )
    succeeded = runtime.run(mission_context.model_copy(deep=True))
    assert succeeded.state == MissionState.COMPLETED
    assert retry_once.calls == 2

    always_retry = TransitionExecutor(kind=TransitionType.RETRY)
    runtime = _runtime_with(always_retry)
    testing = runtime.catalog["testing.strategy"]
    runtime.catalog.contracts["testing.strategy"] = testing.model_copy(
        update={"allowed_transitions": [*testing.allowed_transitions, TransitionType.RETRY]}
    )
    exhausted = runtime.run(mission_context.model_copy(deep=True))
    assert exhausted.state == MissionState.FAILED
    assert exhausted.events[-1].event_type == "RETRY_EXHAUSTED"

    step_limited_executor = TransitionExecutor(kind=TransitionType.RETRY)
    runtime = _runtime_with(step_limited_executor)
    testing = runtime.catalog["testing.strategy"]
    runtime.catalog.contracts["testing.strategy"] = testing.model_copy(
        update={"allowed_transitions": [*testing.allowed_transitions, TransitionType.RETRY]}
    )
    limited = runtime.run(mission_context.model_copy(deep=True), max_steps=1)
    assert limited.state == MissionState.BLOCKED
    assert limited.events[-1].event_type == "STEP_LIMIT"


def test_replan_debug_abort_and_rollback_paths(mission_context):
    replanned = _runtime_with(PassWithoutMemoryExecutor()).run(mission_context.model_copy(deep=True))
    assert replanned.state == MissionState.BLOCKED
    assert replanned.events[-1].event_type == "REPLAN_REQUIRES_NEW_INPUT"

    debug = _runtime_with(TransitionExecutor(kind=TransitionType.DEBUG)).run(
        mission_context.model_copy(deep=True)
    )
    assert debug.state == MissionState.BLOCKED
    assert debug.events[-1].event_type == "DEBUG_DESTINATION_MISSING"

    # ABORT is derived from a failure that recorded a blocker, so the fixture
    # needs the contract to permit writing one.
    abort_runtime = _runtime_with(TransitionExecutor(kind=TransitionType.ABORT))
    testing = abort_runtime.catalog["testing.strategy"]
    abort_runtime.catalog.contracts["testing.strategy"] = testing.model_copy(
        update={"context_write_paths": [*testing.context_write_paths, "add_blockers"]}
    )
    aborted = abort_runtime.run(mission_context.model_copy(deep=True))
    assert aborted.state == MissionState.FAILED
    assert aborted.events[-1].event_type == "MISSION_ABORTED"

    rollback = TransitionExecutor(kind=TransitionType.ROLLBACK)
    runtime = _runtime_with(rollback)
    testing = runtime.catalog["testing.strategy"]
    runtime.catalog.contracts["testing.strategy"] = testing.model_copy(
        update={"allowed_transitions": [*testing.allowed_transitions, TransitionType.ROLLBACK]}
    )
    unsupported = runtime.run(mission_context.model_copy(deep=True))
    assert unsupported.state == MissionState.BLOCKED
    assert unsupported.events[-1].event_type == "ROLLBACK_UNSUPPORTED"

    runtime = _runtime_with(TransitionExecutor(kind=TransitionType.ROLLBACK), _verified_rollback)
    testing = runtime.catalog["testing.strategy"]
    runtime.catalog.contracts["testing.strategy"] = testing.model_copy(
        update={"allowed_transitions": [*testing.allowed_transitions, TransitionType.ROLLBACK]}
    )
    verified = runtime.run(mission_context.model_copy(deep=True))
    assert verified.state == MissionState.BLOCKED
    assert any(item.event_type == "ROLLBACK_COMPLETED_VERIFIED" for item in verified.events)
    rollback_evidence = next(
        item for item in verified.evidence if item.check_id == "rollback.TEST.postcondition"
    )
    assert rollback_evidence.authority.value == "INDEPENDENTLY_VERIFIED"
    assert rollback_evidence.verifier_identity == "test:rollback-postcondition-verifier"

    runtime = _runtime_with(
        TransitionExecutor(kind=TransitionType.ROLLBACK),
        lambda request, _context: RollbackExecutionReceipt(
            **_rollback_binding(request),
            execution_performed=False,
            postcondition_verified=False,
            executor_identity="test:rollback-executor",
            failure_reason="fixture operation rejected",
        ),
    )
    testing = runtime.catalog["testing.strategy"]
    runtime.catalog.contracts["testing.strategy"] = testing.model_copy(
        update={"allowed_transitions": [*testing.allowed_transitions, TransitionType.ROLLBACK]}
    )
    failed = runtime.run(mission_context.model_copy(deep=True))
    assert failed.state == MissionState.FAILED
    assert failed.events[-1].event_type == "ROLLBACK_NOT_PERFORMED"

    runtime = _runtime_with(
        TransitionExecutor(kind=TransitionType.ROLLBACK),
        lambda request, _context: RollbackExecutionReceipt(
            **_rollback_binding(request),
            execution_performed=True,
            postcondition_verified=False,
            executor_identity="test:rollback-executor",
            command="fixture rollback",
            cwd="/fixture",
            exit_code=1,
            failure_reason="postcondition failed",
            partial_failure=True,
        ),
    )
    testing = runtime.catalog["testing.strategy"]
    runtime.catalog.contracts["testing.strategy"] = testing.model_copy(
        update={"allowed_transitions": [*testing.allowed_transitions, TransitionType.ROLLBACK]}
    )
    unverified = runtime.run(mission_context.model_copy(deep=True))
    assert unverified.state == MissionState.FAILED
    assert unverified.events[-1].event_type == "ROLLBACK_POSTCONDITION_UNVERIFIED"

    def broken_rollback(_request, _context):
        raise RuntimeError("controlled rollback adapter failure")

    runtime = _runtime_with(TransitionExecutor(kind=TransitionType.ROLLBACK), broken_rollback)
    testing = runtime.catalog["testing.strategy"]
    runtime.catalog.contracts["testing.strategy"] = testing.model_copy(
        update={"allowed_transitions": [*testing.allowed_transitions, TransitionType.ROLLBACK]}
    )
    adapter_failed = runtime.run(mission_context.model_copy(deep=True))
    assert adapter_failed.state == MissionState.FAILED
    assert adapter_failed.events[-1].event_type == "ROLLBACK_EXECUTOR_FAILED"
