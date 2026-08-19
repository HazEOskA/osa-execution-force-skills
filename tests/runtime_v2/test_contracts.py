from __future__ import annotations

import io
import zipfile

import pytest
from pydantic import ValidationError

from app.registry_compiler import zbuduj_pakiet
from app.runtime_v2.contracts import (
    ApprovalGrant,
    ArtifactRef,
    EvidenceSubmission,
    MissionContext,
    MissionMemoryPatch,
    MissionResumeCommand,
    Permission,
    ResumeInputKind,
    RollbackExecutionReceipt,
    RollbackRequest,
    SkillContractV2,
    SkillResult,
    SkillStatus,
    TokenUsage,
    TransitionIntent,
    TransitionType,
    TriggerRule,
    UserResponseInput,
)


def test_trigger_token_usage_i_memory_patch_sa_rygorystyczne():
    with pytest.raises(ValidationError, match="matcher"):
        TriggerRule(id="empty")
    usage = TokenUsage(prompt_tokens=3, completion_tokens=4)
    assert usage.total_tokens == 7
    with pytest.raises(ValidationError, match="total_tokens"):
        TokenUsage(prompt_tokens=3, completion_tokens=4, total_tokens=8)
    patch = MissionMemoryPatch(add_decisions=["locked"], merge_known_facts={"key": "value"})
    assert patch.changed_paths() == {"add_decisions", "merge_known_facts"}


def test_modele_odrzucaja_bledne_hash_commit_i_blocked_bez_powodu():
    with pytest.raises(ValidationError, match="sha256"):
        ArtifactRef(uri="file://x", sha256="bad")
    with pytest.raises(ValidationError, match="commit_sha"):
        MissionContext(goal="goal", original_intent="intent", commit_sha="short")
    with pytest.raises(ValidationError, match="BLOCKED"):
        SkillResult(
            status=SkillStatus.BLOCKED,
            transition_intent=TransitionIntent(kind=TransitionType.ABORT, reason="stop"),
        )
    with pytest.raises(ValidationError, match="artifact_sha256"):
        EvidenceSubmission(
            check_id="check.bad",
            exact_assertion="assertion",
            artifact_sha256="z" * 64,
        )


def test_skill_contract_waliduje_id_wersje_hash_i_duplikaty(runtime_v2):
    source = runtime_v2.catalog["testing.strategy"].model_dump(mode="json")
    for key, value, match in (
        ("skill_id", "BAD ID", "ID skilla"),
        ("version", "one", "SemVer"),
        ("contract_hash", "bad", "contract_hash"),
    ):
        invalid = source | {key: value}
        with pytest.raises(ValidationError, match=match):
            SkillContractV2.model_validate(invalid)
    duplicate = source | {"capabilities": ["mission.quality.testing"] * 2}
    with pytest.raises(ValidationError, match="duplikatów"):
        SkillContractV2.model_validate(duplicate)


def test_model_extra_forbid_i_transition_approval_blocked():
    with pytest.raises(ValidationError, match="extra_forbidden"):
        MissionMemoryPatch.model_validate({"goal": "nie wolno"})
    result = SkillResult(
        status=SkillStatus.BLOCKED,
        transition_intent=TransitionIntent(
            kind=TransitionType.REQUIRE_APPROVAL,
            reason="Permission gate",
        ),
    )
    assert result.status == SkillStatus.BLOCKED


def test_rollback_receipt_wymaga_operacji_pelnego_dowodu_i_niezaleznego_verifiera():
    binding = {
        "rollback_id": "rollback-fixture",
        "idempotency_key": "rollback-fixture-key",
        "target_identity": "fixture:target",
        "pre_state": {"value": "before"},
        "operation": "fixture rollback",
        "post_state": {"value": "after"},
        "request_fingerprint": "e" * 64,
    }
    with pytest.raises(ValidationError, match="bez wykonania"):
        RollbackExecutionReceipt(
            **binding,
            execution_performed=False,
            postcondition_verified=True,
            executor_identity="executor",
            failure_reason="not performed",
        )
    with pytest.raises(ValidationError, match="command"):
        RollbackExecutionReceipt(
            **binding,
            execution_performed=True,
            postcondition_verified=False,
            executor_identity="executor",
            failure_reason="missing execution fields",
            partial_failure=True,
        )
    with pytest.raises(ValidationError, match="niezależny"):
        RollbackExecutionReceipt(
            **binding,
            execution_performed=True,
            postcondition_verified=True,
            executor_identity="same-identity",
            verifier_identity="same-identity",
            verification_method="mechanical postcondition",
            exact_assertion="postcondition holds",
            artifact="fixture://receipt",
            artifact_sha256="f" * 64,
            command="rollback fixture",
            cwd="/fixture",
            exit_code=0,
        )


def test_rollback_i_resume_contracty_odrzucaja_niejednoznaczne_semantyki():
    with pytest.raises(ValidationError, match="expected_pre_state_sha256"):
        RollbackRequest(
            rollback_type="TEST",
            target={},
            reason="invalid pre-state hash",
            expected_pre_state_sha256="bad",
        )
    binding = {
        "rollback_id": "rollback-contract-edge",
        "idempotency_key": "rollback-contract-edge-key",
        "target_identity": "fixture:edge",
        "pre_state": {"value": "before"},
        "operation": "edge rollback",
        "post_state": {"value": "after"},
        "request_fingerprint": "d" * 64,
        "executor_identity": "executor:edge",
    }
    with pytest.raises(ValidationError, match="rollback hash"):
        RollbackExecutionReceipt(
            **(binding | {"request_fingerprint": "bad"}),
            execution_performed=False,
            postcondition_verified=False,
            failure_reason="invalid hash",
        )
    with pytest.raises(ValidationError, match="replayed"):
        RollbackExecutionReceipt(
            **binding,
            execution_performed=True,
            postcondition_verified=False,
            partial_failure=True,
            replayed=True,
            command="rollback",
            cwd="/fixture",
            exit_code=1,
            failure_reason="replayed mutation",
        )
    with pytest.raises(ValidationError, match="partial_failure"):
        RollbackExecutionReceipt(
            **binding,
            execution_performed=False,
            postcondition_verified=False,
            partial_failure=True,
            failure_reason="no operation",
        )
    with pytest.raises(ValidationError, match="musi oznaczyć partial_failure"):
        RollbackExecutionReceipt(
            **binding,
            execution_performed=True,
            postcondition_verified=False,
            command="rollback",
            cwd="/fixture",
            exit_code=1,
            failure_reason="unverified",
        )
    with pytest.raises(ValidationError, match="pełnego evidence"):
        RollbackExecutionReceipt(
            **binding,
            execution_performed=True,
            postcondition_verified=True,
            command="rollback",
            cwd="/fixture",
            exit_code=0,
        )
    with pytest.raises(ValidationError, match="exit_code=0"):
        RollbackExecutionReceipt(
            **binding,
            execution_performed=True,
            postcondition_verified=True,
            verifier_identity="verifier:edge",
            verification_method="checksum replay",
            exact_assertion="fixture restored",
            artifact="fixture://edge",
            artifact_sha256="a" * 64,
            command="rollback",
            cwd="/fixture",
            exit_code=1,
        )
    with pytest.raises(ValidationError, match="failure_reason"):
        RollbackExecutionReceipt(
            **binding,
            execution_performed=False,
            postcondition_verified=False,
        )

    user_input = UserResponseInput(actor_id="osa", answers={"question": "answer"})
    approval = ApprovalGrant(
        approval_id="approval-edge",
        skill_id="git.source-of-truth",
        permission=Permission.YELLOW,
        operation_hash="a" * 64,
        verified_by_engine=True,
        actor_id="osa",
    )
    common = {
        "expected_mission_version": 1,
        "expected_execution_id": "execution-edge",
        "idempotency_key": "resume-contract-edge",
    }
    with pytest.raises(ValidationError, match="USER_RESPONSE"):
        MissionResumeCommand(kind=ResumeInputKind.USER_RESPONSE, approval=approval, **common)
    with pytest.raises(ValidationError, match="APPROVAL"):
        MissionResumeCommand(kind=ResumeInputKind.APPROVAL, user_response=user_input, **common)


def test_native_package_zawiera_skill_manifest_i_wykonywalny_contract_v2():
    package, archive_sha = zbuduj_pakiet("testing.strategy")
    assert len(archive_sha) == 64
    with zipfile.ZipFile(io.BytesIO(package)) as archive:
        assert archive.namelist() == ["SKILL.md", "contract.v2.yaml", "manifest.yaml"]


def test_patch_paths_is_derived_from_the_model_and_never_restated():
    """Regression guard for a real drift.

    PATCH_PATHS used to be a literal copy of MissionMemoryPatch's fields, and
    the adversarial audit probe kept a second copy. When the model gained
    set_pending_host_action the engine copy was updated and the probe copy was
    not, so the audit reported a scope_violation against a contract the engine
    itself accepts. Re-hardcoding this set would reopen exactly that gap.
    """
    from app.runtime_v2.contracts import MissionMemoryPatch
    from app.runtime_v2.engine import PATCH_PATHS

    assert PATCH_PATHS == set(MissionMemoryPatch.model_fields)
    assert "set_pending_host_action" in PATCH_PATHS


def test_host_action_write_path_is_accepted_by_the_contract_invariant(runtime_v2):
    """The contract that triggered the stale finding must remain valid."""
    from app.runtime_v2.engine import PATCH_PATHS

    contract = runtime_v2.catalog["backend.platform-engineering"]
    assert "set_pending_host_action" in contract.context_write_paths
    assert set(contract.context_write_paths) <= PATCH_PATHS
    for skill_id, other in runtime_v2.catalog.contracts.items():
        assert set(other.context_write_paths) <= PATCH_PATHS, skill_id
