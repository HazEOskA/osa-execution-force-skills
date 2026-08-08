from __future__ import annotations

import shutil
from pathlib import Path

import pytest
import yaml

from app.runtime_v2.contracts import (
    Permission,
    PrecedenceRule,
    Prerequisite,
    TransitionType,
)
from app.runtime_v2.engine import (
    CapabilityError,
    CapabilityIndex,
    ContractCatalog,
    ContractError,
    GraphCompileError,
    SkillGraphCompiler,
)


def _capability_file(tmp_path: Path, source: dict) -> Path:
    path = tmp_path / "capabilities.yaml"
    path.write_text(yaml.safe_dump(source), encoding="utf-8")
    return path


def _minimal_tree(**root_changes):
    root = {"id": "mission", "aliases": ["mission"], "skills": ["skill.one"]}
    root.update(root_changes)
    return {"schema_version": "2.0", "root": root}


def test_capability_tree_pokrywa_27_skillsow(runtime_v2):
    assert len(runtime_v2.capabilities.paths_by_skill) == 27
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


def test_catalog_oznacza_24_legacy_i_hashuje_trzy_native(runtime_v2):
    native = [
        item.skill_id
        for item in runtime_v2.catalog.contracts.values()
        if item.execution_mode.value == "NATIVE"
    ]
    legacy = [
        item.skill_id
        for item in runtime_v2.catalog.contracts.values()
        if item.execution_mode.value == "LEGACY_DESCRIPTOR"
    ]
    assert native == ["audit.anti-shortcut", "git.source-of-truth", "testing.strategy"]
    assert len(legacy) == 24
    assert all(len(item.contract_hash) == 64 for item in runtime_v2.catalog.contracts.values())
    with pytest.raises(ContractError, match="Nieznany"):
        runtime_v2.catalog["missing.skill"]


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


def test_resolver_usun_conflict_z_rankingu(runtime_v2, mission_context):
    testing = runtime_v2.catalog["testing.strategy"]
    runtime_v2.catalog.contracts["testing.strategy"] = testing.model_copy(
        update={"conflicts": ["audit.anti-shortcut"]}
    )
    result = runtime_v2.resolve("test strategy and anti shortcut audit", mission_context)
    selected = result.selected_starting_skills
    assert not ({"testing.strategy", "audit.anti-shortcut"} <= set(selected))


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
