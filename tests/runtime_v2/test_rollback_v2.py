from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from pydantic import ValidationError

from app.adapters import BladAdaptera, GenericFilesystemAdapter
from app.registry_compiler import oblicz_checksum_pakietu
from app.runtime_v2.contracts import (
    MissionContext,
    MissionState,
    RollbackRequest,
    SkillResult,
    SkillStatus,
    TransitionIntent,
    TransitionType,
)
from app.runtime_v2.engine import AntiShortcutExecutor, ExecutorRegistry, RuntimeV2
from app.runtime_v2.rollback import (
    FilesystemSkillRestoreTarget,
    TypedRollbackExecutor,
    _default_verifier,
    filesystem_restore_pre_state,
    rollback_state_fingerprint,
)


def _rollback_fixture(
    tmp_path: Path,
    *,
    key: str = "rollback-fixture-key-0001",
) -> tuple[FilesystemSkillRestoreTarget, RollbackRequest]:
    runtime_root = tmp_path / key
    skills_directory = runtime_root / "skills"
    skills_directory.mkdir(parents=True)
    backup = runtime_root / ".osa-skills-trash" / f"testing.strategy-{key}"
    backup.parent.mkdir(parents=True)
    shutil.copytree(Path("skills/testing.strategy"), backup)
    checksum = oblicz_checksum_pakietu(backup)
    target = FilesystemSkillRestoreTarget(
        runtime="cli",
        skills_directory=str(skills_directory),
        skill_id="testing.strategy",
        backup_path=str(backup),
        expected_checksum=checksum,
    )
    pre_state = filesystem_restore_pre_state(target)
    request = RollbackRequest(
        rollback_id=f"rollback-{key}",
        idempotency_key=key,
        rollback_type="FILESYSTEM_SKILL_RESTORE",
        target=target.model_dump(mode="json"),
        reason="restore a disposable package fixture",
        expected_pre_state_sha256=rollback_state_fingerprint(pre_state),
    )
    return target, request


def test_typed_filesystem_rollback_executes_and_verifies_disposable_fixture(tmp_path: Path):
    target, request = _rollback_fixture(tmp_path)
    receipt = TypedRollbackExecutor()(request, object())
    installed = Path(target.skills_directory) / target.skill_id

    assert receipt.rollback_id == request.rollback_id
    assert receipt.idempotency_key == request.idempotency_key
    assert receipt.execution_performed is True
    assert receipt.postcondition_verified is True
    assert receipt.partial_failure is False
    assert receipt.pre_state["target_exists"] is False
    assert receipt.post_state["target_exists"] is True
    assert receipt.post_state["backup_exists"] is False
    assert installed.is_dir()
    assert oblicz_checksum_pakietu(installed) == target.expected_checksum
    assert receipt.executor_identity != receipt.verifier_identity


def test_typed_rollback_operation_failure_is_not_reported_as_execution(tmp_path: Path):
    target, request = _rollback_fixture(tmp_path, key="rollback-operation-failure")

    class FailBeforeMutation(GenericFilesystemAdapter):
        def przywroc(self, skill_id: str, backup: Path):
            raise BladAdaptera(f"controlled failure before {skill_id}:{backup.name}")

    executor = TypedRollbackExecutor(
        adapter_factory=lambda value: FailBeforeMutation(Path(value.skills_directory))
    )
    receipt = executor(request, object())
    assert receipt.execution_performed is False
    assert receipt.postcondition_verified is False
    assert receipt.partial_failure is False
    assert receipt.pre_state == receipt.post_state
    assert "operation failed" in (receipt.failure_reason or "").lower()
    assert Path(target.backup_path).is_dir()
    assert not (Path(target.skills_directory) / target.skill_id).exists()


def test_typed_rollback_detects_partial_mutation_when_adapter_raises(tmp_path: Path):
    target, request = _rollback_fixture(tmp_path, key="rollback-partial-failure")

    class MutateThenFail(GenericFilesystemAdapter):
        def przywroc(self, skill_id: str, backup: Path):
            backup.resolve().replace(self.sciezka_skilla(skill_id))
            raise OSError("controlled failure after mutation")

    executor = TypedRollbackExecutor(
        adapter_factory=lambda value: MutateThenFail(Path(value.skills_directory))
    )
    receipt = executor(request, object())
    assert receipt.execution_performed is True
    assert receipt.postcondition_verified is False
    assert receipt.partial_failure is True
    assert receipt.exit_code == 1
    assert receipt.pre_state != receipt.post_state
    assert receipt.post_state["target_exists"] is True


def test_typed_rollback_operation_success_without_postcondition_is_partial_failure(tmp_path: Path):
    target, request = _rollback_fixture(tmp_path, key="rollback-verification-failure")

    def reject_postcondition(value: FilesystemSkillRestoreTarget):
        return False, filesystem_restore_pre_state(value), "controlled checksum verifier mismatch"

    receipt = TypedRollbackExecutor(verifier=reject_postcondition)(request, object())
    assert receipt.execution_performed is True
    assert receipt.postcondition_verified is False
    assert receipt.partial_failure is True
    assert "verifier mismatch" in (receipt.failure_reason or "")
    assert (Path(target.skills_directory) / target.skill_id).is_dir()


def test_typed_rollback_rejects_unsupported_repeated_and_stale_requests(tmp_path: Path):
    unsupported = RollbackRequest(
        rollback_id="rollback-application-unsupported",
        idempotency_key="rollback-application-unsupported",
        rollback_type="APPLICATION",
        target={"release": "previous"},
        reason="production application rollback is not connected",
    )
    unsupported_receipt = TypedRollbackExecutor()(unsupported, object())
    assert unsupported_receipt.execution_performed is False
    assert unsupported_receipt.postcondition_verified is False
    assert "Brak produkcyjnego adaptera" in (unsupported_receipt.failure_reason or "")

    _, request = _rollback_fixture(tmp_path, key="rollback-repeat-fixture")
    executor = TypedRollbackExecutor()
    first = executor(request, object())
    second = executor(request, object())
    assert first.postcondition_verified is True
    assert second.execution_performed is False
    assert "Powtórzone" in (second.failure_reason or "")

    _, stale = _rollback_fixture(tmp_path, key="rollback-stale-fixture")
    stale = stale.model_copy(update={"expected_pre_state_sha256": "f" * 64})
    stale_receipt = TypedRollbackExecutor()(stale, object())
    assert stale_receipt.execution_performed is False
    assert "Stale rollback request" in (stale_receipt.failure_reason or "")


def test_typed_rollback_rejects_invalid_target_missing_binding_precondition_and_checksum(
    tmp_path: Path,
):
    with pytest.raises(ValidationError, match="skill_id"):
        FilesystemSkillRestoreTarget(
            runtime="cli",
            skills_directory=str(tmp_path / "skills"),
            skill_id="../escape",
            backup_path=str(tmp_path / "backup"),
            expected_checksum="a" * 64,
        )
    with pytest.raises(ValidationError, match="expected_checksum"):
        FilesystemSkillRestoreTarget(
            runtime="cli",
            skills_directory=str(tmp_path / "skills"),
            skill_id="testing.strategy",
            backup_path=str(tmp_path / "backup"),
            expected_checksum="bad",
        )

    invalid_target = RollbackRequest(
        rollback_id="rollback-invalid-target",
        idempotency_key="rollback-invalid-target-key",
        rollback_type="FILESYSTEM_SKILL_RESTORE",
        target={"runtime": "cli"},
        reason="typed target is intentionally incomplete",
        expected_pre_state_sha256="a" * 64,
    )
    invalid_receipt = TypedRollbackExecutor()(invalid_target, object())
    assert invalid_receipt.execution_performed is False
    assert "Niepoprawny typed target" in (invalid_receipt.failure_reason or "")

    target, missing_binding = _rollback_fixture(tmp_path, key="rollback-missing-fingerprint")
    missing_binding = missing_binding.model_copy(update={"expected_pre_state_sha256": None})
    missing_receipt = TypedRollbackExecutor()(missing_binding, object())
    assert "wymaga expected_pre_state_sha256" in (missing_receipt.failure_reason or "")
    verified, _, reason = _default_verifier(target)
    assert verified is False
    assert reason is not None

    target, precondition = _rollback_fixture(tmp_path, key="rollback-bad-precondition")
    shutil.copytree(target.backup_path, Path(target.skills_directory) / target.skill_id)
    precondition = precondition.model_copy(
        update={"expected_pre_state_sha256": rollback_state_fingerprint(filesystem_restore_pre_state(target))}
    )
    precondition_receipt = TypedRollbackExecutor()(precondition, object())
    assert "Precondition" in (precondition_receipt.failure_reason or "")

    target, checksum_request = _rollback_fixture(tmp_path, key="rollback-checksum-mismatch")
    bad_target = target.model_copy(update={"expected_checksum": "f" * 64})
    checksum_request = checksum_request.model_copy(update={"target": bad_target.model_dump(mode="json")})
    checksum_receipt = TypedRollbackExecutor()(checksum_request, object())
    assert "Checksum backupu" in (checksum_receipt.failure_reason or "")


def test_rollback_pre_state_records_unreadable_package_checksums(tmp_path: Path):
    skills = tmp_path / "runtime" / "skills"
    installed = skills / "testing.strategy"
    backup = tmp_path / "runtime" / ".osa-skills-trash" / "testing.strategy-corrupt"
    installed.mkdir(parents=True)
    backup.mkdir(parents=True)
    (installed / "manifest.yaml").write_text("schema_version: '1.0'\n", encoding="utf-8")
    (backup / "manifest.yaml").write_text("schema_version: '1.0'\n", encoding="utf-8")
    target = FilesystemSkillRestoreTarget(
        runtime="cli",
        skills_directory=str(skills),
        skill_id="testing.strategy",
        backup_path=str(backup),
        expected_checksum="a" * 64,
    )
    state = filesystem_restore_pre_state(target)
    assert state["target_checksum_error"] == "RegistryError"
    assert state["backup_checksum_error"] == "RegistryError"


class RollbackRequestingExecutor:
    identity = "test:rollback-requesting-skill"

    def __init__(self, request: RollbackRequest) -> None:
        self.request = request

    def execute(self, _context, _contract):
        return SkillResult(
            status=SkillStatus.FAILED,
            rollback_request=self.request,
            transition_intent=TransitionIntent(
                kind=TransitionType.ROLLBACK,
                reason="fixture failure requires typed rollback",
            ),
        )


def _runtime_with_rollback(request: RollbackRequest, rollback_executor) -> RuntimeV2:
    executors = ExecutorRegistry()
    executors.register("testing.strategy", RollbackRequestingExecutor(request))
    executors.register("audit.anti-shortcut", AntiShortcutExecutor())
    runtime = RuntimeV2(executors=executors, rollback_executor=rollback_executor)
    testing = runtime.catalog["testing.strategy"]
    runtime.catalog.contracts["testing.strategy"] = testing.model_copy(
        update={"allowed_transitions": [*testing.allowed_transitions, TransitionType.ROLLBACK]}
    )
    return runtime


def _mission_context(
    original_intent: str = "Create a test strategy and roll back the disposable fixture on failure",
) -> MissionContext:
    return MissionContext(
        goal="Prove typed rollback evidence",
        original_intent=original_intent,
        requirements=["rollback must have a verified postcondition"],
        commit_sha="8e155eadc53d9b52518615c2bd42dd06d5a37556",
    )


def test_runtime_promotes_only_bound_verified_rollback_receipt(tmp_path: Path):
    _, request = _rollback_fixture(tmp_path, key="rollback-engine-evidence")
    runtime = _runtime_with_rollback(request, TypedRollbackExecutor())
    result = runtime.run(_mission_context())
    assert result.state == MissionState.BLOCKED
    assert any(item.event_type == "ROLLBACK_COMPLETED_VERIFIED" for item in result.events)
    evidence = next(
        item for item in result.evidence if item.check_id == "rollback.FILESYSTEM_SKILL_RESTORE.postcondition"
    )
    assert evidence.authority.value == "INDEPENDENTLY_VERIFIED"
    assert evidence.verification_details["rollback_id"] == request.rollback_id
    assert evidence.verification_details["target_identity"]
    assert evidence.verification_details["pre_state"]
    assert evidence.verification_details["post_state"]


@pytest.mark.parametrize(
    "original_intent",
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
def test_typed_fixture_rollback_variants_do_not_wait_for_optional_clarification(
    tmp_path: Path,
    original_intent: str,
):
    _, request = _rollback_fixture(tmp_path, key="rollback-resolver-regression")
    runtime = _runtime_with_rollback(request, TypedRollbackExecutor())
    result = runtime.run(_mission_context(original_intent))
    assert result.state == MissionState.BLOCKED
    assert any(item.event_type == "ROLLBACK_COMPLETED_VERIFIED" for item in result.events)
    assert not any(item.event_type == "WAITING_FOR_USER" for item in result.events)


def test_runtime_rejects_rollback_receipt_not_bound_to_request(tmp_path: Path):
    _, request = _rollback_fixture(tmp_path, key="rollback-binding-integrity")
    typed = TypedRollbackExecutor()

    def forged_binding(value, context):
        receipt = typed(value, context)
        return receipt.model_copy(update={"request_fingerprint": "f" * 64})

    runtime = _runtime_with_rollback(request, forged_binding)
    result = runtime.run(_mission_context())
    assert result.state == MissionState.FAILED
    assert result.events[-1].event_type == "ROLLBACK_RECEIPT_BINDING_INVALID"
    assert not any(item.check_id.startswith("rollback.") for item in result.evidence)
