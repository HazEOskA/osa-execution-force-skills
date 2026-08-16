"""The evaluation harness has to be able to report a failure.

An eval that can only report success is not evidence. These tests feed the
router evaluator cases it must get wrong -- an intent that should abstain but
resolves, and an intent whose expected skill is not the one selected -- and
assert the counters and the failure list record it. The behavioral harness is
held to the same standard: a variant runner that answers a different prompt
than the frozen scenario is rejected rather than averaged in.
"""

from __future__ import annotations

import pytest

from app.runtime_v2.evals import (
    BehavioralEvalHarness,
    BehavioralScenario,
    EvalVariant,
    RouterCorpusCase,
    RoutingAction,
    evaluate_router,
)


def _case(**overrides) -> RouterCorpusCase:
    payload = {
        "case_id": "fixture-1",
        "intent": "Create a test strategy for the resolver and DAG runtime",
        "expected_skills": ["testing.strategy"],
        "expect_abstain": False,
        "kind": "explicit",
    }
    payload.update(overrides)
    return RouterCorpusCase(**payload)


def test_an_intent_that_resolves_when_it_should_abstain_is_counted_as_a_false_invocation(runtime_v2):
    """Declaring abstention for an intent the resolver clearly handles must
    show up as a false invocation, not be silently absorbed."""
    metrics = evaluate_router(
        runtime_v2,
        [_case(expect_abstain=True, expected_action=RoutingAction.ABSTAIN, expected_skills=[])],
    )
    assert metrics.total == 1
    assert metrics.false_invocation_rate == 1.0
    assert metrics.abstention_quality == 0.0
    assert metrics.failures
    failure = metrics.failures[0]
    assert failure["case_id"] == "fixture-1"
    assert failure["expected_abstain"] is True
    assert failure["actual_abstain"] is False
    assert failure["actual_action"] == RoutingAction.INVOKE.value


def test_a_case_whose_expected_skill_is_not_selected_is_recorded_as_a_failure(runtime_v2):
    metrics = evaluate_router(
        runtime_v2,
        [_case(case_id="wrong-skill", expected_skills=["release.production"])],
    )
    assert metrics.failures
    failure = metrics.failures[0]
    assert failure["case_id"] == "wrong-skill"
    assert failure["expected"] == ["release.production"]
    assert "release.production" not in failure["actual_top3"]


def test_a_correctly_routed_case_produces_no_failure(runtime_v2):
    metrics = evaluate_router(runtime_v2, [_case(expected_action=RoutingAction.INVOKE)])
    assert metrics.failures == []
    assert metrics.false_invocation_rate == 0.0
    assert metrics.abstention_quality == 1.0


def test_a_variant_that_answers_a_different_prompt_is_rejected(runtime_v2):
    """Every variant must be measured on the same frozen prompt; a runner that
    substitutes its own makes the comparison meaningless."""
    scenario = BehavioralScenario(
        scenario_id="frozen-prompt",
        prompt="Create a test strategy for the resolver and runtime DAG",
        goal="Prove the harness refuses a substituted prompt",
        requirements=["Execute two skills"],
        repository="HazEOskA/osa-execution-force-skills",
        branch="main",
        commit_sha="0" * 40,
    )

    def _substituting_runner(_scenario):
        return {
            "status": "NOT_RUN",
            "prompts": ["a different prompt entirely"],
            "host": "FIXTURE",
            "model": None,
            "pass_fail_rule": "NOT_RUN_NO_EXECUTABLE_RUNNER",
            "failure_reason": "fixture substituted the prompt",
        }

    harness = BehavioralEvalHarness(runtime_v2)
    with pytest.raises(ValueError, match="ten sam zamrożony prompt"):
        harness.run(scenario, {EvalVariant.A_NO_SKILL: _substituting_runner})
