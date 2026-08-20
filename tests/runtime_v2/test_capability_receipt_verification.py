"""The third verification shape: capability receipts.

Runtime v2 verified skills two ways before this. Bounded-analysis skills are
replayed byte-for-byte, and host actions are verified by their effect. Neither
works for a capability the runtime executes itself: replaying a write would
write again, and replaying an HTTP probe would observe a different world.

So a receipt is verified on provenance and binding instead of by re-running
anything, and it only counts because the capability's own independent verifier
already re-read the filesystem, the database or the wire before issuing it.

The tests that matter here are the rejections -- especially the forged receipt,
where every field still looks right but the digest no longer matches the states
the receipt claims.
"""

from __future__ import annotations

import copy
import subprocess
from pathlib import Path
from typing import Any

import pytest

from app.runtime_v2 import MissionContext, RuntimeV2
from app.runtime_v2.capabilities.broker import CapabilityBroker
from app.runtime_v2.capabilities.contracts import canonical_sha256
from app.runtime_v2.engine import (
    CAPABILITY_CHECK_SUFFIX,
    CAPABILITY_RECEIPT_OUTPUT,
    EvidenceVerifier,
)


def _git(root: Path, *arguments: str) -> None:
    subprocess.run(
        ["git", "-c", "user.name=OSA", "-c", "user.email=osa@example.invalid", *arguments],
        cwd=root,
        check=True,
        capture_output=True,
        text=True,
    )


@pytest.fixture
def workspace(tmp_path: Path) -> Path:
    root = tmp_path / "workspace"
    (root / "src").mkdir(parents=True)
    _git(root, "init", "--initial-branch", "main")
    (root / "src" / "app.py").write_text("original\n", encoding="utf-8")
    _git(root, "add", "-A")
    _git(root, "commit", "-m", "fixture")
    return root


class _Contract:
    """Minimal stand-in: the postcondition only reads allowed_tools."""

    def __init__(self, allowed_tools: list[str]) -> None:
        self.allowed_tools = allowed_tools


@pytest.fixture
def context(workspace: Path) -> MissionContext:
    return MissionContext(
        goal="Zmień kontrolowany plik",
        original_intent="zmień src/app.py w kontrolowanym zakresie",
        requirements=["zmień src/app.py"],
        repository=str(workspace),
    )


def _receipt(workspace: Path, context: MissionContext) -> dict[str, Any]:
    """A real receipt from a real mutation dispatched through the broker."""
    receipt = CapabilityBroker().execute(
        "repository.write",
        {
            "repository": str(workspace),
            "reason": "closed loop przez brokera",
            "allowed_scope": ["src"],
            "idempotency_key": "receipt-test-key",
            "operations": [{"kind": "update", "path": "src/app.py", "content": "zmienione\n"}],
        },
        allowed_tools=["repository.write"],
        mission_id=context.mission_id,
    )
    assert receipt.result == "PASS"
    return receipt.model_dump(mode="json")


def _verify(outputs: dict[str, Any], context: MissionContext, contract: Any) -> bool:
    return EvidenceVerifier._capability_receipt_postcondition(outputs, context, contract)


def _pass_receipt(capability_id: str, mission_id: str) -> dict[str, Any]:
    """A syntactically valid PASS receipt for capabilities we cannot really run."""
    source: dict[str, Any] = {"a": 1}
    target: dict[str, Any] = {"b": 2}
    return {
        "capability_id": capability_id,
        "operation_id": "operation-abcdef12",
        "operation_hash": "a" * 64,
        "mission_id": mission_id,
        "executor_identity": "stub:executor:v1",
        "verifier_identity": "stub:verifier:v1",
        "request_fingerprint": "b" * 64,
        "source_state": source,
        "target_state": target,
        "execution_performed": True,
        "postcondition_verified": True,
        "result": "PASS",
        "evidence_digest": canonical_sha256({"source": source, "target": target}),
        "timestamp": "2026-08-19T00:00:00+00:00",
        "replayed": False,
    }


# --------------------------------------------------------------------------
# the shape accepts a genuine receipt
# --------------------------------------------------------------------------


def test_a_real_receipt_from_a_real_mutation_verifies(workspace: Path, context: MissionContext) -> None:
    raw = _receipt(workspace, context)
    assert (workspace / "src" / "app.py").read_text(encoding="utf-8") == "zmienione\n"
    assert _verify({CAPABILITY_RECEIPT_OUTPUT: raw}, context, _Contract(["repository.write"])) is True


def test_the_shape_is_reachable_through_the_check_id_suffix(workspace: Path, context: MissionContext) -> None:
    """A `.capability` check routes to receipt verification, not to replay."""
    raw = _receipt(workspace, context)
    assert (
        EvidenceVerifier._mechanical_postcondition(
            f"repository.write{CAPABILITY_CHECK_SUFFIX}",
            {CAPABILITY_RECEIPT_OUTPUT: raw},
            context,
            _Contract(["repository.write"]),  # type: ignore[arg-type]
        )
        is True
    )


# --------------------------------------------------------------------------
# forgery and binding
# --------------------------------------------------------------------------


def test_a_forged_target_state_breaks_the_digest(workspace: Path, context: MissionContext) -> None:
    """Every field still looks right; only the states were edited afterwards."""
    forged = copy.deepcopy(_receipt(workspace, context))
    forged["target_state"]["applied"] = "SKŁAMANE"
    assert _verify({CAPABILITY_RECEIPT_OUTPUT: forged}, context, _Contract(["repository.write"])) is False


def test_a_forged_source_state_breaks_the_digest(workspace: Path, context: MissionContext) -> None:
    forged = copy.deepcopy(_receipt(workspace, context))
    forged["source_state"]["workspace"] = "/gdzie/indziej"
    assert _verify({CAPABILITY_RECEIPT_OUTPUT: forged}, context, _Contract(["repository.write"])) is False


def test_a_receipt_from_another_mission_is_rejected(workspace: Path, context: MissionContext) -> None:
    other = copy.deepcopy(_receipt(workspace, context))
    other["mission_id"] = "misja-kogos-innego"
    assert _verify({CAPABILITY_RECEIPT_OUTPUT: other}, context, _Contract(["repository.write"])) is False


def test_a_receipt_without_a_mission_is_rejected(workspace: Path, context: MissionContext) -> None:
    """Mission linkage is mandatory downstream, not merely inside the broker."""
    orphan = copy.deepcopy(_receipt(workspace, context))
    orphan["mission_id"] = None
    assert _verify({CAPABILITY_RECEIPT_OUTPUT: orphan}, context, _Contract(["repository.write"])) is False


# --------------------------------------------------------------------------
# scope and backing are enforced again downstream
# --------------------------------------------------------------------------


def test_a_capability_outside_the_contract_scope_is_rejected(
    workspace: Path, context: MissionContext
) -> None:
    """The broker checked scope too. Checking it again downstream means a
    receipt cannot be replayed into a skill that never declared the tool."""
    raw = _receipt(workspace, context)
    assert _verify({CAPABILITY_RECEIPT_OUTPUT: raw}, context, _Contract(["git.status"])) is False


def test_an_unbacked_capability_is_rejected(context: MissionContext) -> None:
    raw = _pass_receipt("deploy.preview", context.mission_id)
    assert _verify({CAPABILITY_RECEIPT_OUTPUT: raw}, context, _Contract(["deploy.preview"])) is False


def test_a_capability_absent_from_the_matrix_is_rejected(context: MissionContext) -> None:
    raw = _pass_receipt("wymyslone.capability", context.mission_id)
    assert _verify({CAPABILITY_RECEIPT_OUTPUT: raw}, context, _Contract(["wymyslone.capability"])) is False


def test_a_non_passing_receipt_is_rejected(context: MissionContext) -> None:
    blocked = _pass_receipt("repository.write", context.mission_id)
    blocked.update(
        {
            "result": "BLOCKED",
            "execution_performed": False,
            "postcondition_verified": False,
            "verifier_identity": None,
            "failure_reason": "odrzucone przed mutacją",
        }
    )
    assert _verify({CAPABILITY_RECEIPT_OUTPUT: blocked}, context, _Contract(["repository.write"])) is False


# --------------------------------------------------------------------------
# malformed input fails closed
# --------------------------------------------------------------------------


def test_missing_contract_fails_closed(workspace: Path, context: MissionContext) -> None:
    assert _verify({CAPABILITY_RECEIPT_OUTPUT: _receipt(workspace, context)}, context, None) is False


@pytest.mark.parametrize(
    "payload", [{}, {CAPABILITY_RECEIPT_OUTPUT: "nie-dict"}, {CAPABILITY_RECEIPT_OUTPUT: []}]
)
def test_a_missing_or_non_object_receipt_fails_closed(
    context: MissionContext, payload: dict[str, Any]
) -> None:
    assert _verify(payload, context, _Contract(["repository.write"])) is False


def test_a_malformed_receipt_object_fails_closed(context: MissionContext) -> None:
    assert (
        _verify(
            {CAPABILITY_RECEIPT_OUTPUT: {"capability_id": "repository.write"}},
            context,
            _Contract(["repository.write"]),
        )
        is False
    )


# --------------------------------------------------------------------------
# broker is wired into the runtime
# --------------------------------------------------------------------------


def test_runtime_owns_one_broker_and_accepts_an_injected_one() -> None:
    runtime = RuntimeV2()
    assert isinstance(runtime.capability_broker, CapabilityBroker)
    assert "repository.write" in runtime.capability_broker.capabilities

    injected = CapabilityBroker(registrations=[])
    assert RuntimeV2(capability_broker=injected).capability_broker is injected
