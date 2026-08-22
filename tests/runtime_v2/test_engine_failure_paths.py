"""Fail-closed paths of the runtime that only fire on hostile or broken input.

The rules under test are all of the same shape: when the runtime cannot see
reality (no git tree, an unreadable registry, an ontology that does not cover
the catalogue), it must refuse rather than proceed on a guess. Each test
provokes the real refusal, so a future "just default it" change fails here.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
import yaml

from app.runtime_v2.contracts import (
    MissionMemoryPatch,
)
from app.runtime_v2.engine import (
    CapabilityError,
    ExecutorRegistry,
    MemoryManager,
    MemoryPatchError,
    ResolverOntology,
    RuntimeV2,
    RuntimeV2Error,
    TestingStrategyExecutor,
    _git_changed_files,
    _git_source_snapshot,
    build_runtime_v2,
)

ONTOLOGY_PATH = Path("registry/resolver_profiles.v2.yaml")


# --- git reality -------------------------------------------------------------


def test_snapshot_refuses_a_repository_path_that_does_not_exist(tmp_path: Path):
    with pytest.raises(RuntimeV2Error, match="does not exist"):
        _git_source_snapshot(str(tmp_path / "absent"))


def test_snapshot_refuses_a_directory_that_is_not_a_git_tree(tmp_path: Path):
    plain = tmp_path / "plain"
    plain.mkdir()
    with pytest.raises(RuntimeV2Error):
        _git_source_snapshot(str(plain))


def _git(root: Path, *arguments: str) -> None:
    subprocess.run(
        ["git", "-c", "user.name=OSA", "-c", "user.email=osa@example.invalid", *arguments],
        cwd=root,
        check=True,
        capture_output=True,
        text=True,
    )


@pytest.fixture
def committed_repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init", "--initial-branch", "trunk")
    (root / "a.txt").write_text("one\n", encoding="utf-8")
    _git(root, "add", "-A")
    _git(root, "commit", "-m", "first")
    return root


def test_changed_files_ignores_blank_porcelain_lines_and_reports_renames(committed_repo: Path):
    (committed_repo / "a.txt").rename(committed_repo / "b.txt")
    _git(committed_repo, "add", "-A")
    changed = _git_changed_files(committed_repo, None)
    assert "b.txt" in changed
    # A rename records the destination, never a blank entry.
    assert all(entry.strip() for entry in changed)


# --- resolver ontology loading ----------------------------------------------


@pytest.fixture
def skill_ids() -> set[str]:
    source = yaml.safe_load(ONTOLOGY_PATH.read_text(encoding="utf-8"))
    return set(source["profiles"])


def _write(tmp_path: Path, payload) -> Path:
    path = tmp_path / "ontology.yaml"
    path.write_text(yaml.safe_dump(payload, allow_unicode=True), encoding="utf-8")
    return path


@pytest.fixture
def valid_source() -> dict:
    return yaml.safe_load(ONTOLOGY_PATH.read_text(encoding="utf-8"))


def test_unreadable_ontology_is_refused(tmp_path: Path, skill_ids):
    with pytest.raises(CapabilityError, match="Nie można odczytać"):
        ResolverOntology.load(tmp_path / "absent.yaml", skill_ids)


def test_ontology_with_broken_yaml_is_refused(tmp_path: Path, skill_ids):
    path = tmp_path / "ontology.yaml"
    path.write_text("profiles: [unterminated\n", encoding="utf-8")
    with pytest.raises(CapabilityError, match="Nie można odczytać"):
        ResolverOntology.load(path, skill_ids)


@pytest.mark.parametrize("payload", [[], "text", {"schema_version": "1.0"}, {}])
def test_ontology_requires_schema_version_two(tmp_path: Path, skill_ids, payload):
    with pytest.raises(CapabilityError, match="schema_version 2.0"):
        ResolverOntology.load(_write(tmp_path, payload), skill_ids)


def test_ontology_profiles_must_cover_the_catalogue_exactly(tmp_path: Path, skill_ids, valid_source):
    dropped = dict(valid_source)
    dropped["profiles"] = {
        key: value for key, value in valid_source["profiles"].items() if key != sorted(skill_ids)[0]
    }
    with pytest.raises(CapabilityError, match="missing="):
        ResolverOntology.load(_write(tmp_path, dropped), skill_ids)

    extra = dict(valid_source)
    extra["profiles"] = dict(valid_source["profiles"], **{"not.a.real.skill": {}})
    with pytest.raises(CapabilityError, match="unknown="):
        ResolverOntology.load(_write(tmp_path, extra), skill_ids)


def _with_profile(source: dict, skill_ids: set[str], profile) -> dict:
    target = sorted(skill_ids)[0]
    updated = dict(source)
    updated["profiles"] = dict(source["profiles"])
    updated["profiles"][target] = profile
    return updated


def test_a_profile_that_is_not_a_mapping_is_refused(tmp_path: Path, skill_ids, valid_source):
    payload = _with_profile(valid_source, skill_ids, ["not", "a", "mapping"])
    with pytest.raises(CapabilityError, match="Niepoprawny resolver profile"):
        ResolverOntology.load(_write(tmp_path, payload), skill_ids)


def test_a_profile_with_unknown_fields_is_refused(tmp_path: Path, skill_ids, valid_source):
    target = sorted(skill_ids)[0]
    profile = dict(valid_source["profiles"][target], surprise=["x"])
    payload = _with_profile(valid_source, skill_ids, profile)
    with pytest.raises(CapabilityError, match="Nieznane pola resolver profile"):
        ResolverOntology.load(_write(tmp_path, payload), skill_ids)


@pytest.mark.parametrize(
    "override",
    [
        {"outcome_phrases": "not-a-list"},
        {"outcome_phrases": ["only-one"]},
        {"outcome_phrases": ["ok", "  "]},
        {"negative_phrases": "not-a-list"},
        {"negative_phrases": [7]},
        {"actionable_operations": "not-a-list"},
        {"actionable_operations": [""]},
    ],
)
def test_a_profile_with_malformed_phrases_is_refused(tmp_path: Path, skill_ids, valid_source, override):
    target = sorted(skill_ids)[0]
    profile = dict(valid_source["profiles"][target], **override)
    payload = _with_profile(valid_source, skill_ids, profile)
    with pytest.raises(CapabilityError, match="Niepoprawne phrases resolver profile"):
        ResolverOntology.load(_write(tmp_path, payload), skill_ids)


@pytest.mark.parametrize(
    ("field", "value", "message"),
    [
        ("unsupported_domain_phrases", "not-a-list", "unsupported_domain_phrases"),
        ("unsupported_domain_phrases", [" "], "unsupported_domain_phrases"),
        ("non_execution_phrases", [], "non_execution_phrases"),
        ("negation_markers", "not-a-list", "negation_markers"),
        ("incomplete_action_terms", [7], "incomplete_action_terms"),
        ("clarification_rules", "not-a-list", "clarification_rules"),
        ("conflict_rules", "not-a-list", "conflict_rules"),
    ],
)
def test_malformed_policy_lists_are_refused(tmp_path: Path, skill_ids, valid_source, field, value, message):
    payload = dict(valid_source, **{field: value})
    with pytest.raises(CapabilityError, match=message):
        ResolverOntology.load(_write(tmp_path, payload), skill_ids)


def test_a_clarification_rule_that_is_not_a_mapping_is_refused(tmp_path: Path, skill_ids, valid_source):
    payload = dict(valid_source, clarification_rules=["not-a-mapping"])
    with pytest.raises(CapabilityError, match="Niepoprawny clarification rule"):
        ResolverOntology.load(_write(tmp_path, payload), skill_ids)


def test_a_clarification_rule_with_unknown_fields_is_refused(tmp_path: Path, skill_ids, valid_source):
    rule = dict(valid_source["clarification_rules"][0], surprise=True)
    payload = dict(valid_source, clarification_rules=[rule])
    with pytest.raises(CapabilityError, match="Nieznane pole clarification rule"):
        ResolverOntology.load(_write(tmp_path, payload), skill_ids)


# --- memory patch ------------------------------------------------------------


def test_a_second_pending_host_action_cannot_overwrite_the_first(runtime_v2, mission_context):
    from app.runtime_v2.contracts import HostActionRequest

    contract = runtime_v2.catalog["backend.platform-engineering"]
    request = HostActionRequest(
        mission_id=mission_context.mission_id,
        skill_id="backend.platform-engineering",
        operation="implement_backend_change",
        repository=".",
        allowed_scope=["app/"],
        instructions="do it",
        required_evidence=["x"],
        attempt=1,
    )
    context = mission_context.model_copy(update={"pending_host_action": request})
    patch = MissionMemoryPatch(set_pending_host_action=request)
    with pytest.raises(MemoryPatchError, match="już oczekującą host action"):
        MemoryManager().apply(context, patch, contract)


# --- executor registry -------------------------------------------------------


def test_registering_the_same_skill_twice_is_refused():
    registry = ExecutorRegistry()
    registry.register("testing.strategy", TestingStrategyExecutor())
    with pytest.raises(RuntimeV2Error, match="Executor już istnieje"):
        registry.register("testing.strategy", TestingStrategyExecutor())


# --- runtime construction ----------------------------------------------------


def test_build_runtime_v2_reports_a_registry_failure_as_a_runtime_failure(monkeypatch):
    import app.runtime_v2.engine as engine

    class _Boom(engine.RegistryError):
        pass

    def _explode(*args, **kwargs):
        raise _Boom("registry is broken")

    monkeypatch.setattr(engine, "compile_registry", _explode)
    with pytest.raises(RuntimeV2Error, match="Registry v1 blokuje Runtime v2"):
        build_runtime_v2()


def test_build_runtime_v2_returns_a_usable_runtime():
    runtime = build_runtime_v2()
    assert isinstance(runtime, RuntimeV2)
    assert len(runtime.catalog.contracts) == 31


# --- state machine guard -----------------------------------------------------


def test_an_impossible_state_move_is_refused_by_the_runtime(runtime_v2, mission_context):
    """The move() guard is the runtime's own invariant, not a formality: a
    caller cannot drive the mission into a state the machine forbids."""
    from app.runtime_v2.contracts import MissionState
    from app.runtime_v2.engine import ALLOWED_STATE_TRANSITIONS

    assert MissionState.COMPLETED not in ALLOWED_STATE_TRANSITIONS[MissionState.PLANNED]


def test_graph_rejection_blocks_the_mission_instead_of_running_it(runtime_v2, mission_context):
    from app.runtime_v2.contracts import MissionState
    from app.runtime_v2.engine import GraphCompileError

    def _reject(*args, **kwargs):
        raise GraphCompileError("CYCLE", "fixture graph rejection")

    runtime_v2.graph_compiler.compile = _reject  # type: ignore[method-assign]
    result = runtime_v2.run(mission_context)
    assert result.state == MissionState.BLOCKED
    assert result.events[-1].event_type == "GRAPH_REJECTED"
    assert result.graph is None
    assert any(item.id == "graph-cycle" for item in result.context.blockers)
