"""``deploy.preview`` and ``deploy.production`` -- provider-neutral deployment.

Two capabilities, deliberately not one. Production is not preview with a flag:
it is a separate executor with an approval gate that preview does not have, so
there is no code path on which a preview-shaped request reaches production.

Nothing here is vendor-specific. A provider registry accepts adapters (Vercel,
a container runner, anything) and ships empty, because this repository has no
deployment credentials and pretending otherwise would be the lie this layer
exists to prevent.

Three rules make a deployment verifiable rather than merely reported:

* the source revision is explicit -- a request deploys a named commit, never
  "whatever is currently there";
* the provider must hand back the same revision it was asked to deploy, and a
  mismatch fails even when the provider calls it a success;
* health verification is mandatory. A deployment with no post-deploy health
  proof cannot reach PASS, because "the provider said OK" is a claim.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Literal, Protocol

from pydantic import Field, JsonValue, field_validator

from app.runtime_v2.capabilities.contracts import (
    CapabilityExecutionError,
    CapabilityExecutionReceipt,
    canonical_sha256,
    new_operation_id,
)
from app.runtime_v2.capabilities.health import (
    HealthCheckExecutor,
    HealthCheckRequest,
)
from app.runtime_v2.contracts import StrictModel

PREVIEW_CAPABILITY_ID = "deploy.preview"
PRODUCTION_CAPABILITY_ID = "deploy.production"


class DeploymentError(CapabilityExecutionError):
    """Base failure for deployment. Always fail-closed."""


class DeploymentProviderUnavailable(DeploymentError):
    """No provider is registered, or it does not serve the requested environment."""


class DeploymentApprovalError(DeploymentError):
    """Production approval is missing, denied, expired, replayed or mis-bound."""


class DeploymentContractError(DeploymentError):
    """A provider returned something inconsistent with what was requested."""


class DeploymentTarget(StrictModel):
    environment: str = Field(min_length=2, max_length=40)
    identifier: str = Field(min_length=1, max_length=200)


class DeploymentApproval(StrictModel):
    """Bound to the exact operation. Every field is part of what was approved."""

    token: str = Field(min_length=8)
    actor_id: str = Field(min_length=1)
    operation_hash: str = Field(min_length=64, max_length=64)
    environment: str = Field(min_length=2, max_length=40)
    target_identifier: str = Field(min_length=1)
    source_commit_sha: str = Field(min_length=7, max_length=64)


class DeploymentRequest(StrictModel):
    provider_id: str = Field(min_length=1, max_length=100)
    target: DeploymentTarget
    source_commit_sha: str = Field(min_length=7, max_length=64)
    reason: str = Field(min_length=3)
    health_check: HealthCheckRequest
    approval: DeploymentApproval | None = None
    mission_id: str | None = Field(default=None, min_length=3)
    idempotency_key: str = Field(min_length=8, max_length=128)

    @field_validator("source_commit_sha")
    @classmethod
    def hex_sha(cls, value: str) -> str:
        if not all(char in "0123456789abcdefABCDEF" for char in value):
            raise ValueError("source_commit_sha musi być szesnastkowe")
        return value

    def fingerprint(self) -> str:
        return canonical_sha256(self.model_dump(mode="json"))


class DeploymentResult(StrictModel):
    """What a provider reports. Checked, never believed."""

    deployment_id: str = Field(min_length=1)
    provider: str = Field(min_length=1)
    environment: str = Field(min_length=2)
    target_identifier: str = Field(min_length=1)
    source_commit_sha: str = Field(min_length=7, max_length=64)
    status: Literal["SUCCEEDED", "FAILED", "IN_PROGRESS"]
    url: str | None = None
    rollback_reference: str | None = None


class DeploymentProvider(Protocol):
    provider_id: str

    def supports_environment(self, environment: str) -> bool: ...

    def deploy(self, request: DeploymentRequest) -> DeploymentResult: ...


class DeploymentProviderRegistry:
    """Explicit registry. Ships empty: this repository has no deploy credentials."""

    def __init__(self) -> None:
        self._providers: dict[str, DeploymentProvider] = {}

    def register(self, provider: DeploymentProvider) -> None:
        if provider.provider_id in self._providers:
            raise DeploymentError(f"Provider deploymentu już zarejestrowany: {provider.provider_id}")
        self._providers[provider.provider_id] = provider

    def get(self, provider_id: str, environment: str) -> DeploymentProvider:
        try:
            provider = self._providers[provider_id]
        except KeyError as exc:
            raise DeploymentProviderUnavailable(
                f"Brak skonfigurowanego providera deploymentu: {provider_id}"
            ) from exc
        if not provider.supports_environment(environment):
            raise DeploymentProviderUnavailable(
                f"Provider {provider_id} nie obsługuje środowiska {environment}"
            )
        return provider

    @property
    def provider_ids(self) -> tuple[str, ...]:
        return tuple(sorted(self._providers))


ApprovalValidator = Callable[[DeploymentRequest], tuple[bool, str | None]]


def deny_without_validator(_request: DeploymentRequest) -> tuple[bool, str | None]:
    """Default production approval validator: refuse."""
    return False, "Brak walidatora approval -- deploy.production odmawia domyślnie"


def check_result_consistency(request: DeploymentRequest, result: DeploymentResult) -> str | None:
    """Does the provider's report describe the deployment that was asked for?"""
    if result.provider != request.provider_id:
        return f"Provider zwrócił cudzą tożsamość: {result.provider!r}"
    if result.environment != request.target.environment:
        return f"Provider wdrożył inne środowisko: {result.environment!r}"
    if result.target_identifier != request.target.identifier:
        return f"Provider wdrożył inny cel: {result.target_identifier!r}"
    if result.source_commit_sha.lower() != request.source_commit_sha.lower():
        return (
            f"Provider wdrożył inną rewizję: {result.source_commit_sha!r} zamiast "
            f"{request.source_commit_sha!r}"
        )
    if result.status != "SUCCEEDED":
        return f"Status wdrożenia nie jest sukcesem: {result.status}"
    return None


class _DeploymentExecutorBase:
    """Shared machinery. Neither subclass may skip health verification."""

    capability_id: str
    identity: str
    verifier_identity: str

    def __init__(
        self,
        registry: DeploymentProviderRegistry | None = None,
        health_executor: HealthCheckExecutor | None = None,
    ) -> None:
        self.registry = registry or DeploymentProviderRegistry()
        # Reused through its public interface rather than reimplemented: health
        # proof must be the same evidence everywhere it is required.
        self.health_executor = health_executor or HealthCheckExecutor()

    def _gate(self, request: DeploymentRequest) -> None:
        """Hook for capability-specific preconditions. Preview has none."""

    def execute(self, request: DeploymentRequest) -> CapabilityExecutionReceipt:
        operation_id = new_operation_id()
        operation_hash = canonical_sha256(
            {"capability": self.capability_id, "request": request.model_dump(mode="json")}
        )
        source_state: dict[str, JsonValue] = {
            "provider_id": request.provider_id,
            "environment": request.target.environment,
            "target_identifier": request.target.identifier,
            "source_commit_sha": request.source_commit_sha,
            "registered_providers": list(self.registry.provider_ids),
        }

        try:
            self._gate(request)
            provider = self.registry.get(request.provider_id, request.target.environment)
            result = provider.deploy(request)
            inconsistency = check_result_consistency(request, result)
            if inconsistency:
                raise DeploymentContractError(inconsistency)
        except DeploymentError as exc:
            return self._blocked(request, operation_id, operation_hash, source_state, str(exc))

        health = self.health_executor.execute(request.health_check)
        verified = health.result == "PASS"
        target_state: dict[str, JsonValue] = {
            "deployment": result.model_dump(mode="json"),
            "health_receipt": health.model_dump(mode="json"),
            "health_verified": verified,
        }
        return CapabilityExecutionReceipt(
            capability_id=self.capability_id,
            operation_id=operation_id,
            operation_hash=operation_hash,
            mission_id=request.mission_id,
            executor_identity=self.identity,
            verifier_identity=self.verifier_identity,
            request_fingerprint=request.fingerprint(),
            source_state=source_state,
            target_state=target_state,
            execution_performed=True,
            postcondition_verified=verified,
            result="PASS" if verified else "FAIL",
            failure_reason=(
                None
                if verified
                else f"Weryfikacja zdrowia po wdrożeniu nie przeszła: {health.failure_reason}"
            ),
            evidence_digest=canonical_sha256({"source": source_state, "target": target_state}),
            rollback_reference=result.rollback_reference,
            verification_method="provider-result-consistency-plus-independent-health-probe",
            exact_assertion=(
                "Provider zwrócił tę samą rewizję, środowisko i cel, o które proszono, status to "
                "SUCCEEDED, a środowisko przeszło niezależną sondę zdrowia po wdrożeniu."
            ),
        )

    def _blocked(
        self,
        request: DeploymentRequest,
        operation_id: str,
        operation_hash: str,
        source_state: dict[str, JsonValue],
        reason: str,
    ) -> CapabilityExecutionReceipt:
        target_state: dict[str, JsonValue] = {"deployed": False, "health_verified": False}
        return CapabilityExecutionReceipt(
            capability_id=self.capability_id,
            operation_id=operation_id,
            operation_hash=operation_hash,
            mission_id=request.mission_id,
            executor_identity=self.identity,
            verifier_identity=None,
            request_fingerprint=request.fingerprint(),
            source_state=source_state,
            target_state=target_state,
            execution_performed=False,
            postcondition_verified=False,
            result="BLOCKED",
            failure_reason=reason,
            evidence_digest=canonical_sha256({"source": source_state, "target": target_state}),
            verification_method="fail-closed-precondition",
            exact_assertion="Wdrożenie odrzucone zanim provider cokolwiek zrobił.",
        )


class DeployPreviewExecutor(_DeploymentExecutorBase):
    """Reversible preview deployment. No approval gate, health proof still mandatory."""

    capability_id = PREVIEW_CAPABILITY_ID
    identity = "osa-runtime:deploy-preview-executor:v1"
    verifier_identity = "osa-runtime:deployment-health-postcondition-verifier:v1"


class DeployProductionExecutor(_DeploymentExecutorBase):
    """Production deployment. Strictly gated -- never an alias of preview."""

    capability_id = PRODUCTION_CAPABILITY_ID
    identity = "osa-runtime:deploy-production-executor:v1"
    verifier_identity = "osa-runtime:deployment-health-postcondition-verifier:v1"

    def __init__(
        self,
        registry: DeploymentProviderRegistry | None = None,
        health_executor: HealthCheckExecutor | None = None,
        approval_validator: ApprovalValidator = deny_without_validator,
    ) -> None:
        super().__init__(registry=registry, health_executor=health_executor)
        self.approval_validator = approval_validator

    def _gate(self, request: DeploymentRequest) -> None:
        approval = request.approval
        if approval is None:
            raise DeploymentApprovalError("deploy.production wymaga approval -- brak w żądaniu")
        # Binding is checked here, before the validator, so a token that is
        # perfectly valid for a *different* deployment cannot be replayed onto
        # this one.
        if approval.environment != request.target.environment:
            raise DeploymentApprovalError(f"Approval dotyczy innego środowiska: {approval.environment!r}")
        if approval.target_identifier != request.target.identifier:
            raise DeploymentApprovalError(f"Approval dotyczy innego celu: {approval.target_identifier!r}")
        if approval.source_commit_sha.lower() != request.source_commit_sha.lower():
            raise DeploymentApprovalError(f"Approval dotyczy innej rewizji: {approval.source_commit_sha!r}")
        granted, denial = self.approval_validator(request)
        if not granted:
            raise DeploymentApprovalError(denial or "Approval odrzucone")
