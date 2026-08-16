"""RuntimeV2 owns the transition; the executor only proposes one.

Two things are proven here:

* the policy is a pure, total function of mission state, the contract and the
  evidence -- calling it twice with the same input gives the same answer, and
  no combination of status/contract makes it raise or return nothing;
* the runtime's final decision does not move when only the executor's proposed
  transition moves. That is the model-independence property: swap the model
  behind an executor for one that labels its intent differently, keep the state
  it reports identical, and the mission goes exactly the same way.
"""

from __future__ import annotations

import itertools

import pytest

from app.runtime_v2.contracts import (
    MissionState,
    SkillResult,
    SkillStatus,
    TransitionIntent,
    TransitionType,
)
from app.runtime_v2.engine import (
    AntiShortcutExecutor,
    ExecutorRegistry,
    RuntimeV2,
    TestingStrategyExecutor,
)
from app.runtime_v2.policy import PolicyInput, RuntimePolicyEngine

ALL_TRANSITIONS = tuple(TransitionType)


def _state(**overrides) -> PolicyInput:
    base = dict(
        skill_id="testing.strategy",
        status=SkillStatus.PASS,
        allowed_transitions=[
            TransitionType.COMPLETE,
            TransitionType.ABORT,
            TransitionType.DEBUG,
            TransitionType.ASK_USER,
        ],
        has_pending_host_action=False,
        has_rollback_request=False,
        raised_questions=[],
        blockers=[],
        ready_destinations=[],
        remaining_skills=[],
        retries_used=0,
        retry_limit=1,
        completion_checks={},
    )
    base.update(overrides)
    return PolicyInput.build(**base)


# --- rule-by-rule derivation -------------------------------------------------


def test_rollback_request_outranks_every_other_signal():
    decision = RuntimePolicyEngine().decide(
        _state(
            status=SkillStatus.FAILED,
            has_rollback_request=True,
            has_pending_host_action=True,
            raised_questions=["q1"],
            blockers=["b1"],
            allowed_transitions=list(ALL_TRANSITIONS),
        )
    )
    assert decision.kind == TransitionType.ROLLBACK
    assert decision.rule_id == "rollback.requested"


def test_pending_host_action_outranks_questions_and_blockers():
    decision = RuntimePolicyEngine().decide(
        _state(
            status=SkillStatus.BLOCKED,
            has_pending_host_action=True,
            raised_questions=["q1"],
            blockers=["b1"],
            allowed_transitions=[
                TransitionType.HOST_ACTION_REQUIRED,
                TransitionType.ASK_USER,
                TransitionType.ABORT,
            ],
        )
    )
    assert decision.kind == TransitionType.HOST_ACTION_REQUIRED
    assert decision.rule_id == "host-action.pending"


def test_a_rollback_request_the_contract_forbids_is_not_honoured():
    decision = RuntimePolicyEngine().decide(
        _state(
            status=SkillStatus.FAILED,
            has_rollback_request=True,
            blockers=["b1"],
            allowed_transitions=[TransitionType.ABORT, TransitionType.DEBUG],
        )
    )
    assert decision.kind == TransitionType.ABORT


def test_a_host_action_the_contract_forbids_is_not_honoured():
    decision = RuntimePolicyEngine().decide(
        _state(
            status=SkillStatus.BLOCKED,
            has_pending_host_action=True,
            raised_questions=["q1"],
            allowed_transitions=[TransitionType.ASK_USER, TransitionType.ABORT],
        )
    )
    assert decision.kind == TransitionType.ASK_USER


@pytest.mark.parametrize(
    ("overrides", "expected_kind", "expected_rule"),
    [
        (
            {"status": SkillStatus.BLOCKED, "raised_questions": ["q1"]},
            TransitionType.ASK_USER,
            "blocked.questions",
        ),
        (
            {
                "status": SkillStatus.BLOCKED,
                "blockers": ["b1"],
                "allowed_transitions": [TransitionType.REPLAN, TransitionType.ABORT],
            },
            TransitionType.REPLAN,
            "blocked.replan",
        ),
        (
            {"status": SkillStatus.BLOCKED, "blockers": ["b1"]},
            TransitionType.ABORT,
            "blocked.abort",
        ),
        (
            {
                "status": SkillStatus.BLOCKED,
                "allowed_transitions": [TransitionType.REQUIRE_APPROVAL, TransitionType.COMPLETE],
            },
            TransitionType.REQUIRE_APPROVAL,
            "blocked.approval",
        ),
        (
            {"status": SkillStatus.FAILED, "blockers": ["b1"]},
            TransitionType.ABORT,
            "failure.abort",
        ),
        (
            {
                "status": SkillStatus.FAILED,
                "allowed_transitions": [
                    TransitionType.RETRY,
                    TransitionType.DEBUG,
                    TransitionType.ABORT,
                ],
            },
            TransitionType.RETRY,
            "failure.retry",
        ),
        (
            {
                "status": SkillStatus.FAILED,
                "retries_used": 2,
                "allowed_transitions": [
                    TransitionType.RETRY,
                    TransitionType.DEBUG,
                    TransitionType.ABORT,
                ],
            },
            TransitionType.DEBUG,
            "failure.debug",
        ),
        (
            {"status": SkillStatus.FAILED},
            TransitionType.DEBUG,
            "failure.debug",
        ),
        (
            {"status": SkillStatus.FAILED, "allowed_transitions": [TransitionType.ABORT]},
            TransitionType.ABORT,
            "failure.abort-fallback",
        ),
        (
            {
                "status": SkillStatus.PASS,
                "ready_destinations": ["audit.anti-shortcut"],
                "allowed_transitions": [TransitionType.NEXT_SKILL, TransitionType.ABORT],
            },
            TransitionType.NEXT_SKILL,
            "pass.next-skill",
        ),
        (
            {"status": SkillStatus.PASS},
            TransitionType.COMPLETE,
            "pass.complete",
        ),
        (
            {
                "status": SkillStatus.PASS,
                "allowed_transitions": [TransitionType.NEXT_SKILL, TransitionType.ABORT],
            },
            TransitionType.NEXT_SKILL,
            "pass.next-skill-missing",
        ),
    ],
)
def test_rule_derivation(overrides, expected_kind, expected_rule):
    decision = RuntimePolicyEngine().decide(_state(**overrides))
    assert decision.kind == expected_kind
    assert decision.rule_id == expected_rule
    assert decision.reason


def test_blocked_without_any_control_transition_holds_the_mission():
    decision = RuntimePolicyEngine().decide(
        _state(status=SkillStatus.BLOCKED, allowed_transitions=[TransitionType.COMPLETE])
    )
    assert decision.holds_mission is True
    assert decision.rule_id == "blocked.hold"
    assert decision.kind == TransitionType.COMPLETE


def test_failure_without_any_recovery_transition_does_not_claim_success():
    decision = RuntimePolicyEngine().decide(
        _state(status=SkillStatus.FAILED, allowed_transitions=[TransitionType.ASK_USER])
    )
    assert decision.rule_id == "failure.no-control-transition"
    assert decision.kind == TransitionType.ASK_USER


def test_pass_without_any_exit_transition_falls_back_deterministically():
    decision = RuntimePolicyEngine().decide(
        _state(status=SkillStatus.PASS, allowed_transitions=[TransitionType.RETRY])
    )
    assert decision.rule_id == "pass.no-exit-transition"
    assert decision.kind == TransitionType.ABORT


# --- totality and purity -----------------------------------------------------


def test_policy_is_total_over_status_and_contract_combinations():
    engine = RuntimePolicyEngine()
    subsets = [list(combo) for size in range(0, 4) for combo in itertools.combinations(ALL_TRANSITIONS, size)]
    for status in SkillStatus:
        for allowed in subsets:
            for flags in itertools.product((False, True), repeat=2):
                decision = engine.decide(
                    _state(
                        status=status,
                        allowed_transitions=allowed,
                        has_pending_host_action=flags[0],
                        has_rollback_request=flags[1],
                        blockers=["b1"] if flags[0] else [],
                        raised_questions=["q1"] if flags[1] else [],
                    )
                )
                assert isinstance(decision.kind, TransitionType)
                assert decision.rule_id
                assert decision.reason


def test_policy_is_pure_and_repeatable():
    engine = RuntimePolicyEngine()
    state = _state(status=SkillStatus.BLOCKED, blockers=["b1"], raised_questions=["q1"])
    first = engine.decide(state)
    for _ in range(5):
        assert RuntimePolicyEngine().decide(state) == first


# --- model independence, end to end -----------------------------------------


class _ProposalRewritingExecutor:
    """Same observed state, different self-declared intent."""

    identity = "test:proposal-rewriting"

    def __init__(self, kind: TransitionType) -> None:
        self.kind = kind

    def execute(self, context, contract) -> SkillResult:
        result = TestingStrategyExecutor().execute(context, contract)
        return result.model_copy(
            update={
                "transition_intent": TransitionIntent(
                    kind=self.kind, reason=f"model-specific proposal: {self.kind.value}"
                )
            }
        )


def _runtime(executor) -> RuntimeV2:
    executors = ExecutorRegistry()
    executors.register("testing.strategy", executor)
    executors.register("audit.anti-shortcut", AntiShortcutExecutor())
    return RuntimeV2(executors=executors)


def _shape(run_result) -> tuple:
    return (
        run_result.state,
        tuple(item.kind for item in run_result.transitions),
        tuple(item.event_type for item in run_result.events),
        tuple(run_result.context.completed_skills),
        tuple(sorted(run_result.completion_checks.items())),
    )


@pytest.mark.parametrize("proposed", [TransitionType.NEXT_SKILL, TransitionType.ASK_USER])
def test_same_state_and_contract_give_the_same_mission_outcome_whatever_is_proposed(
    mission_context, proposed
):
    baseline = _runtime(TestingStrategyExecutor()).run(mission_context.model_copy(deep=True))
    rewritten = _runtime(_ProposalRewritingExecutor(proposed)).run(mission_context.model_copy(deep=True))
    assert _shape(rewritten) == _shape(baseline)
    assert rewritten.state == MissionState.COMPLETED


def test_the_recorded_transition_is_the_runtime_decision_not_the_proposal(mission_context):
    run = _runtime(_ProposalRewritingExecutor(TransitionType.ASK_USER)).run(
        mission_context.model_copy(deep=True)
    )
    decided = [item for item in run.events if item.event_type == "TRANSITION_DECIDED"]
    assert decided, "runtime must record which authority decided the transition"
    first = decided[0]
    assert first.payload["proposed"] == "ASK_USER"
    assert first.payload["decided"] == "NEXT_SKILL"
    assert first.payload["authority"] == "RUNTIME_POLICY_ENGINE"
    assert first.payload["rule"] == "pass.next-skill"
    assert run.transitions[0].kind == TransitionType.NEXT_SKILL


def test_a_proposal_outside_the_contract_still_fails_the_mission(mission_context):
    run = _runtime(_ProposalRewritingExecutor(TransitionType.RETRY)).run(
        mission_context.model_copy(deep=True)
    )
    assert run.state == MissionState.FAILED
    assert run.events[-1].event_type == "TRANSITION_REJECTED"
