from __future__ import annotations

import io
import zipfile

import pytest
from pydantic import ValidationError

from app.registry_compiler import zbuduj_pakiet
from app.runtime_v2.contracts import (
    ArtifactRef,
    EvidenceSubmission,
    MissionContext,
    MissionMemoryPatch,
    RollbackExecutionReceipt,
    SkillContractV2,
    SkillResult,
    SkillStatus,
    TokenUsage,
    TransitionIntent,
    TransitionType,
    TriggerRule,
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
    with pytest.raises(ValidationError, match="bez wykonania"):
        RollbackExecutionReceipt(
            execution_performed=False,
            postcondition_verified=True,
            executor_identity="executor",
            failure_reason="not performed",
        )
    with pytest.raises(ValidationError, match="command"):
        RollbackExecutionReceipt(
            execution_performed=True,
            postcondition_verified=False,
            executor_identity="executor",
            failure_reason="missing execution fields",
        )
    with pytest.raises(ValidationError, match="niezależny"):
        RollbackExecutionReceipt(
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


def test_native_package_zawiera_skill_manifest_i_wykonywalny_contract_v2():
    package, archive_sha = zbuduj_pakiet("testing.strategy")
    assert len(archive_sha) == 64
    with zipfile.ZipFile(io.BytesIO(package)) as archive:
        assert archive.namelist() == ["SKILL.md", "contract.v2.yaml", "manifest.yaml"]
