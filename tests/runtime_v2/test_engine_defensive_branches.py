"""Defensive branches the runtime keeps for states it should never observe.

Each of these guards exists because the alternative is worse than an error:
a git tree with no top level, a porcelain line with no path, an approval with
no engine binding, a state machine asked to make a move it does not define.
They are unreachable in normal operation by design, so they are driven here
directly -- an unguarded fallthrough would otherwise ship untested.
"""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest

from app.registry_compiler import compile_registry, oblicz_checksum_pakietu
from app.runtime_v2.contracts import (
    ApprovalGrant,
    EvidencePromotionRequest,
    ExecutionMode,
    MissionContext,
    MissionResumeCommand,
    MissionState,
    Permission,
    ResumeInputKind,
    SkillResult,
    SkillStatus,
    TransitionIntent,
    TransitionType,
)
from app.runtime_v2.engine import (
    AntiShortcutExecutor,
    CapabilityIndex,
    ContractCatalog,
    EvidenceError,
    EvidenceVerifier,
    ExecutorRegistry,
    RuntimeV2,
    RuntimeV2Error,
    StateTransitionError,
    TestingStrategyExecutor,
    _git_changed_files,
    _git_source_snapshot,
)

# --- git reading -------------------------------------------------------------


def test_a_git_tree_with_no_reportable_top_level_is_refused(monkeypatch, tmp_path: Path):
    import app.runtime_v2.engine as engine

    monkeypatch.setattr(engine, "_git_read", lambda *args, **kwargs: None)
    with pytest.raises(RuntimeV2Error, match="Git top-level is unavailable"):
        _git_source_snapshot(str(tmp_path))


def test_blank_porcelain_lines_are_skipped_rather_than_recorded(monkeypatch, tmp_path: Path):
    import app.runtime_v2.engine as engine

    def _fake_read(cwd, *arguments, allow_missing=False):
        if arguments[:1] == ("status",):
            return "\n   \n M app/main.py\n"
        if arguments[:1] == ("rev-parse",):
            return "a" * 40
        return ""

    monkeypatch.setattr(engine, "_git_read", _fake_read)
    assert _git_changed_files(tmp_path, None) == ["app/main.py"]


# --- resume approval binding -------------------------------------------------


def test_an_approval_without_engine_verification_cannot_become_resume_evidence():
    context = MissionContext(goal="Guard", original_intent="Create a test strategy")
    command = MissionResumeCommand(
        kind=ResumeInputKind.APPROVAL,
        expected_mission_version=1,
        expected_execution_id="execution-1234",
        idempotency_key="idempotency-1234",
        approval=ApprovalGrant(
            approval_id="approval-1",
            skill_id="testing.strategy",
            permission=Permission.YELLOW,
            operation_hash="f" * 64,
            verified_by_engine=False,
            actor_id="operator-1",
        ),
    )
    with pytest.raises(EvidenceError, match="engine-verified identity binding"):
        EvidenceVerifier().record_resume_input(context, command, None)


# --- evidence promotion ------------------------------------------------------


class _PromotingAudit:
    identity = "test:promoting-audit"

    def __init__(self, promotions, status=SkillStatus.PASS) -> None:
        self.promotions = promotions
        self.status = status

    def execute(self, context, contract) -> SkillResult:
        result = AntiShortcutExecutor().execute(context, contract)
        update = {"evidence_promotions": self.promotions}
        if self.status != SkillStatus.PASS:
            update["status"] = self.status
            update["transition_intent"] = TransitionIntent(
                kind=TransitionType.ABORT, reason="fixture failure with promotions"
            )
        return result.model_copy(update=update)


def _runtime_with_audit(audit) -> RuntimeV2:
    executors = ExecutorRegistry()
    executors.register("testing.strategy", TestingStrategyExecutor())
    executors.register("audit.anti-shortcut", audit)
    return RuntimeV2(executors=executors)


def test_only_a_passing_skill_may_request_an_independent_promotion(mission_context):
    audit = _PromotingAudit(
        [EvidencePromotionRequest(source_evidence_id="whatever", verification_method="fixture")],
        status=SkillStatus.FAILED,
    )
    result = _runtime_with_audit(audit).run(mission_context.model_copy(deep=True))
    assert result.state == MissionState.FAILED
    assert result.events[-1].event_type == "RESULT_REJECTED"


def test_a_duplicated_promotion_request_is_rejected(mission_context):
    duplicate = EvidencePromotionRequest(source_evidence_id="same-id", verification_method="fixture")
    result = _runtime_with_audit(_PromotingAudit([duplicate, duplicate])).run(
        mission_context.model_copy(deep=True)
    )
    assert result.state == MissionState.FAILED
    assert result.events[-1].event_type == "RESULT_REJECTED"


def test_a_skill_cannot_promote_evidence_from_outside_its_dependencies(mission_context):
    """The promotion must name evidence the promoting skill actually depends
    on; independent verification of one's own producer is the whole point."""
    runtime = _runtime_with_audit(AntiShortcutExecutor())
    audit_contract = runtime.catalog["audit.anti-shortcut"]
    runtime.catalog.contracts["audit.anti-shortcut"] = audit_contract.model_copy(update={"dependencies": []})
    result = runtime.run(mission_context.model_copy(deep=True))
    assert result.state == MissionState.FAILED
    assert result.events[-1].event_type in {"RESULT_REJECTED", "GRAPH_REJECTED"}


# --- state machine invariant -------------------------------------------------


def test_the_runtime_refuses_a_move_its_state_machine_does_not_define(monkeypatch, mission_context):
    import app.runtime_v2.engine as engine

    narrowed = {state: set() for state in MissionState}
    monkeypatch.setattr(engine, "ALLOWED_STATE_TRANSITIONS", narrowed)
    with pytest.raises(StateTransitionError, match="Niedozwolony stan"):
        RuntimeV2().run(mission_context.model_copy(deep=True))


# --- host action request without a git source --------------------------------


def test_a_host_action_is_still_bound_when_the_source_commit_cannot_be_read(tmp_path: Path):
    """A repository OSA cannot snapshot yields a request with no expected
    source commit -- not a request that silently claims one."""
    plain = tmp_path / "not-a-git-tree"
    plain.mkdir()
    requirement = (
        "Implement the change: add a subtract function to the backend service in server/app.py , "
        "and add a covering check in checks/app_checks.py"
    )
    context = MissionContext(
        goal="Add a subtract function to the backend service",
        original_intent=requirement,
        requirements=[requirement],
        repository=str(plain),
    )
    result = RuntimeV2().run(context, environment="development")
    assert result.state == MissionState.HOST_ACTION_REQUIRED
    assert result.context.pending_host_action.expected_source_commit is None


# --- legacy descriptor fallback ----------------------------------------------


def test_a_package_without_a_v2_contract_falls_back_to_a_legacy_descriptor(tmp_path: Path):
    """The fallback must produce LEGACY_DESCRIPTOR -- which the runtime refuses
    to execute -- rather than a contract that looks native."""
    workspace = tmp_path / "workspace"
    (workspace / "registry").mkdir(parents=True)
    for name in ("skills.registry.yaml", "tools.registry.yaml"):
        shutil.copy(Path("registry") / name, workspace / "registry" / name)
    shutil.copytree(Path("skills"), workspace / "skills")
    package = workspace / "skills" / "testing.strategy"
    (package / "contract.v2.yaml").unlink()
    # The package checksum is part of the manifest, so removing a file means
    # re-stamping it -- otherwise the registry rejects the package before the
    # catalogue ever sees it.
    manifest_path = package / "manifest.yaml"
    manifest_path.write_text(
        re.sub(
            r'(?m)^(checksum_pakietu:\s*)["\']?[0-9a-f]{64}["\']?\s*$',
            rf'\g<1>"{oblicz_checksum_pakietu(package)}"',
            manifest_path.read_text(encoding="utf-8"),
        ),
        encoding="utf-8",
        newline="\n",
    )

    registry = compile_registry(
        directory=workspace / "registry",
        skills_directory=workspace / "skills",
        require_packages=True,
    )
    capabilities = CapabilityIndex.load(Path("registry/capabilities.v2.yaml"), set(registry.skills))
    catalog = ContractCatalog(registry, capabilities, workspace / "skills")
    contract = catalog["testing.strategy"]
    assert contract.execution_mode is ExecutionMode.LEGACY_DESCRIPTOR
    assert contract.skill_id == "testing.strategy"
    assert contract.contract_hash


def test_the_shipped_catalogue_has_no_legacy_descriptor_skills():
    runtime = RuntimeV2()
    modes = {contract.execution_mode for contract in runtime.catalog.contracts.values()}
    assert modes == {ExecutionMode.NATIVE}
    assert len(runtime.catalog.contracts) == 31
    assert all(runtime.executors.get(skill_id) is not None for skill_id in runtime.catalog.contracts)


def test_git_is_available_for_these_tests():
    completed = subprocess.run(["git", "--version"], capture_output=True, text=True, check=False)
    assert completed.returncode == 0
