"""Focused tests for the legacy.codebase-cartography native migration.

This is the batch's one Pattern-A (real, read-only Git execution) skill,
mirroring git.source-of-truth's independent-replay discipline: every
observation in codebase_map is a literal Git command result, never an
inferred or guessed claim.
"""

from __future__ import annotations

import hashlib
import json
import subprocess
from pathlib import Path

import pytest

from app.runtime_v2.contracts import (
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
    LegacyCodebaseCartographyExecutor,
    MemoryManager,
    MemoryPatchError,
    RuntimeV2,
)


def _output_sha(outputs) -> str:
    encoded = json.dumps(
        outputs,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode()
    return hashlib.sha256(encoded).hexdigest()


CARTOGRAPHY_TASK = "Map the unfamiliar monolith entry points before we touch anything."


@pytest.fixture
def source_repository(tmp_path: Path) -> tuple[Path, str, str]:
    repository = tmp_path / "cartography-source"
    repository.mkdir()
    subprocess.run(
        ["git", "init", "--initial-branch", "cartography-proof"],
        cwd=repository,
        check=True,
        capture_output=True,
        text=True,
    )
    (repository / "module_a").mkdir()
    (repository / "module_a" / "core.py").write_text("tracked module\n", encoding="utf-8")
    (repository / "README.md").write_text("root readme\n", encoding="utf-8")
    subprocess.run(["git", "add", "-A"], cwd=repository, check=True)
    subprocess.run(
        [
            "git",
            "-c",
            "user.name=OSA Tests",
            "-c",
            "user.email=osa-tests@example.invalid",
            "commit",
            "-m",
            "cartography fixture",
        ],
        cwd=repository,
        check=True,
        capture_output=True,
        text=True,
    )
    commit_sha = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=repository, text=True).strip()
    return repository, "cartography-proof", commit_sha


def _context(
    source_repository: tuple[Path, str, str],
    requirements: list[str] | None = None,
) -> MissionContext:
    repository, branch, commit_sha = source_repository
    return MissionContext(
        goal="Understand codebase",
        original_intent=CARTOGRAPHY_TASK,
        repository=str(repository),
        branch=branch,
        commit_sha=commit_sha,
        requirements=requirements or [],
    )


def _runtime_with_cartography(executor) -> RuntimeV2:
    executors = ExecutorRegistry()
    executors.register("legacy.codebase-cartography", executor)
    return RuntimeV2(executors=executors)


# A. valid task with a real path-hint match -----------------------------------


def test_valid_task_maps_real_git_output_and_matches_path_hint(source_repository):
    runtime = RuntimeV2()
    context = _context(
        source_repository, requirements=["map the module_a/core.py file for hidden side effects"]
    )
    result = runtime.run(context)
    assert result.state == MissionState.COMPLETED
    codebase_map = result.context.known_facts["legacy.codebase-cartography.map"]
    assert codebase_map["branch"] == source_repository[1]
    assert codebase_map["head_sha"] == source_repository[2]
    assert codebase_map["tracked_file_count"] == 2
    area = codebase_map["requested_areas"][0]
    assert area["path_hints"] == ["module_a/core.py"]
    assert area["matches_by_hint"]["module_a/core.py"] == ["module_a/core.py"]


def test_requirement_without_path_hint_reports_empty_matches_not_a_guess(source_repository):
    runtime = RuntimeV2()
    context = _context(source_repository, requirements=["understand the payment logic"])
    result = runtime.run(context)
    assert result.state == MissionState.COMPLETED
    codebase_map = result.context.known_facts["legacy.codebase-cartography.map"]
    area = codebase_map["requested_areas"][0]
    assert area["path_hints"] == []
    assert area["matches_by_hint"] == {}


# B. missing requirements/context (repository) ----------------------------------


def test_missing_repository_asks_user_instead_of_guessing():
    runtime = RuntimeV2()
    context = MissionContext(goal="Understand codebase", original_intent=CARTOGRAPHY_TASK)
    result = runtime.run(context)
    assert result.state == MissionState.WAITING_FOR_USER
    assert result.context.open_questions[0].id == "cartography-repository-path"


# C. "ambiguous target" analogue: nonexistent repository path -------------------


def test_nonexistent_repository_path_aborts_without_fabricating_a_map(tmp_path):
    runtime = RuntimeV2()
    context = MissionContext(
        goal="Understand codebase",
        original_intent=CARTOGRAPHY_TASK,
        repository=str(tmp_path / "does-not-exist"),
    )
    result = runtime.run(context)
    assert result.state == MissionState.FAILED
    assert result.context.blockers[0].id == "cartography-repository-unavailable"


# D. "unsupported/destructive" analogue for a read-only skill: source drift -----


def test_branch_drift_aborts_without_modification(source_repository):
    runtime = RuntimeV2()
    context = _context(source_repository, requirements=["map it"])
    context.branch = "not-the-real-branch"
    result = runtime.run(context)
    assert result.state == MissionState.FAILED
    assert result.context.blockers[0].id == "cartography-source-drift"
    assert "branch" in result.context.blockers[0].reason


def test_commit_sha_drift_aborts_without_modification(source_repository):
    runtime = RuntimeV2()
    context = _context(source_repository, requirements=["map it"])
    context.commit_sha = "f" * 40
    result = runtime.run(context)
    assert result.state == MissionState.FAILED
    assert result.context.blockers[0].id == "cartography-source-drift"
    assert "commit_sha" in result.context.blockers[0].reason


# E. evidence failure ------------------------------------------------------------


def test_engine_rejects_tampered_evidence_assertion(source_repository):
    class BadEvidenceExecutor:
        identity = "test:cartography-bad-evidence"

        def execute(self, context, contract):
            result = LegacyCodebaseCartographyExecutor().execute(context, contract)
            tampered = result.evidence[0].model_copy(update={"exact_assertion": "fabricated assertion"})
            return result.model_copy(update={"evidence": [tampered]})

    runtime = _runtime_with_cartography(BadEvidenceExecutor())
    result = runtime.run(_context(source_repository, requirements=["map it"]))
    assert result.state == MissionState.FAILED
    assert result.events[-1].event_type == "RESULT_REJECTED"


def test_tampered_output_fails_the_independent_replay(source_repository):
    class FabricatingExecutor:
        identity = "test:cartography-fabricating"

        def execute(self, context, contract):
            result = LegacyCodebaseCartographyExecutor().execute(context, contract)
            fabricated_map = dict(result.outputs["codebase_map"])
            fabricated_map["tracked_file_count"] = 999
            outputs = {"codebase_map": fabricated_map}
            evidence = result.evidence[0].model_copy(update={"artifact_sha256": _output_sha(outputs)})
            return result.model_copy(update={"outputs": outputs, "evidence": [evidence]})

    runtime = _runtime_with_cartography(FabricatingExecutor())
    result = runtime.run(_context(source_repository, requirements=["map it"]))
    # ARTIFACT_PRESENT is reachable (inline sha matches the tampered payload),
    # but MECHANICALLY_VERIFIED requires the independent replay to match --
    # a fabricated tracked_file_count can never replay identically, so the
    # completion criterion (which requires MECHANICALLY_VERIFIED) must fail.
    assert result.state != MissionState.COMPLETED
    assert result.completion_checks.get(
        "legacy.codebase-cartography:legacy.codebase-cartography.complete"
    ) in (
        False,
        None,
    )


# F. memory patch correctness -----------------------------------------------------


def test_memory_manager_rejects_patch_paths_outside_contract(source_repository):
    manager = MemoryManager()
    context = _context(source_repository, requirements=["map it"])
    contract = RuntimeV2().catalog["legacy.codebase-cartography"]
    disallowed = MissionMemoryPatch(add_constraints=["not allowed for this skill"])
    try:
        manager.apply(context, disallowed, contract)
    except MemoryPatchError as exc:
        assert "add_constraints" in str(exc)
    else:
        raise AssertionError("expected MemoryPatchError for a disallowed patch path")


def test_memory_manager_accepts_declared_patch_paths(source_repository):
    manager = MemoryManager()
    context = _context(source_repository, requirements=["map it"])
    contract = RuntimeV2().catalog["legacy.codebase-cartography"]
    allowed = MissionMemoryPatch(
        add_decisions=["Mapa repozytorium potwierdzona read-only replayem Git."],
        merge_known_facts={"legacy.codebase-cartography.map": {"ok": True}},
    )
    updated = manager.apply(context, allowed, contract)
    assert updated.decisions == allowed.add_decisions
    assert updated.known_facts["legacy.codebase-cartography.map"] == {"ok": True}


# G. transition correctness --------------------------------------------------------


def test_transitions_match_outcome_kind(source_repository):
    runtime = RuntimeV2()
    completed = runtime.run(_context(source_repository, requirements=["map it"]))
    assert completed.transitions[-1].kind == TransitionType.COMPLETE

    asked = runtime.run(MissionContext(goal="Understand codebase", original_intent=CARTOGRAPHY_TASK))
    assert asked.transitions[0].kind == TransitionType.ASK_USER

    drifted = runtime.run(
        _context(source_repository, requirements=["map it"]).model_copy(
            update={"branch": "not-the-real-branch"}
        )
    )
    assert drifted.transitions[-1].kind == TransitionType.ABORT


# H. permission behavior ------------------------------------------------------------


def test_green_permission_runs_without_approval_gate(source_repository):
    runtime = RuntimeV2()
    contract = runtime.catalog["legacy.codebase-cartography"]
    assert contract.permission == Permission.GREEN
    result = runtime.run(_context(source_repository, requirements=["map it"]))
    assert not any(event.event_type == "PERMISSION_GATE" for event in result.events)
    assert result.state == MissionState.COMPLETED


# I. executor exception / fail-closed boundary -------------------------------------------


def test_executor_exception_is_fail_closed(source_repository):
    class RaisingExecutor:
        identity = "test:cartography-raising"

        def execute(self, context, contract):
            raise RuntimeError("controlled failure")

    runtime = _runtime_with_cartography(RaisingExecutor())
    result = runtime.run(_context(source_repository, requirements=["map it"]))
    assert result.state == MissionState.FAILED
    assert result.events[-1].event_type == "EXECUTOR_EXCEPTION"


# J. no false PASS -----------------------------------------------------------------------


def test_pass_evidence_is_mechanically_verified_not_self_claimed_independent(source_repository):
    runtime = RuntimeV2()
    result = runtime.run(_context(source_repository, requirements=["map it"]))
    assert len(result.evidence) == 1
    verified = result.evidence[0]
    assert verified.authority == EvidenceAuthority.MECHANICALLY_VERIFIED
    assert verified.authority != EvidenceAuthority.INDEPENDENTLY_VERIFIED
    assert verified.executor_identity == "osa-native:legacy.codebase-cartography:v2"


def test_executor_never_claims_independently_verified_authority(source_repository):
    executor = LegacyCodebaseCartographyExecutor()
    contract = RuntimeV2().catalog["legacy.codebase-cartography"]
    repository, branch, commit_sha = source_repository
    result = executor.execute(
        {
            "goal": "Understand codebase",
            "original_intent": CARTOGRAPHY_TASK,
            "repository": str(repository),
            "branch": branch,
            "commit_sha": commit_sha,
            "requirements": ["map it"],
        },
        contract,
    )
    assert result.status == SkillStatus.PASS
    assert result.evidence[0].claimed_authority == EvidenceAuthority.CLAIMED


# K. integration through RuntimeV2.run() -------------------------------------------------


def test_full_run_completion_checks_and_evidence_chain(source_repository):
    runtime = RuntimeV2()
    result = runtime.run(_context(source_repository, requirements=["map it"]))
    assert result.completion_checks == {
        "legacy.codebase-cartography:legacy.codebase-cartography.complete": True,
        "mission:no_open_questions": True,
        "mission:no_blockers": True,
    }
    assert result.context.completed_skills == ["legacy.codebase-cartography"]


# L. resolver -> DAG -> executor -> evidence -> final state -----------------------------------


def test_natural_language_resolves_through_full_pipeline_to_completed(source_repository):
    runtime = RuntimeV2()
    context = _context(source_repository, requirements=["map the module_a directory"])
    resolution = runtime.resolve(CARTOGRAPHY_TASK, context)
    assert resolution.selected_starting_skills == ["legacy.codebase-cartography"]

    result = runtime.run(context)
    assert result.resolution.selected_starting_skills == ["legacy.codebase-cartography"]
    assert result.graph is not None
    assert result.graph.topological_order == ["legacy.codebase-cartography"]
    assert result.state == MissionState.COMPLETED
    assert result.evidence[0].check_id == "legacy.codebase-cartography.complete"


# Fail-closed semantics must not weaken for skills that stayed LEGACY_DESCRIPTOR.


def test_a_still_legacy_skill_remains_executor_missing_after_this_migration():
    runtime = RuntimeV2()
    contract = runtime.catalog["systems.architecture"]
    assert contract.execution_mode == ExecutionMode.LEGACY_DESCRIPTOR
    context = MissionContext(
        goal="Design system",
        original_intent="Define the component responsibility boundaries for this system.",
    )
    result = runtime.run(context)
    assert result.state == MissionState.BLOCKED
    assert result.context.blockers[0].id == "executor-systems.architecture"
    assert result.events[-1].event_type == "EXECUTOR_MISSING"


def test_result_type_is_the_real_skill_result_not_a_placeholder(source_repository):
    executor = LegacyCodebaseCartographyExecutor()
    contract = RuntimeV2().catalog["legacy.codebase-cartography"]
    repository, branch, commit_sha = source_repository
    result = executor.execute(
        {
            "goal": "Understand codebase",
            "original_intent": CARTOGRAPHY_TASK,
            "repository": str(repository),
            "branch": branch,
            "commit_sha": commit_sha,
            "requirements": ["map it"],
        },
        contract,
    )
    assert isinstance(result, SkillResult)
    assert result.status == SkillStatus.PASS
