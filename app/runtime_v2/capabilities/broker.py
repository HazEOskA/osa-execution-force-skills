"""Central capability broker.

One path from a declared capability to an executed one:

    capability id -> scope check -> backing check -> typed request contract
    -> executor resolution -> execution -> typed receipt

A skill declares *what* it needs. The broker decides *what backs it*, which is
why no skill has to know whether ``shell.run`` is local, hosted or
provider-backed, and why no skill gets a side entrance to an executor.

Two enforcement points matter most. The scope check refuses a capability the
skill's own contract never declared, so holding an executor is not the same as
being allowed to call it. The backing check consults
``registry/capability_backing.v1.yaml`` *at runtime*, so a capability whose
implementation exists but is not actually available -- the deployment
executors, which have no provider -- is refused here rather than silently
attempted.

The broker never decides a mission's fate. It returns a receipt; the Runtime
Policy Engine remains the only thing that turns a receipt into a transition.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Protocol

from pydantic import JsonValue, ValidationError

from app.runtime_v2.capabilities.contracts import (
    CapabilityExecutionError,
    CapabilityExecutionReceipt,
    canonical_sha256,
    new_operation_id,
)
from app.runtime_v2.capabilities.database import DatabaseMigrateExecutor, MigrationRequest
from app.runtime_v2.capabilities.deployment import (
    DeploymentRequest,
    DeployPreviewExecutor,
    DeployProductionExecutor,
)
from app.runtime_v2.capabilities.health import HealthCheckExecutor, HealthCheckRequest
from app.runtime_v2.capabilities.metrics import MetricsReadExecutor, MetricsReadRequest
from app.runtime_v2.capabilities.process import ProcessRunExecutor, ProcessRunRequest
from app.runtime_v2.capabilities.repository import RepositoryWriteExecutor, RepositoryWriteRequest
from app.runtime_v2.contracts import StrictModel

BROKER_IDENTITY = "osa-runtime:capability-broker:v1"


class BrokerError(CapabilityExecutionError):
    """The broker itself is misconfigured. Not a policy refusal."""


class CapabilityExecutor(Protocol):
    capability_id: str

    def execute(self, request: Any) -> CapabilityExecutionReceipt: ...


@dataclass(frozen=True)
class CapabilityRegistration:
    capability_id: str
    request_model: type[StrictModel]
    executor: CapabilityExecutor


class CapabilityBroker:
    """Resolves a capability id to the one executor allowed to serve it."""

    identity = BROKER_IDENTITY

    def __init__(
        self,
        registrations: Sequence[CapabilityRegistration] | None = None,
        backing: Any | None = None,
    ) -> None:
        self._registrations: dict[str, CapabilityRegistration] = {}
        for registration in registrations if registrations is not None else default_registrations():
            self.register(registration)
        self._backing = backing

    def register(self, registration: CapabilityRegistration) -> None:
        if registration.capability_id in self._registrations:
            raise BrokerError(f"Capability już zarejestrowane w brokerze: {registration.capability_id}")
        if registration.executor.capability_id != registration.capability_id:
            raise BrokerError(
                f"Executor {registration.executor.capability_id!r} nie obsługuje "
                f"{registration.capability_id!r}"
            )
        self._registrations[registration.capability_id] = registration

    @property
    def capabilities(self) -> tuple[str, ...]:
        return tuple(sorted(self._registrations))

    def _matrix(self) -> Any:
        if self._backing is not None:
            return self._backing
        from app.capability_backing import capability_backing

        return capability_backing()

    def execute(
        self,
        capability_id: str,
        payload: dict[str, JsonValue],
        *,
        allowed_tools: Sequence[str],
        mission_id: str | None = None,
    ) -> CapabilityExecutionReceipt:
        operation_hash = canonical_sha256({"capability": capability_id, "payload": payload})

        registration = self._registrations.get(capability_id)
        if registration is None:
            return self._refused(
                capability_id,
                operation_hash,
                mission_id,
                payload,
                f"Capability nieznane brokerowi: {capability_id}",
            )
        if capability_id not in allowed_tools:
            return self._refused(
                capability_id,
                operation_hash,
                mission_id,
                payload,
                f"Capability spoza allowed_tools skilla: {capability_id}",
            )
        matrix = self._matrix()
        if capability_id not in matrix or not matrix.is_backed(capability_id):
            return self._refused(
                capability_id,
                operation_hash,
                mission_id,
                payload,
                f"Capability nie ma backingu w macierzy: {capability_id}",
            )
        # Mission linkage must survive the successful path, not only refusals:
        # a receipt that cannot be tied back to its mission is not evidence of
        # anything. A payload that names a *different* mission is refused rather
        # than silently rebound, because that would misattribute the evidence.
        declared = payload.get("mission_id")
        if mission_id is not None and declared is not None and declared != mission_id:
            return self._refused(
                capability_id,
                operation_hash,
                mission_id,
                payload,
                f"Żądanie deklaruje inną misję niż broker: {declared!r} != {mission_id!r}",
            )
        if mission_id is not None and declared is None:
            payload = {**payload, "mission_id": mission_id}

        try:
            request = registration.request_model.model_validate(payload)
        except ValidationError as exc:
            return self._refused(
                capability_id,
                operation_hash,
                mission_id,
                payload,
                f"Żądanie nie spełnia kontraktu {registration.request_model.__name__}: "
                f"{exc.error_count()} błędów",
            )

        receipt = registration.executor.execute(request)
        if receipt.capability_id != capability_id:
            raise BrokerError(
                f"Executor zwrócił receipt dla {receipt.capability_id!r}, oczekiwano {capability_id!r}"
            )
        return receipt

    def _refused(
        self,
        capability_id: str,
        operation_hash: str,
        mission_id: str | None,
        payload: dict[str, JsonValue],
        reason: str,
    ) -> CapabilityExecutionReceipt:
        """A refusal is evidence too, so it comes back as a typed receipt."""
        source_state: dict[str, JsonValue] = {
            "capability_id": capability_id,
            "registered_capabilities": list(self.capabilities),
        }
        target_state: dict[str, JsonValue] = {"dispatched": False}
        return CapabilityExecutionReceipt(
            capability_id=capability_id if len(capability_id) >= 3 else "broker.refusal",
            operation_id=new_operation_id(),
            operation_hash=operation_hash,
            mission_id=mission_id,
            executor_identity=self.identity,
            verifier_identity=None,
            request_fingerprint=canonical_sha256(payload),
            source_state=source_state,
            target_state=target_state,
            execution_performed=False,
            postcondition_verified=False,
            result="BLOCKED",
            failure_reason=reason,
            evidence_digest=canonical_sha256({"source": source_state, "target": target_state}),
            verification_method="broker-precondition",
            exact_assertion="Broker odmówił zanim jakikolwiek executor został wywołany.",
        )


def default_registrations() -> tuple[CapabilityRegistration, ...]:
    """Every capability the broker knows how to dispatch.

    The deployment entries are registered deliberately even though they are
    UNBACKED: registration is what the broker *can* route, backing is what it
    is *allowed* to route, and keeping the two separate is what lets the
    matrix refuse them at runtime instead of them simply being absent.
    """
    return (
        CapabilityRegistration("repository.write", RepositoryWriteRequest, RepositoryWriteExecutor()),
        CapabilityRegistration("shell.run", ProcessRunRequest, ProcessRunExecutor()),
        CapabilityRegistration("health.check", HealthCheckRequest, HealthCheckExecutor()),
        CapabilityRegistration("database.migrate", MigrationRequest, DatabaseMigrateExecutor()),
        CapabilityRegistration("metrics.read", MetricsReadRequest, MetricsReadExecutor()),
        CapabilityRegistration("deploy.preview", DeploymentRequest, DeployPreviewExecutor()),
        CapabilityRegistration("deploy.production", DeploymentRequest, DeployProductionExecutor()),
    )
