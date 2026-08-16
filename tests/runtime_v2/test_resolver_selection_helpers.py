"""Selection helpers between the ranking and the graph.

Three small functions decide what a resolved mission actually starts with, and
each one exists to stop a specific bad outcome: selecting nothing after
deciding to invoke, starting two skills whose contracts declare they must not
run together, and producing a selection the ranked list cannot explain. They
are exercised directly because the shapes that matter (an empty composition
pool, a genuine conflict pair, a clause-only candidate) are rare in the corpus
and must not depend on it to stay covered.
"""

from __future__ import annotations

import pytest

from app.runtime_v2.contracts import (
    ExecutionMode,
    MissionContext,
    Permission,
    PrecedenceRule,
    RankedCandidate,
    RoutingAction,
    SkillResult,
    SkillStatus,
    TransitionIntent,
    TransitionType,
)
from app.runtime_v2.engine import ExecutorRegistry, RuntimeV2, TestingStrategyExecutor


def _candidate(skill_id: str, score: float = 5.0, **overrides) -> RankedCandidate:
    payload = {
        "skill_id": skill_id,
        "score": score,
        "confidence": 0.9,
        "matched_positive": ["fixture"],
        "capability_paths": [],
        "dependencies": [],
        "conflicts": [],
        "precedence": [],
        "effective_permission": Permission.GREEN,
        "execution_mode": ExecutionMode.NATIVE,
    }
    payload.update(overrides)
    return RankedCandidate(**payload)


# --- _select_skills ----------------------------------------------------------


@pytest.mark.parametrize("action", [RoutingAction.ABSTAIN, RoutingAction.ASK_USER])
def test_nothing_is_selected_unless_the_resolver_decided_to_invoke(runtime_v2, action):
    ranked = [_candidate("testing.strategy")]
    assert runtime_v2.resolver._select_skills(action, ["testing.strategy"], ranked[0], ranked) == []


def test_the_composition_pool_is_the_selection_when_it_has_one(runtime_v2):
    ranked = [_candidate("testing.strategy"), _candidate("audit.anti-shortcut", 4.0)]
    selected = runtime_v2.resolver._select_skills(
        RoutingAction.INVOKE, ["audit.anti-shortcut"], ranked[0], ranked
    )
    assert selected == ["audit.anti-shortcut"]


def test_an_invoke_with_an_empty_pool_falls_back_to_the_top_candidate(runtime_v2):
    """An INVOKE that selected nothing would compile to an empty graph and
    abort a mission the resolver had just accepted."""
    ranked = [_candidate("testing.strategy")]
    selected = runtime_v2.resolver._select_skills(RoutingAction.INVOKE, [], ranked[0], ranked)
    assert selected == ["testing.strategy"]


def test_an_invoke_with_no_pool_and_no_top_candidate_selects_nothing(runtime_v2):
    assert runtime_v2.resolver._select_skills(RoutingAction.INVOKE, [], None, []) == []


def test_a_real_intent_reaches_the_top_candidate_fallback(runtime_v2):
    """Corpus-derived: this intent invokes through the strong top candidate
    rather than through clause decomposition."""
    context = MissionContext(
        goal="Mission command",
        original_intent="Please handle mission command for this repository.",
        requirements=["deliver a verified mission command result"],
    )
    result = runtime_v2.resolve(context.original_intent, context)
    assert result.routing_action == RoutingAction.INVOKE
    assert result.selected_starting_skills


# --- _remove_conflicts -------------------------------------------------------


def test_two_skills_whose_contracts_conflict_are_never_started_together(runtime_v2):
    """No shipped pair declares a conflict today, so the guard is driven with
    a declared one -- the day a contract adds `conflicts`, this must hold."""
    testing = runtime_v2.catalog["testing.strategy"]
    runtime_v2.catalog.contracts["testing.strategy"] = testing.model_copy(
        update={"conflicts": ["audit.anti-shortcut"]}
    )
    ranked = [_candidate("testing.strategy", 9.0), _candidate("audit.anti-shortcut", 4.0)]
    selected = runtime_v2.resolver._remove_conflicts(["testing.strategy", "audit.anti-shortcut"], ranked)
    assert selected == ["testing.strategy"], "the higher-ranked skill wins the conflict"


def test_a_one_directional_conflict_is_honoured_from_either_side(runtime_v2):
    audit = runtime_v2.catalog["audit.anti-shortcut"]
    runtime_v2.catalog.contracts["audit.anti-shortcut"] = audit.model_copy(
        update={"conflicts": ["testing.strategy"]}
    )
    ranked = [_candidate("audit.anti-shortcut", 9.0), _candidate("testing.strategy", 4.0)]
    assert runtime_v2.resolver._remove_conflicts(["testing.strategy", "audit.anti-shortcut"], ranked) == [
        "audit.anti-shortcut"
    ]


def test_skills_without_conflicts_are_all_kept_in_rank_order(runtime_v2):
    ranked = [_candidate("testing.strategy", 9.0), _candidate("audit.anti-shortcut", 4.0)]
    assert runtime_v2.resolver._remove_conflicts(["audit.anti-shortcut", "testing.strategy"], ranked) == [
        "testing.strategy",
        "audit.anti-shortcut",
    ]


# --- _readmit_decomposed_candidates -----------------------------------------


def test_a_clause_only_candidate_is_readmitted_with_a_marker_and_a_negligible_score(runtime_v2):
    ranked = [_candidate("testing.strategy", 9.0)]
    clause_candidate = _candidate("professional.handover", 6.0, matched_positive=["handover"])
    runtime_v2.resolver._readmit_decomposed_candidates(
        ranked,
        ["testing.strategy", "professional.handover"],
        {"professional.handover": clause_candidate},
    )
    assert [item.skill_id for item in ranked] == ["testing.strategy", "professional.handover"]
    readmitted = ranked[-1]
    assert readmitted.score == 0.01
    assert readmitted.confidence == 0.01
    assert "decomposed-clause" in readmitted.matched_positive
    assert "handover" in readmitted.matched_positive
    assert readmitted.score < ranked[0].score, "a clause candidate must never outrank the request"


def test_a_candidate_already_in_the_ranking_is_not_duplicated(runtime_v2):
    ranked = [_candidate("testing.strategy", 9.0)]
    runtime_v2.resolver._readmit_decomposed_candidates(
        ranked, ["testing.strategy"], {"testing.strategy": _candidate("testing.strategy", 3.0)}
    )
    assert [item.skill_id for item in ranked] == ["testing.strategy"]
    assert ranked[0].score == 9.0


def test_a_pool_entry_with_no_clause_model_is_skipped(runtime_v2):
    ranked = [_candidate("testing.strategy", 9.0)]
    runtime_v2.resolver._readmit_decomposed_candidates(ranked, ["professional.handover"], {})
    assert [item.skill_id for item in ranked] == ["testing.strategy"]


# --- graph compilation -------------------------------------------------------


def test_a_precedence_rule_naming_a_skill_outside_the_graph_is_ignored(runtime_v2, mission_context):
    """A precedence rule is an ordering constraint, not a reason to pull an
    unrelated skill into the mission -- and it must not leave a dangling edge."""
    git_contract = runtime_v2.catalog["git.source-of-truth"]
    runtime_v2.catalog.contracts["git.source-of-truth"] = git_contract.model_copy(
        update={"precedence": [PrecedenceRule(relation="before", target_skill="release.production")]}
    )
    graph = runtime_v2.graph_compiler.compile(["git.source-of-truth"], mission_context)
    assert set(graph.nodes) == {"git.source-of-truth"}
    assert graph.topological_order == ["git.source-of-truth"]


# --- DEBUG with a reachable destination --------------------------------------


def test_a_debug_transition_with_a_ready_destination_continues_the_mission(mission_context):
    """DEBUG is only a dead end when the graph has nowhere left to go. With an
    independent skill still ready, the runtime must carry on rather than stop."""

    class _FailsWithoutABlocker:
        identity = "test:fails-without-blocker"

        def __init__(self) -> None:
            self.calls = 0

        def execute(self, context, contract) -> SkillResult:
            self.calls += 1
            return SkillResult(
                status=SkillStatus.FAILED,
                transition_intent=TransitionIntent(
                    kind=TransitionType.DEBUG, reason="diagnose before continuing"
                ),
            )

    failing = _FailsWithoutABlocker()
    executors = ExecutorRegistry()
    executors.register("testing.strategy", TestingStrategyExecutor())
    executors.register("audit.anti-shortcut", failing)
    runtime = RuntimeV2(executors=executors)
    # Make the two skills independent so one can still be ready after the
    # other fails.
    for skill_id, updates in (
        ("audit.anti-shortcut", {"dependencies": [], "precedence": []}),
        ("testing.strategy", {"precedence": []}),
    ):
        contract = runtime.catalog[skill_id]
        runtime.catalog.contracts[skill_id] = contract.model_copy(update=updates)

    result = runtime.run(mission_context.model_copy(deep=True))
    started = [item.payload["skill_id"] for item in result.events if item.event_type == "SKILL_STARTED"]
    assert started == ["audit.anti-shortcut", "testing.strategy"]
    decided = [item for item in result.events if item.event_type == "TRANSITION_DECIDED"]
    assert decided[0].payload["decided"] == "DEBUG"
    assert decided[0].payload["rule"] == "failure.debug"
    assert failing.calls == 1
