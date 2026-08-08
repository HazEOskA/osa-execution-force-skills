from __future__ import annotations

import hashlib
import json
import subprocess
from pathlib import Path

import pytest

from app.runtime_v2.contracts import (
    ApprovalGrant,
    EvidenceSubmission,
    MissionContext,
    MissionMemoryPatch,
    MissionState,
    Permission,
    SkillResult,
    SkillStatus,
    TransitionIntent,
    TransitionType,
)
from app.runtime_v2.engine import ExecutorRegistry, RuntimeV2


@pytest.fixture
def source_repository(tmp_path: Path) -> tuple[Path, str, str]:
    repository = tmp_path / "heterogeneous-git-source"
    repository.mkdir()
    subprocess.run(
        ["git", "init", "--initial-branch", "behavioral-proof"],
        cwd=repository,
        check=True,
        capture_output=True,
        text=True,
    )
    (repository / "tracked.txt").write_text("observable source state\n", encoding="utf-8")
    subprocess.run(["git", "add", "tracked.txt"], cwd=repository, check=True)
    subprocess.run(
        [
            "git",
            "-c",
            "user.name=OSA Tests",
            "-c",
            "user.email=osa-tests@example.invalid",
            "commit",
            "-m",
            "source fixture",
        ],
        cwd=repository,
        check=True,
        capture_output=True,
        text=True,
    )
    commit_sha = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=repository, text=True).strip()
    return repository, "behavioral-proof", commit_sha


def _context(source_repository: tuple[Path, str, str]) -> MissionContext:
    repository, branch, commit_sha = source_repository
    return MissionContext(
        goal="Mechanically bind work to the exact repository state",
        original_intent="Confirm exact repository branch and HEAD using a source preflight",
        requirements=["return a replayable Git source snapshot"],
        repository=str(repository),
        branch=branch,
        commit_sha=commit_sha,
    )


def _approved(context: MissionContext) -> MissionContext:
    updated = context.model_copy(deep=True)
    updated.approvals.append(
        ApprovalGrant(
            approval_id="approval-git-source",
            skill_id="git.source-of-truth",
            permission=Permission.YELLOW,
            operation_hash="a" * 64,
            verified_by_engine=True,
            actor_id="osa",
        )
    )
    return updated


def _git_state(repository: Path) -> tuple[str, str]:
    head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=repository, text=True).strip()
    status = subprocess.check_output(["git", "status", "--porcelain=v1"], cwd=repository, text=True)
    return head, status


def test_git_source_truth_is_third_heterogeneous_native_vertical_slice(
    source_repository: tuple[Path, str, str],
):
    runtime = RuntimeV2()
    context = _context(source_repository)
    resolution = runtime.resolve(context.original_intent, context)
    assert resolution.abstain is False
    assert resolution.selected_starting_skills == ["git.source-of-truth"]
    assert resolution.capability_paths == ["mission.source.git"]
    assert resolution.effective_permission == Permission.YELLOW
    assert "repository.write" not in runtime.catalog["git.source-of-truth"].allowed_tools
    graph = runtime.graph_compiler.compile(resolution.selected_starting_skills, context)
    assert graph.topological_order == ["git.source-of-truth"]
    assert graph.edges == []

    waiting = runtime.run(context.model_copy(deep=True))
    assert waiting.state == MissionState.WAITING_FOR_APPROVAL
    assert not any(item.event_type == "SKILL_STARTED" for item in waiting.events)

    repository = source_repository[0]
    before = _git_state(repository)
    completed = runtime.run(_approved(context))
    after = _git_state(repository)
    assert completed.state == MissionState.COMPLETED
    assert before == after
    assert completed.context.completed_skills == ["git.source-of-truth"]
    snapshot = completed.context.known_facts["git.source-of-truth.snapshot"]
    assert isinstance(snapshot, dict)
    assert snapshot["top_level"] == str(repository.resolve())
    assert snapshot["branch"] == source_repository[1]
    assert snapshot["head_sha"] == source_repository[2]
    evidence = next(
        item for item in completed.evidence if item.check_id == "git.source-of-truth.snapshot-verified"
    )
    assert evidence.authority.value == "MECHANICALLY_VERIFIED"
    assert evidence.verification_method.startswith("builtin_postcondition")
    assert completed.completion_checks == {
        "git.source-of-truth:git.source-of-truth.snapshot-verified": True,
        "mission:no_open_questions": True,
        "mission:no_blockers": True,
    }


class GenericSuccessExecutor:
    identity = "test:generic-success"

    def execute(self, _context, _contract):
        return SkillResult(
            status=SkillStatus.PASS,
            outputs={"source_snapshot": {"success": True}},
            memory_patch=MissionMemoryPatch(),
            transition_intent=TransitionIntent(
                kind=TransitionType.COMPLETE,
                reason="generic success without observable verification",
            ),
        )


class ForgedGitSnapshotExecutor:
    identity = "test:forged-git-snapshot"

    def execute(self, context, contract):
        repository = Path(context["repository"]).resolve()
        outputs = {
            "source_snapshot": {
                "requested_path": str(repository),
                "top_level": str(repository),
                "branch": context["branch"],
                "head_sha": "0" * 40,
                "status_short": [],
                "origin": None,
            }
        }
        artifact_sha = hashlib.sha256(
            json.dumps(
                outputs,
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
            ).encode()
        ).hexdigest()
        assertion = contract.evidence_requirements[0].exact_assertion
        return SkillResult(
            status=SkillStatus.PASS,
            outputs=outputs,
            evidence=[
                EvidenceSubmission(
                    check_id="git.source-of-truth.snapshot-verified",
                    exact_assertion=assertion,
                    artifact="inline://outputs",
                    artifact_sha256=artifact_sha,
                    command="generic success",
                    cwd=str(repository),
                    exit_code=0,
                )
            ],
            transition_intent=TransitionIntent(
                kind=TransitionType.COMPLETE,
                reason="forged snapshot claims completion",
            ),
        )


@pytest.mark.parametrize("executor", [GenericSuccessExecutor(), ForgedGitSnapshotExecutor()])
def test_git_source_truth_rejects_generic_or_forged_success(
    source_repository: tuple[Path, str, str],
    executor,
):
    executors = ExecutorRegistry()
    executors.register("git.source-of-truth", executor)
    runtime = RuntimeV2(executors=executors)
    result = runtime.run(_approved(_context(source_repository)))
    assert result.state == MissionState.FAILED
    assert result.events[-1].event_type == "RESULT_REJECTED"
    assert result.context.completed_skills == []
    assert "git.source-of-truth.snapshot" not in result.context.known_facts


def test_git_source_truth_stops_on_locked_sha_drift(
    source_repository: tuple[Path, str, str],
):
    runtime = RuntimeV2()
    context = _approved(_context(source_repository))
    context.commit_sha = "f" * 40
    result = runtime.run(context)
    assert result.state == MissionState.FAILED
    assert result.events[-1].event_type == "MISSION_ABORTED"
    assert result.context.failed_skills == ["git.source-of-truth"]
    assert [item.id for item in result.context.blockers] == ["git-source-drift"]
    assert result.evidence == []
