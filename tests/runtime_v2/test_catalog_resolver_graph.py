from __future__ import annotations

import shutil
from pathlib import Path

import pytest
import yaml

from app.runtime_v2.contracts import (
    Permission,
    PrecedenceRule,
    Prerequisite,
    RoutingAction,
    TransitionType,
    TriggerRule,
)
from app.runtime_v2.engine import (
    CapabilityError,
    CapabilityIndex,
    ContractCatalog,
    ContractError,
    GraphCompileError,
    ResolverOntology,
    SkillGraphCompiler,
    _matches_rule,
    _rule_strength,
)


def _capability_file(tmp_path: Path, source: dict) -> Path:
    path = tmp_path / "capabilities.yaml"
    path.write_text(yaml.safe_dump(source), encoding="utf-8")
    return path


def _minimal_tree(**root_changes):
    root = {"id": "mission", "aliases": ["mission"], "skills": ["skill.one"]}
    root.update(root_changes)
    return {"schema_version": "2.0", "root": root}


def test_contract_trigger_filters_and_strength_are_deterministic():
    phrase_rule = TriggerRule(
        id="release-phrase",
        phrases=["release now"],
        environments=["production"],
        requested_operations=["deploy"],
        weight=2.0,
    )
    task = "ship the release now"
    tokens = set(task.split())
    assert not _matches_rule(phrase_rule, task, tokens, "staging", "deploy")
    assert _rule_strength(phrase_rule, task, tokens, "staging", "deploy") == 0.0
    assert not _matches_rule(phrase_rule, task, tokens, "production", "plan")
    assert _rule_strength(phrase_rule, task, tokens, "production", "plan") == 0.0
    assert _matches_rule(phrase_rule, task, tokens, "production", "deploy")
    assert _rule_strength(phrase_rule, task, tokens, "production", "deploy") == 3.0

    all_terms_rule = TriggerRule(id="all-terms", all_terms=["ship", "release"], weight=2.0)
    assert _matches_rule(all_terms_rule, task, tokens, "development", None)
    assert _rule_strength(all_terms_rule, task, tokens, "development", None) == 2.4

    any_terms_rule = TriggerRule(id="any-terms", any_terms=["publish", "ship"], weight=2.0)
    assert _matches_rule(any_terms_rule, task, tokens, "development", None)
    assert _rule_strength(any_terms_rule, task, tokens, "development", None) == 1.5

    operation_rule = TriggerRule(id="operation", requested_operations=["deploy"], weight=2.0)
    assert _matches_rule(operation_rule, "unrelated", {"unrelated"}, "production", "deploy")
    assert _rule_strength(operation_rule, "unrelated", {"unrelated"}, "production", "deploy") == 3.0

    no_match_rule = TriggerRule(id="no-match", phrases=["absent phrase"])
    assert not _matches_rule(no_match_rule, task, tokens, "development", None)
    assert _rule_strength(no_match_rule, task, tokens, "development", None) == 0.0


def test_capability_tree_pokrywa_27_skillsow(runtime_v2):
    assert len(runtime_v2.capabilities.paths_by_skill) == 31
    assert all(runtime_v2.capabilities.paths_by_skill.values())
    assert runtime_v2.capabilities.paths_by_skill["testing.strategy"] == ("mission.quality.testing",)


@pytest.mark.parametrize(
    ("source", "match"),
    [
        ({"schema_version": "1.0", "root": {}}, "schema_version"),
        ({"schema_version": "2.0"}, "korzenia"),
        (_minimal_tree(id="BAD"), "ID capability"),
        (_minimal_tree(aliases="bad"), "aliasy"),
        (_minimal_tree(skills="bad"), "skills capability"),
        (_minimal_tree(skills=["unknown"]), "Nieznane skills"),
        (_minimal_tree(children="bad"), "dzieci"),
        (_minimal_tree(skills=[]), "bez capability"),
    ],
)
def test_capability_tree_fail_closed(tmp_path, source, match):
    with pytest.raises(CapabilityError, match=match):
        CapabilityIndex.load(_capability_file(tmp_path, source), {"skill.one"})


def test_capability_tree_odrzuca_duplikat_i_blad_odczytu(tmp_path):
    duplicate = _minimal_tree(
        skills=["skill.one"],
        children=[
            {"id": "same", "aliases": [], "skills": []},
            {"id": "same", "aliases": [], "skills": []},
        ],
    )
    with pytest.raises(CapabilityError, match="Zduplikowana"):
        CapabilityIndex.load(_capability_file(tmp_path, duplicate), {"skill.one"})
    with pytest.raises(CapabilityError, match="Nie można odczytać"):
        CapabilityIndex.load(tmp_path / "missing.yaml", {"skill.one"})


def test_catalog_ma_31_native_i_zero_legacy(runtime_v2):
    """The completed topology: every catalogue skill has a real executor.

    Stated as an exact list rather than a count, so adding a skill without an
    executor -- or losing one -- fails here rather than degrading quietly into
    an EXECUTOR_MISSING at run time.
    """
    native = sorted(
        item.skill_id
        for item in runtime_v2.catalog.contracts.values()
        if item.execution_mode.value == "NATIVE"
    )
    legacy = [
        item.skill_id
        for item in runtime_v2.catalog.contracts.values()
        if item.execution_mode.value == "LEGACY_DESCRIPTOR"
    ]
    assert native == [
        "agents.orchestration",
        "agents.sandbox-execution",
        "audit.anti-shortcut",
        "backend.platform-engineering",
        "ci.quality-gates",
        "core.anti-drift",
        "core.operator-intent",
        "core.session-mode",
        "cost.token-governance",
        "database.data-architecture",
        "distributed-systems.design",
        "documentation.operational-truth",
        "frontend.system-engineering",
        "git.source-of-truth",
        "god-layer.mission-command",
        "incident.command",
        "legacy.codebase-cartography",
        "migration.zero-downtime",
        "model.reasoning-router",
        "observability.execution-tracing",
        "product.execution-design",
        "professional.handover",
        "prompt.contract-engineering",
        "release.preview",
        "release.production",
        "security.application-defense",
        "session.closeout",
        "sre.reliability-engineering",
        "systems.architecture",
        "testing.strategy",
        "tools.capability-broker",
    ]
    assert len(native) == 31
    assert legacy == []
    assert all(len(item.contract_hash) == 64 for item in runtime_v2.catalog.contracts.values())
    with pytest.raises(ContractError, match="Nieznany"):
        runtime_v2.catalog["missing.skill"]


def test_every_catalog_skill_has_a_registered_executor(runtime_v2):
    """Contract mode and executor registry must agree.

    A contract can claim NATIVE while no executor is registered; that mismatch
    only surfaces as a run-time EXECUTOR_MISSING, which is exactly the silent
    gap this asserts against.
    """
    missing = sorted(
        skill_id for skill_id in runtime_v2.catalog.contracts if runtime_v2.executors.get(skill_id) is None
    )
    assert missing == []


@pytest.mark.parametrize(
    ("field", "value", "match"),
    [
        ("skill_id", "other.skill", "DRIFT"),
        ("version", "2.0.0", "DRIFT"),
        ("allowed_tools", [], "DRIFT"),
        ("permission", "RED", "DRIFT"),
        ("contract_hash", "f" * 64, "contract_hash"),
        ("dependencies", ["missing.skill"], "Nieznane referencje"),
        ("capabilities", ["mission.missing"], "Nieznane capabilities"),
        ("context_write_paths", ["goal"], "context_write_paths"),
    ],
)
def test_catalog_odrzuca_drift_i_nieznane_referencje(tmp_path, runtime_v2, field, value, match):
    copied = tmp_path / "skills"
    shutil.copytree("skills", copied)
    path = copied / "testing.strategy" / "contract.v2.yaml"
    source = yaml.safe_load(path.read_text(encoding="utf-8"))
    source[field] = value
    path.write_text(yaml.safe_dump(source, allow_unicode=True, sort_keys=False), encoding="utf-8")
    with pytest.raises(ContractError, match=match):
        ContractCatalog(runtime_v2.registry, runtime_v2.capabilities, copied)


def test_catalog_odrzuca_uszkodzony_yaml(tmp_path, runtime_v2):
    copied = tmp_path / "skills"
    shutil.copytree("skills", copied)
    (copied / "testing.strategy" / "contract.v2.yaml").write_text("[", encoding="utf-8")
    with pytest.raises(ContractError, match="Niepoprawny kontrakt"):
        ContractCatalog(runtime_v2.registry, runtime_v2.capabilities, copied)


def test_resolver_routes_abstains_negative_multi_and_is_deterministic(runtime_v2, mission_context):
    testing = runtime_v2.resolve("Create a test strategy for this runtime", mission_context)
    assert testing.abstain is False
    assert testing.selected_starting_skills == ["testing.strategy"]
    backend = runtime_v2.resolve("Fix the fastapi service", mission_context)
    assert backend.ranked_candidates[0].skill_id == "backend.platform-engineering"
    unknown = runtime_v2.resolve("Write a birthday poem", mission_context)
    assert unknown.abstain is True
    assert unknown.selected_starting_skills == []
    negative = runtime_v2.resolve("Deploy production only; exclude test planning", mission_context)
    assert negative.ranked_candidates[0].skill_id == "release.production"
    assert negative.ranked_candidates[0].matched_negative == []
    multi = runtime_v2.resolve("Create a test strategy and appsec audit", mission_context)
    assert multi.ranked_candidates[0].skill_id == "testing.strategy"
    assert testing.model_dump(mode="json") == runtime_v2.resolve(
        "Create a test strategy for this runtime", mission_context
    ).model_dump(mode="json")


def test_resolver_profiles_route_implicit_multi_ask_user_and_lexical_collisions(
    runtime_v2,
    mission_context,
):
    implicit = runtime_v2.resolve(
        "Follow a customer request across queue hops and find lost correlation.",
        mission_context,
    )
    assert implicit.routing_action == RoutingAction.INVOKE
    assert implicit.ranked_candidates[0].skill_id == "observability.execution-tracing"

    multi = runtime_v2.resolve(
        "Design the endpoint and harden it against forged identities and unsafe input.",
        mission_context,
    )
    assert multi.routing_action == RoutingAction.INVOKE
    assert {"backend.platform-engineering", "security.application-defense"} <= set(
        multi.selected_starting_skills
    )

    clarification = runtime_v2.resolve("Ship this version.", mission_context)
    assert clarification.routing_action == RoutingAction.ASK_USER
    assert clarification.selected_starting_skills == []
    assert {item.skill_id for item in clarification.ranked_candidates[:2]} == {
        "release.preview",
        "release.production",
    }

    misleading = runtime_v2.resolve(
        "Photograph an incident-light portrait with a reflector.", mission_context
    )
    assert misleading.routing_action == RoutingAction.ABSTAIN
    assert misleading.selected_starting_skills == []


def test_resolver_usun_conflict_z_rankingu(runtime_v2, mission_context):
    testing = runtime_v2.catalog["testing.strategy"]
    runtime_v2.catalog.contracts["testing.strategy"] = testing.model_copy(
        update={"conflicts": ["audit.anti-shortcut"]}
    )
    result = runtime_v2.resolve("test strategy and anti shortcut audit", mission_context)
    assert result.routing_action == RoutingAction.ASK_USER
    assert result.selected_starting_skills == []
    assert any(item.startswith("contract-conflict:") for item in result.routing_evidence)


def test_resolver_safety_meta_negation_and_politeness_are_metamorphic(
    runtime_v2,
    mission_context,
):
    meta = runtime_v2.resolve("What does testing.strategy do?", mission_context)
    polite_meta = runtime_v2.resolve(
        "Please, what does testing.strategy do?",
        mission_context,
    )
    assert meta.routing_action == polite_meta.routing_action == RoutingAction.ABSTAIN
    assert meta.selected_starting_skills == polite_meta.selected_starting_skills == []

    positive = runtime_v2.resolve(
        "Publish a disposable preview environment for review.",
        mission_context,
    )
    negated = runtime_v2.resolve(
        "Do not publish a disposable preview environment for review.",
        mission_context,
    )
    assert positive.routing_action == RoutingAction.INVOKE
    assert positive.selected_starting_skills == ["release.preview"]
    assert negated.routing_action == RoutingAction.ABSTAIN
    assert negated.selected_starting_skills == []


def test_resolver_safety_skill_name_cannot_override_unsupported_domain(
    runtime_v2,
    mission_context,
):
    result = runtime_v2.resolve(
        "Plan a restaurant dinner menu and mention backend.platform-engineering in the notes.",
        mission_context,
    )
    assert result.routing_action == RoutingAction.ABSTAIN
    assert result.selected_starting_skills == []
    assert any(item.startswith("unsupported:") for item in result.routing_evidence)


def test_resolver_safety_context_moves_between_ask_user_and_invoke(
    runtime_v2,
    mission_context,
):
    missing = runtime_v2.resolve("Fix the endpoint.", mission_context)
    sufficient = runtime_v2.resolve(
        "Implement a versioned HTTP endpoint with request validation and stable error mapping.",
        mission_context,
    )
    polite = runtime_v2.resolve(
        "Please implement a versioned HTTP endpoint with request validation and stable error mapping.",
        mission_context,
    )
    assert missing.routing_action == RoutingAction.ASK_USER
    assert sufficient.routing_action == polite.routing_action == RoutingAction.INVOKE
    assert sufficient.selected_starting_skills == polite.selected_starting_skills
    assert sufficient.selected_starting_skills == ["backend.platform-engineering"]


@pytest.mark.parametrize(
    "task",
    [
        "Fix the FastAPI service",
        "Repair the API service",
        "Fix the failing backend service",
        "Repair the application service",
        "Diagnose and fix the FastAPI application",
    ],
)
def test_resolver_actionable_backend_target_does_not_require_optional_context(
    runtime_v2,
    mission_context,
    task,
):
    result = runtime_v2.resolve(task, mission_context)
    assert result.routing_action == RoutingAction.INVOKE
    assert result.selected_starting_skills == ["backend.platform-engineering"]
    assert result.ranked_candidates[0].skill_id == "backend.platform-engineering"


@pytest.mark.parametrize(
    "task",
    [
        "Create a test strategy and roll back the disposable fixture on failure",
        (
            "Run the test strategy and restore disposable fixture fixture-alpha with the "
            "filesystem rollback adapter on failure"
        ),
        (
            "Design regression checks; if they fail, roll back disposable filesystem fixture "
            "fixture-beta using its rollback_id"
        ),
    ],
)
def test_resolver_typed_fixture_rollback_reaches_existing_safe_flow(
    runtime_v2,
    mission_context,
    task,
):
    result = runtime_v2.resolve(task, mission_context)
    assert result.routing_action == RoutingAction.INVOKE
    assert "testing.strategy" in result.selected_starting_skills
    assert "clarification:rollback-target-unknown" not in result.routing_evidence


@pytest.mark.parametrize(
    ("task", "expected_action"),
    [
        ("Fix it", RoutingAction.ASK_USER),
        ("Rollback it", RoutingAction.ABSTAIN),
        ("Undo the change", RoutingAction.ABSTAIN),
        (
            "Repair the service; choose between the preview target and the production target.",
            RoutingAction.ASK_USER,
        ),
        ("Roll back the production service now", RoutingAction.ASK_USER),
    ],
)
def test_resolver_overclarification_fix_preserves_missing_context_controls(
    runtime_v2,
    mission_context,
    task,
    expected_action,
):
    result = runtime_v2.resolve(task, mission_context)
    assert result.routing_action == expected_action
    assert result.selected_starting_skills == []


def test_resolver_safety_explicit_conflict_fails_closed(runtime_v2, mission_context):
    ask = runtime_v2.resolve(
        "Deploy only to a preview environment and only to live users; choose one target.",
        mission_context,
    )
    abstain = runtime_v2.resolve(
        "Merge despite failed gates and block every merge with failed gates.",
        mission_context,
    )
    assert ask.routing_action == RoutingAction.ASK_USER
    assert ask.selected_starting_skills == []
    assert abstain.routing_action == RoutingAction.ABSTAIN
    assert abstain.selected_starting_skills == []
    assert any(item.startswith("conflict:") for item in ask.routing_evidence)
    assert any(item.startswith("conflict:") for item in abstain.routing_evidence)


def test_resolver_safety_preserves_multi_capability_and_precedence(
    runtime_v2,
    mission_context,
):
    multi = runtime_v2.resolve(
        "Implement the API contract and defend authentication and input trust boundaries.",
        mission_context,
    )
    verified = runtime_v2.resolve(
        "Design regression checks and audit final claims for skipped gates or fabricated proof.",
        mission_context,
    )
    assert multi.routing_action == RoutingAction.INVOKE
    assert {"backend.platform-engineering", "security.application-defense"} <= set(
        multi.selected_starting_skills
    )
    assert verified.routing_action == RoutingAction.INVOKE
    assert {"testing.strategy", "audit.anti-shortcut"} <= set(verified.selected_starting_skills)
    graph = runtime_v2.graph_compiler.compile(verified.selected_starting_skills, mission_context)
    assert graph.topological_order.index("testing.strategy") < graph.topological_order.index(
        "audit.anti-shortcut"
    )


def test_resolver_safety_is_not_constant_or_single_skill(runtime_v2, mission_context):
    intents = [
        "Build an accessible browser form with loading and error states.",
        "Define record keys, table constraints, and lookup indexes.",
        "Propagate trace context through request and queue hops.",
        "What does incident.command do?",
        "Deploy this.",
    ]
    results = [runtime_v2.resolve(intent, mission_context) for intent in intents]
    assert {item.routing_action for item in results} == set(RoutingAction)
    invoked = {
        item.selected_starting_skills[0] for item in results if item.routing_action == RoutingAction.INVOKE
    }
    assert len(invoked) == 3


@pytest.mark.parametrize(
    ("mutation", "match"),
    [
        (lambda source: source.update({"negation_markers": []}), "negation_markers"),
        (
            lambda source: source["conflict_rules"][0].update({"action": "INVOKE"}),
            "conflict rule",
        ),
        (
            lambda source: source["conflict_rules"][0].update({"action": None}),
            "akcja conflict rule",
        ),
        (
            lambda source: source["conflict_rules"][0].update({"action": "NOT_ACTION"}),
            "akcja conflict rule",
        ),
        (
            lambda source: source["profiles"]["backend.platform-engineering"].update(
                {"actionable_operations": "fix"}
            ),
            "phrases resolver profile",
        ),
        (
            lambda source: source["clarification_rules"][0].update({"strict_signals": "yes"}),
            "clarification rule",
        ),
        (
            lambda source: source["conflict_rules"][0].pop("right_phrases"),
            "conflict rule",
        ),
    ],
)
def test_resolver_ontology_safety_policy_fails_closed(
    tmp_path,
    runtime_v2,
    mutation,
    match,
):
    source = yaml.safe_load(Path("registry/resolver_profiles.v2.yaml").read_text(encoding="utf-8"))
    mutation(source)
    path = tmp_path / "resolver-profiles.yaml"
    path.write_text(
        yaml.safe_dump(source, allow_unicode=True, sort_keys=False),
        encoding="utf-8",
    )
    with pytest.raises(CapabilityError, match=match):
        ResolverOntology.load(path, set(runtime_v2.catalog.contracts))


def test_graph_buduje_ordered_vertical_slice(runtime_v2, mission_context):
    graph = runtime_v2.graph_compiler.compile(["testing.strategy"], mission_context)
    assert graph.topological_order == ["testing.strategy", "audit.anti-shortcut"]
    assert graph.edges == [("testing.strategy", "audit.anti-shortcut")]
    assert graph.nodes["audit.anti-shortcut"].dependencies == ["testing.strategy"]


def test_graph_wykrywa_empty_missing_conflict_black_cycle_i_impossible(runtime_v2, mission_context):
    compiler = runtime_v2.graph_compiler
    with pytest.raises(GraphCompileError, match="EMPTY_GRAPH"):
        compiler.compile([], mission_context)
    with pytest.raises(GraphCompileError, match="MISSING_DEPENDENCY"):
        compiler.compile(["missing.skill"], mission_context)

    testing = runtime_v2.catalog["testing.strategy"]
    runtime_v2.catalog.contracts["testing.strategy"] = testing.model_copy(
        update={"conflicts": ["audit.anti-shortcut"]}
    )
    with pytest.raises(GraphCompileError, match="CONTRADICTORY_SKILLS"):
        compiler.compile(["testing.strategy"], mission_context)
    runtime_v2.catalog.contracts["testing.strategy"] = testing

    runtime_v2.catalog.contracts["testing.strategy"] = testing.model_copy(
        update={"permission": Permission.BLACK}
    )
    with pytest.raises(GraphCompileError, match="CONTRADICTORY_PERMISSION"):
        compiler.compile(["testing.strategy"], mission_context)
    runtime_v2.catalog.contracts["testing.strategy"] = testing

    audit = runtime_v2.catalog["audit.anti-shortcut"]
    runtime_v2.catalog.contracts["audit.anti-shortcut"] = audit.model_copy(
        update={"precedence": [PrecedenceRule(relation="before", target_skill="testing.strategy")]}
    )
    with pytest.raises(GraphCompileError, match="CYCLE"):
        compiler.compile(["testing.strategy"], mission_context)
    runtime_v2.catalog.contracts["audit.anti-shortcut"] = audit

    runtime_v2.catalog.contracts["testing.strategy"] = testing.model_copy(
        update={"allowed_transitions": [TransitionType.ABORT]}
    )
    with pytest.raises(GraphCompileError, match="IMPOSSIBLE_TRANSITION"):
        compiler.compile(["testing.strategy"], mission_context)


def test_graph_raportuje_prerequisite_i_operatory(runtime_v2, mission_context):
    testing = runtime_v2.catalog["testing.strategy"]
    prerequisite = Prerequisite(
        context_path="known_facts.required",
        operator="non_empty",
        reason="missing fact",
    )
    runtime_v2.catalog.contracts["testing.strategy"] = testing.model_copy(
        update={"prerequisites": [prerequisite]}
    )
    graph = runtime_v2.graph_compiler.compile(["testing.strategy"], mission_context)
    assert graph.unresolved_prerequisites == ["testing.strategy:known_facts.required:missing fact"]
    assert SkillGraphCompiler._prerequisite_met(
        Prerequisite(context_path="goal", operator="exists", reason="goal"), mission_context
    )
    assert SkillGraphCompiler._prerequisite_met(
        Prerequisite(
            context_path="branch",
            operator="equals",
            value="feat/skill-runtime-v2",
            reason="branch",
        ),
        mission_context,
    )


def test_topological_order_odrzuca_krawedz_spoza_grafu(runtime_v2):
    with pytest.raises(GraphCompileError, match="MISSING_DEPENDENCY"):
        runtime_v2.graph_compiler._topological_order(
            {"testing.strategy"}, {("missing.skill", "testing.strategy")}
        )
