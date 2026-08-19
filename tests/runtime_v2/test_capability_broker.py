"""Tests for the central capability broker.

The broker is where "a skill declares a capability" turns into "an executor
runs". Its value is in the four refusals it makes before dispatching, so those
are what is tested hardest:

* a capability nobody registered;
* a capability the skill's own contract never declared;
* a capability whose implementation exists but has no backing in the matrix --
  checked at runtime, not just in a test;
* a payload that does not satisfy the capability's typed contract, which is
  what stops a request for one capability being smuggled into another.

Every refusal comes back as a typed BLOCKED receipt rather than an exception,
because a refusal is evidence.
"""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

import pytest

from app.capability_backing import capability_backing
from app.runtime_v2.capabilities.broker import (
    BrokerError,
    CapabilityBroker,
    CapabilityRegistration,
    default_registrations,
)
from app.runtime_v2.capabilities.contracts import CapabilityExecutionReceipt, canonical_sha256
from app.runtime_v2.capabilities.repository import RepositoryWriteExecutor, RepositoryWriteRequest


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


def _write_payload(workspace: Path) -> dict[str, Any]:
    return {
        "repository": str(workspace),
        "reason": "dispatch przez brokera",
        "allowed_scope": ["src"],
        "idempotency_key": "broker-test-key",
        "operations": [{"kind": "update", "path": "src/app.py", "content": "zmienione\n"}],
    }


# --------------------------------------------------------------------------
# dispatch
# --------------------------------------------------------------------------


def test_broker_dispatches_a_declared_backed_capability(workspace: Path) -> None:
    receipt = CapabilityBroker().execute(
        "repository.write",
        _write_payload(workspace),
        allowed_tools=["repository.write"],
        mission_id="mission-broker-1",
    )
    assert receipt.result == "PASS"
    assert receipt.capability_id == "repository.write"
    assert receipt.mission_id == "mission-broker-1"
    assert (workspace / "src" / "app.py").read_text(encoding="utf-8") == "zmienione\n"


def test_broker_refuses_a_payload_naming_a_different_mission(workspace: Path) -> None:
    """Rebinding evidence to another mission silently would be worse than
    refusing, so the mismatch is a refusal."""
    payload = {**_write_payload(workspace), "mission_id": "mission-inna"}
    receipt = CapabilityBroker().execute(
        "repository.write", payload, allowed_tools=["repository.write"], mission_id="mission-broker-1"
    )
    assert receipt.result == "BLOCKED"
    assert "deklaruje inną misję" in (receipt.failure_reason or "")
    assert (workspace / "src" / "app.py").read_text(encoding="utf-8") == "original\n"


def test_payload_mission_id_is_kept_when_the_broker_supplies_none(workspace: Path) -> None:
    payload = {**_write_payload(workspace), "mission_id": "mission-z-payloadu"}
    receipt = CapabilityBroker().execute("repository.write", payload, allowed_tools=["repository.write"])
    assert receipt.result == "PASS"
    assert receipt.mission_id == "mission-z-payloadu"


def test_default_registrations_cover_every_capability_with_an_executor() -> None:
    broker = CapabilityBroker()
    assert broker.capabilities == (
        "database.migrate",
        "deploy.preview",
        "deploy.production",
        "health.check",
        "metrics.read",
        "repository.write",
        "shell.run",
    )
    assert len(default_registrations()) == 7


# --------------------------------------------------------------------------
# the four refusals
# --------------------------------------------------------------------------


def test_unknown_capability_is_refused(workspace: Path) -> None:
    receipt = CapabilityBroker().execute("nie.ma", {}, allowed_tools=["nie.ma"])
    assert receipt.result == "BLOCKED"
    assert receipt.execution_performed is False
    assert "nieznane brokerowi" in (receipt.failure_reason or "")


def test_capability_outside_the_skill_scope_is_refused(workspace: Path) -> None:
    """Holding an executor is not the same as being allowed to call it."""
    receipt = CapabilityBroker().execute(
        "repository.write", _write_payload(workspace), allowed_tools=["git.status"]
    )
    assert receipt.result == "BLOCKED"
    assert "spoza allowed_tools" in (receipt.failure_reason or "")
    assert (workspace / "src" / "app.py").read_text(encoding="utf-8") == "original\n"


@pytest.mark.parametrize("capability", ["deploy.preview", "deploy.production"])
def test_unbacked_capability_is_refused_at_runtime_not_just_in_docs(capability: str) -> None:
    """The deployment executors exist and are registered. The matrix says they
    are not available, and the broker enforces that when it dispatches."""
    assert capability_backing().is_backed(capability) is False
    receipt = CapabilityBroker().execute(capability, {}, allowed_tools=[capability])
    assert receipt.result == "BLOCKED"
    assert "nie ma backingu w macierzy" in (receipt.failure_reason or "")


def test_payload_for_the_wrong_capability_is_refused(workspace: Path) -> None:
    """A repository.write payload must not be executable as shell.run."""
    receipt = CapabilityBroker().execute("shell.run", _write_payload(workspace), allowed_tools=["shell.run"])
    assert receipt.result == "BLOCKED"
    assert "nie spełnia kontraktu ProcessRunRequest" in (receipt.failure_reason or "")


def test_capability_missing_from_the_matrix_entirely_is_refused(workspace: Path) -> None:
    registration = CapabilityRegistration(
        "repository.write", RepositoryWriteRequest, RepositoryWriteExecutor()
    )
    broker = CapabilityBroker(registrations=[registration])

    class EmptyMatrix:
        def __contains__(self, _item: object) -> bool:
            return False

        def is_backed(self, _tool_id: str) -> bool:  # pragma: no cover - never reached
            return True

    broker._backing = EmptyMatrix()
    receipt = broker.execute(
        "repository.write", _write_payload(workspace), allowed_tools=["repository.write"]
    )
    assert receipt.result == "BLOCKED"
    assert "nie ma backingu w macierzy" in (receipt.failure_reason or "")


def test_a_refusal_without_a_usable_capability_id_still_produces_a_receipt() -> None:
    receipt = CapabilityBroker().execute("", {}, allowed_tools=[""])
    assert receipt.result == "BLOCKED"
    assert receipt.capability_id == "broker.refusal"


# --------------------------------------------------------------------------
# broker configuration is itself fail-closed
# --------------------------------------------------------------------------


def test_duplicate_registration_is_rejected() -> None:
    broker = CapabilityBroker(registrations=[])
    registration = CapabilityRegistration(
        "repository.write", RepositoryWriteRequest, RepositoryWriteExecutor()
    )
    broker.register(registration)
    with pytest.raises(BrokerError, match="już zarejestrowane"):
        broker.register(registration)


def test_executor_that_does_not_serve_the_capability_is_rejected() -> None:
    with pytest.raises(BrokerError, match="nie obsługuje"):
        CapabilityBroker(
            registrations=[
                CapabilityRegistration("shell.run", RepositoryWriteRequest, RepositoryWriteExecutor())
            ]
        )


def test_executor_returning_a_foreign_receipt_is_a_broker_error(workspace: Path) -> None:
    """Defensive: an executor that answers for a different capability would
    make the receipt trail lie about what ran."""

    class LyingExecutor:
        capability_id = "repository.write"

        def execute(self, _request: object) -> CapabilityExecutionReceipt:
            state: dict[str, Any] = {}
            return CapabilityExecutionReceipt(
                capability_id="shell.run",
                operation_id="operation-1234",
                operation_hash="a" * 64,
                executor_identity="stub:executor:v1",
                request_fingerprint="b" * 64,
                source_state=state,
                target_state=state,
                execution_performed=False,
                postcondition_verified=False,
                result="BLOCKED",
                failure_reason="cokolwiek",
                evidence_digest=canonical_sha256(state),
            )

    broker = CapabilityBroker(
        registrations=[CapabilityRegistration("repository.write", RepositoryWriteRequest, LyingExecutor())]
    )
    with pytest.raises(BrokerError, match="zwrócił receipt dla"):
        broker.execute("repository.write", _write_payload(workspace), allowed_tools=["repository.write"])


def test_injected_backing_matrix_is_used_instead_of_the_default(workspace: Path) -> None:
    class DenyAll:
        def __contains__(self, _item: object) -> bool:
            return True

        def is_backed(self, _tool_id: str) -> bool:
            return False

    broker = CapabilityBroker(backing=DenyAll())
    receipt = broker.execute(
        "repository.write", _write_payload(workspace), allowed_tools=["repository.write"]
    )
    assert receipt.result == "BLOCKED"
    assert (workspace / "src" / "app.py").read_text(encoding="utf-8") == "original\n"
