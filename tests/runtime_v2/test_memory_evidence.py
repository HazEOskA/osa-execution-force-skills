from __future__ import annotations

import hashlib
import json

import pytest

from app.runtime_v2.contracts import (
    ArtifactRef,
    Blocker,
    EvidenceAuthority,
    EvidenceRequirement,
    EvidenceSubmission,
    MissionMemoryPatch,
    Question,
)
from app.runtime_v2.engine import (
    PATCH_PATHS,
    EvidenceError,
    MemoryManager,
    MemoryPatchError,
    TestingStrategyExecutor,
)


def _output_sha(outputs) -> str:
    encoded = json.dumps(
        outputs,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode()
    return hashlib.sha256(encoded).hexdigest()


def test_memory_patch_aplikuje_tylko_allowlist_i_deduplikuje(runtime_v2, mission_context):
    manager = MemoryManager()
    question = Question(id="question-1", text="Need answer")
    blocker = Blocker(id="blocker-1", reason="Need dependency")
    mission_context.open_questions.append(Question(id="old-question", text="Old question"))
    mission_context.blockers.append(Blocker(id="old-blocker", reason="Old blocker"))
    contract = runtime_v2.catalog["testing.strategy"].model_copy(
        update={"context_write_paths": sorted(PATCH_PATHS)}
    )
    patch = MissionMemoryPatch(
        add_constraints=["locked", "locked"],
        add_requirements=["requirement"],
        add_decisions=["decision"],
        merge_known_facts={"fact": 1},
        add_artifacts=[ArtifactRef(id="artifact-1", uri="inline://artifact")],
        add_evidence_refs=["evidence-1"],
        add_open_questions=[question],
        add_blockers=[blocker],
        resolve_questions=["old-question"],
        resolve_blockers=["old-blocker"],
    )
    updated = manager.apply(mission_context, patch, contract)
    assert updated.constraints == ["locked"]
    assert updated.requirements[-1] == "requirement"
    assert updated.decisions == ["decision"]
    assert updated.known_facts["fact"] == 1
    assert updated.artifacts[0].id == "artifact-1"
    assert updated.evidence_refs == ["evidence-1"]
    assert [item.id for item in updated.open_questions] == ["question-1"]
    assert [item.id for item in updated.blockers] == ["blocker-1"]
    assert mission_context.decisions == []


def test_memory_patch_odrzuca_zapis_fact_conflict_i_unknown_resolve(runtime_v2, mission_context):
    manager = MemoryManager()
    testing = runtime_v2.catalog["testing.strategy"]
    with pytest.raises(MemoryPatchError, match="nie może patchować"):
        manager.apply(
            mission_context,
            MissionMemoryPatch(add_constraints=["forbidden for this skill"]),
            testing,
        )
    mission_context.known_facts["locked"] = "old"
    with pytest.raises(MemoryPatchError, match="Konflikt known_fact"):
        manager.apply(
            mission_context,
            MissionMemoryPatch(merge_known_facts={"locked": "new"}),
            testing,
        )
    full = testing.model_copy(update={"context_write_paths": sorted(PATCH_PATHS)})
    with pytest.raises(MemoryPatchError, match="nieznanych"):
        manager.apply(
            mission_context,
            MissionMemoryPatch(resolve_questions=["missing"]),
            full,
        )


def test_evidence_verifier_ignoruje_self_awarded_independent(runtime_v2, mission_context):
    contract = runtime_v2.catalog["testing.strategy"]
    projection = runtime_v2._project_context(mission_context, contract)
    assert set(projection) == {
        "mission_id",
        "execution_id",
        "goal",
        "original_intent",
        *contract.required_context,
    }
    assert "approvals" not in projection
    assert "permissions" not in projection
    assert "token_usage" not in projection
    executor = TestingStrategyExecutor()
    result = executor.execute(projection, contract)
    assert result.evidence[0].claimed_authority == EvidenceAuthority.INDEPENDENTLY_VERIFIED
    verified = runtime_v2.evidence_verifier.verify(
        result.evidence[0],
        result.outputs,
        mission_context,
        contract,
        executor.identity,
    )
    assert verified.authority == EvidenceAuthority.MECHANICALLY_VERIFIED
    assert verified.verifier_identity == "osa-engine:evidence-verifier-v2"
    assert verified.contract_hash == contract.contract_hash


def test_evidence_verifier_odrzuca_check_assertion_output_fields_i_authority(runtime_v2, mission_context):
    contract = runtime_v2.catalog["testing.strategy"]
    outputs = {"test_strategy": {"layers": ["unit", "contract", "integration"]}}
    valid = EvidenceSubmission(
        check_id="testing.strategy.complete",
        exact_assertion=contract.evidence_requirements[0].exact_assertion,
        artifact="inline://outputs",
        artifact_sha256=_output_sha(outputs),
    )
    verifier = runtime_v2.evidence_verifier
    with pytest.raises(EvidenceError, match="Nieznany check_id"):
        verifier.verify(
            valid.model_copy(update={"check_id": "unknown.check"}),
            outputs,
            mission_context,
            contract,
            "executor",
        )
    with pytest.raises(EvidenceError, match="Assertion"):
        verifier.verify(
            valid.model_copy(update={"exact_assertion": "wrong"}),
            outputs,
            mission_context,
            contract,
            "executor",
        )
    with pytest.raises(EvidenceError, match="outputs"):
        verifier.verify(valid, {}, mission_context, contract, "executor")
    with pytest.raises(EvidenceError, match="wymaganych pól"):
        verifier.verify(
            valid.model_copy(update={"artifact": None}),
            outputs,
            mission_context,
            contract,
            "executor",
        )
    with pytest.raises(EvidenceError, match="ma CLAIMED"):
        verifier.verify(
            valid.model_copy(update={"artifact_sha256": "f" * 64}),
            outputs,
            mission_context,
            contract,
            "executor",
        )

    shallow_outputs = {
        "test_strategy": {
            "layers": [{}],
            "requirements": mission_context.requirements,
        }
    }
    shallow = valid.model_copy(
        update={
            "artifact_sha256": _output_sha(shallow_outputs),
            "command": "pytest -q",
            "cwd": "/repo",
            "exit_code": 0,
        }
    )
    with pytest.raises(EvidenceError, match="ma ARTIFACT_PRESENT"):
        verifier.verify(shallow, shallow_outputs, mission_context, contract, "executor")


def test_evidence_artifact_level_i_independent_promotion(runtime_v2, mission_context):
    contract = runtime_v2.catalog["testing.strategy"]
    requirement = EvidenceRequirement(
        check_id="artifact.present",
        exact_assertion="Artifact exists with matching canonical hash.",
        minimum_authority=EvidenceAuthority.ARTIFACT_PRESENT,
        required_fields=["artifact", "artifact_sha256"],
    )
    contract = contract.model_copy(
        update={
            "evidence_requirements": [requirement],
            "completion_criteria": [],
        }
    )
    outputs = {}
    submission = EvidenceSubmission(
        check_id=requirement.check_id,
        exact_assertion=requirement.exact_assertion,
        artifact="inline://outputs",
        artifact_sha256=_output_sha(outputs),
    )
    verifier = runtime_v2.evidence_verifier
    artifact = verifier.verify(
        submission,
        outputs,
        mission_context,
        contract,
        "executor-a",
    )
    assert artifact.authority == EvidenceAuthority.ARTIFACT_PRESENT
    independent = verifier.promote_independent(
        artifact,
        verifier_identity="independent:pytest",
        verification_method="separate deterministic replay",
    )
    assert independent.authority == EvidenceAuthority.INDEPENDENTLY_VERIFIED
    assert independent.evidence_id != artifact.evidence_id
    assert independent.source_evidence_id == artifact.evidence_id
    with pytest.raises(EvidenceError, match="odrębną"):
        verifier.promote_independent(artifact, "executor-a", "replay")
    with pytest.raises(EvidenceError, match="metody"):
        verifier.promote_independent(artifact, "independent", " ")
