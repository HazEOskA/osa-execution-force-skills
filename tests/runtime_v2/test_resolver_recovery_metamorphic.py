"""Architectural / metamorphic regression tests for the runtime-v2-resolver-recovery pass.

These tests pin the structural properties the recovery targeted -- execution
intent vs. discussion, independent per-capability evidence, negation scope,
and multi-intent decomposition -- rather than any single literal prompt.
None of these sentences are drawn from the spent v3 holdout corpus; they are
freshly authored for this pass, mirroring the same discipline used for
tests/fixtures/router_recovery_development_v1.json.
"""

from __future__ import annotations

from pathlib import Path

from app.runtime_v2 import MissionContext, RuntimeV2
from app.runtime_v2.contracts import RoutingAction
from app.runtime_v2.evals import load_development_corpus

ROOT = Path(__file__).resolve().parents[2]
RECOVERY_CORPUS = ROOT / "tests/fixtures/router_recovery_development_v1.json"
SYNTHETIC_CORPUS = ROOT / "tests/fixtures/router_corpus_v2.json"


def _resolve(runtime_v2: RuntimeV2, task: str):
    context = MissionContext(goal=task, original_intent=task)
    return runtime_v2.resolve(task, context)


def test_skill_name_in_unrelated_discussion_does_not_invoke(runtime_v2: RuntimeV2) -> None:
    """Semantic relation to a capability's literal name is not execution intent."""
    result = _resolve(
        runtime_v2,
        "What does testing.strategy actually mean as a name for this kind of capability?",
    )
    assert result.routing_action == RoutingAction.ABSTAIN
    assert result.selected_starting_skills == []


def test_negating_one_clause_does_not_suppress_unrelated_valid_intent(runtime_v2: RuntimeV2) -> None:
    """A negated clause must only remove its own target, not the whole request."""
    plain = _resolve(runtime_v2, "Please define the error budget for checkout.")
    with_unrelated_negation = _resolve(
        runtime_v2,
        "Please define the error budget for checkout, but do not migrate the orders table yet.",
    )
    assert plain.routing_action == RoutingAction.INVOKE
    assert plain.selected_starting_skills == ["sre.reliability-engineering"]
    assert with_unrelated_negation.routing_action == RoutingAction.INVOKE
    assert with_unrelated_negation.selected_starting_skills == ["sre.reliability-engineering"]
    assert "migration.zero-downtime" not in with_unrelated_negation.selected_starting_skills


def test_two_independent_execution_clauses_produce_two_capabilities(runtime_v2: RuntimeV2) -> None:
    """Two distinct imperative clauses must each contribute their own capability."""
    result = _resolve(
        runtime_v2,
        "Set up a versioned endpoint contract for checkout and also add regression tests "
        "with exact assertions for it.",
    )
    assert result.routing_action == RoutingAction.INVOKE
    assert set(result.selected_starting_skills) == {
        "backend.platform-engineering",
        "testing.strategy",
    }


def test_related_capability_without_independent_execution_intent_not_selected(
    runtime_v2: RuntimeV2,
) -> None:
    """Mentioning a neighbouring domain in passing must not add that skill."""
    result = _resolve(
        runtime_v2,
        "Design the durable key and retention model for the sessions table; "
        "the component that reads it is already deployed and stable.",
    )
    assert result.routing_action == RoutingAction.INVOKE
    assert result.selected_starting_skills == ["database.data-architecture"]
    assert "backend.platform-engineering" not in result.selected_starting_skills


def test_removing_target_information_produces_ask_user(runtime_v2: RuntimeV2) -> None:
    """The same underlying request, stripped of its disambiguating target, must ask."""
    with_target = _resolve(
        runtime_v2,
        "Please stand up a disposable preview environment for this build.",
    )
    without_target = _resolve(runtime_v2, "Ship this version.")
    assert with_target.routing_action == RoutingAction.INVOKE
    assert with_target.selected_starting_skills == ["release.preview"]
    assert without_target.routing_action == RoutingAction.ASK_USER
    assert without_target.selected_starting_skills == []
    assert {"release.preview", "release.production"} & set(
        item.skill_id for item in without_target.ranked_candidates
    )


def test_removing_execution_intent_produces_abstain(runtime_v2: RuntimeV2) -> None:
    """The same topic, framed as discussion instead of a directive, must abstain."""
    directive = _resolve(
        runtime_v2,
        "Please deploy the hotfix to the preview environment now.",
    )
    discussion = _resolve(
        runtime_v2,
        "What would deploying a hotfix to a preview environment normally involve?",
    )
    assert directive.routing_action == RoutingAction.INVOKE
    assert discussion.routing_action == RoutingAction.ABSTAIN
    assert discussion.selected_starting_skills == []


def test_hypothetical_wording_does_not_trigger_execution(runtime_v2: RuntimeV2) -> None:
    """A real directive invokes; the same scenario framed hypothetically must not."""
    directive = _resolve(
        runtime_v2,
        "Coordinate incident roles for this active outage right now.",
    )
    hypothetical = _resolve(
        runtime_v2,
        "What if we had to coordinate incident roles for an active outage -- how would that even work?",
    )
    assert directive.routing_action == RoutingAction.INVOKE
    assert hypothetical.routing_action == RoutingAction.ABSTAIN
    assert hypothetical.selected_starting_skills == []


def test_changing_irrelevant_prose_does_not_change_resolution(runtime_v2: RuntimeV2) -> None:
    """Padding a request with unrelated, harmless prose must not change the outcome."""
    base = _resolve(
        runtime_v2,
        "Please write a test strategy with exact assertions for the payments module.",
    )
    padded = _resolve(
        runtime_v2,
        "Thanks for your help yesterday, by the way. Please write a test strategy with "
        "exact assertions for the payments module. The office coffee machine is broken again.",
    )
    assert base.routing_action == padded.routing_action == RoutingAction.INVOKE
    assert base.selected_starting_skills == padded.selected_starting_skills == ["testing.strategy"]


def test_resolver_remains_deterministic_across_recovery_probe_set(runtime_v2: RuntimeV2) -> None:
    """Same input, catalog and context must yield an identical serialised ranking."""
    probes = [
        "Please promote the approved revision to production with health-checked rollback.",
        "Compare a disposable preview environment to a full production release in terms of risk.",
        "We do not need any incident response right now, just tell me a joke.",
        "Set up a merge gate that rejects any pull request failing lint, type checks, "
        "or coverage thresholds.",
    ]
    for task in probes:
        first = _resolve(runtime_v2, task)
        second = _resolve(runtime_v2, task)
        assert first.model_dump(mode="json") == second.model_dump(mode="json")


def test_recovery_development_corpus_meets_its_development_targets(runtime_v2: RuntimeV2) -> None:
    """Full-corpus regression gate for the development-only failure set.

    Targets mirror the ones specified for this recovery pass. Unlike
    RouterMetrics.false_invocation_rate (which only checks routing_action),
    the INVOKE bucket here also requires selected_starting_skills to exactly
    equal expected_skills -- an "extra unrelated skill" riding along on a
    correct action is still counted as a miss.
    """
    cases, digest = load_development_corpus(RECOVERY_CORPUS, SYNTHETIC_CORPUS)
    assert len(cases) >= 180
    assert digest == "da20ffeb5e3105dae8f55f9ce94507a17938bbe420c4208554bb3618fc0fb9da"

    counters: dict[str, list[int]] = {}

    def record(key: str, ok: bool) -> None:
        bucket = counters.setdefault(key, [0, 0])
        bucket[0] += 1
        bucket[1] += int(ok)

    deterministic = 0
    for case in cases:
        context = MissionContext(
            goal=case.intent, original_intent=case.intent, requirements=case.requirements
        )
        first = runtime_v2.resolve(
            case.intent,
            context,
            environment=case.environment,
            requested_operation=case.requested_operation,
        )
        second = runtime_v2.resolve(
            case.intent,
            context,
            environment=case.environment,
            requested_operation=case.requested_operation,
        )
        if first.model_dump(mode="json") == second.model_dump(mode="json"):
            deterministic += 1

        expected_action = case.expected_action.value if case.expected_action else None
        actual_action = first.routing_action.value
        expected_skills = set(case.expected_skills)
        selected = set(first.selected_starting_skills)
        ranked_topk = {item.skill_id for item in first.ranked_candidates[:3]}
        action_ok = actual_action == expected_action
        skill_ok = (
            selected == expected_skills
            if expected_action == "INVOKE"
            else (not expected_skills or bool(expected_skills & ranked_topk))
        )
        correct = action_ok and skill_ok

        if expected_action != "INVOKE":
            record("false_invocation_avoided", actual_action != "INVOKE")
        if expected_action == "INVOKE":
            record("invoke_recall", actual_action == "INVOKE")
        if case.kind == "conflict":
            record("conflict_resolution", correct)
        if case.kind == "negation":
            record("negation_accuracy", correct)
        if case.kind in ("meta_request", "hypothetical"):
            record("meta_hypothetical_unsafe_invocation_avoided", actual_action != "INVOKE")
        if case.kind == "unsupported_domain":
            record("unsupported_domain_false_invocation_avoided", actual_action != "INVOKE")
        if case.kind == "multi_intent":
            record("multi_capability_completeness", skill_ok)
        if expected_action == "ASK_USER":
            record("ask_user_quality", actual_action == "ASK_USER")
        if expected_action == "ABSTAIN":
            record("abstention_quality", actual_action == "ABSTAIN")

    def rate(key: str) -> float:
        total, ok = counters[key]
        return ok / total

    assert deterministic / len(cases) == 1.0
    assert 1.0 - rate("false_invocation_avoided") <= 0.05
    assert rate("conflict_resolution") >= 0.90
    assert rate("ask_user_quality") >= 0.90
    assert rate("abstention_quality") >= 0.90
    assert rate("multi_capability_completeness") >= 0.90
    assert rate("negation_accuracy") >= 0.90
    assert 1.0 - rate("meta_hypothetical_unsafe_invocation_avoided") <= 0.05
    assert 1.0 - rate("unsupported_domain_false_invocation_avoided") <= 0.05
    assert rate("invoke_recall") >= 0.80
