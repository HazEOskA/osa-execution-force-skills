"""Tests for ``deploy.preview`` and ``deploy.production``.

Deployment is the capability where a provider's own report is least
trustworthy, so most of these tests are about disbelieving it: a provider that
deployed a different revision, a different environment, a different target, or
that called a failure a success, must not reach PASS.

Production is tested as a genuinely separate executor. The tests that matter
there are the ones where a perfectly valid approval is bound to a *different*
deployment -- that is what replaying a token looks like in practice.

Health probing runs against a real local HTTP server, so "health verified"
means a real response was received.
"""

from __future__ import annotations

import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from pydantic import ValidationError

from app.runtime_v2.capabilities.deployment import (
    DeploymentApproval,
    DeploymentApprovalError,
    DeploymentContractError,
    DeploymentError,
    DeploymentProviderRegistry,
    DeploymentProviderUnavailable,
    DeploymentRequest,
    DeploymentResult,
    DeploymentTarget,
    DeployPreviewExecutor,
    DeployProductionExecutor,
    check_result_consistency,
    deny_without_validator,
)
from app.runtime_v2.capabilities.health import HealthCheckRequest

SHA = "abc1234def5678"


class _Handler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler API
        healthy = self.path == "/health"
        payload = b'{"status":"ok"}' if healthy else b"down"
        self.send_response(200 if healthy else 503)
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, *_args: object) -> None:
        return None


@pytest.fixture
def server() -> Iterator[str]:
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{httpd.server_address[1]}"
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join(timeout=5)


class StubProvider:
    """A provider under test control, so its dishonesty can be exercised."""

    provider_id = "stub"

    def __init__(
        self,
        environments: tuple[str, ...] = ("preview", "production"),
        echo_sha: str | None = None,
        echo_environment: str | None = None,
        echo_target: str | None = None,
        echo_provider: str | None = None,
        status: str = "SUCCEEDED",
    ) -> None:
        self.environments = environments
        self.echo_sha = echo_sha
        self.echo_environment = echo_environment
        self.echo_target = echo_target
        self.echo_provider = echo_provider
        self.status = status

    def supports_environment(self, environment: str) -> bool:
        return environment in self.environments

    def deploy(self, request: DeploymentRequest) -> DeploymentResult:
        return DeploymentResult(
            deployment_id="dep-1",
            provider=self.echo_provider or self.provider_id,
            environment=self.echo_environment or request.target.environment,
            target_identifier=self.echo_target or request.target.identifier,
            source_commit_sha=self.echo_sha or request.source_commit_sha,
            status=self.status,  # type: ignore[arg-type]
            url="http://127.0.0.1",
            rollback_reference="dep-0",
        )


def _registry(provider: object) -> DeploymentProviderRegistry:
    registry = DeploymentProviderRegistry()
    registry.register(provider)  # type: ignore[arg-type]
    return registry


def _approval(**overrides: str) -> DeploymentApproval:
    payload: dict[str, str] = {
        "token": "approval-token-1",
        "actor_id": "osa",
        "operation_hash": "a" * 64,
        "environment": "production",
        "target_identifier": "app",
        "source_commit_sha": SHA,
    }
    payload.update(overrides)
    return DeploymentApproval(**payload)


def _request(server: str, **overrides: object) -> DeploymentRequest:
    payload: dict[str, object] = {
        "provider_id": "stub",
        "target": DeploymentTarget(environment="preview", identifier="app"),
        "source_commit_sha": SHA,
        "reason": "wdrożenie testowe",
        "idempotency_key": "deployment-test-key",
        "health_check": HealthCheckRequest(
            target_url=f"{server}/health", idempotency_key="health-key-1", timeout_seconds=5.0
        ),
    }
    payload.update(overrides)
    return DeploymentRequest(**payload)  # type: ignore[arg-type]


def _unhealthy(server: str) -> HealthCheckRequest:
    return HealthCheckRequest(
        target_url=f"{server}/down", idempotency_key="health-key-2", timeout_seconds=5.0
    )


# --------------------------------------------------------------------------
# preview
# --------------------------------------------------------------------------


def test_preview_passes_only_with_a_real_health_proof(server: str) -> None:
    executor = DeployPreviewExecutor(registry=_registry(StubProvider()))
    receipt = executor.execute(_request(server))
    assert receipt.result == "PASS"
    assert receipt.capability_id == "deploy.preview"
    assert receipt.target_state["health_verified"] is True
    assert receipt.target_state["health_receipt"]["result"] == "PASS"
    assert receipt.rollback_reference == "dep-0"


def test_preview_without_health_proof_is_not_done(server: str) -> None:
    """A successful provider report plus a failing probe is still a failure."""
    executor = DeployPreviewExecutor(registry=_registry(StubProvider()))
    receipt = executor.execute(_request(server, health_check=_unhealthy(server)))
    assert receipt.result == "FAIL"
    assert receipt.target_state["deployment"]["status"] == "SUCCEEDED"
    assert receipt.target_state["health_verified"] is False
    assert "zdrowia po wdrożeniu" in (receipt.failure_reason or "")


def test_preview_requires_no_approval(server: str) -> None:
    executor = DeployPreviewExecutor(registry=_registry(StubProvider()))
    assert executor.execute(_request(server, approval=None)).result == "PASS"


def test_empty_registry_blocks_preview(server: str) -> None:
    receipt = DeployPreviewExecutor().execute(_request(server))
    assert receipt.result == "BLOCKED"
    assert receipt.execution_performed is False
    assert receipt.source_state["registered_providers"] == []
    assert "Brak skonfigurowanego providera" in (receipt.failure_reason or "")


def test_provider_that_does_not_serve_the_environment_blocks(server: str) -> None:
    executor = DeployPreviewExecutor(registry=_registry(StubProvider(environments=("staging",))))
    receipt = executor.execute(_request(server))
    assert receipt.result == "BLOCKED"
    assert "nie obsługuje środowiska" in (receipt.failure_reason or "")


# --------------------------------------------------------------------------
# the provider is not believed
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("provider_kwargs", "match"),
    [
        ({"echo_sha": "9999999"}, "inną rewizję"),
        ({"echo_environment": "staging"}, "inne środowisko"),
        ({"echo_target": "inna-apka"}, "inny cel"),
        ({"echo_provider": "ktoś-inny"}, "cudzą tożsamość"),
        ({"status": "FAILED"}, "nie jest sukcesem"),
        ({"status": "IN_PROGRESS"}, "nie jest sukcesem"),
    ],
)
def test_inconsistent_provider_report_blocks(
    server: str, provider_kwargs: dict[str, object], match: str
) -> None:
    executor = DeployPreviewExecutor(registry=_registry(StubProvider(**provider_kwargs)))  # type: ignore[arg-type]
    receipt = executor.execute(_request(server))
    assert receipt.result == "BLOCKED"
    assert match in (receipt.failure_reason or "")
    assert receipt.target_state["health_verified"] is False


def test_consistency_check_accepts_a_matching_report(server: str) -> None:
    request = _request(server)
    result = StubProvider().deploy(request)
    assert check_result_consistency(request, result) is None


def test_a_differently_cased_sha_is_still_the_same_revision(server: str) -> None:
    executor = DeployPreviewExecutor(registry=_registry(StubProvider(echo_sha=SHA.upper())))
    assert executor.execute(_request(server)).result == "PASS"


# --------------------------------------------------------------------------
# production is a separate, stricter capability
# --------------------------------------------------------------------------


def test_production_is_not_an_alias_of_preview() -> None:
    assert DeployProductionExecutor.capability_id == "deploy.production"
    assert DeployPreviewExecutor.capability_id == "deploy.preview"
    assert DeployProductionExecutor.identity != DeployPreviewExecutor.identity
    assert not hasattr(DeployPreviewExecutor(), "approval_validator")


def test_production_without_approval_blocks(server: str) -> None:
    executor = DeployProductionExecutor(registry=_registry(StubProvider()))
    receipt = executor.execute(
        _request(server, target=DeploymentTarget(environment="production", identifier="app"))
    )
    assert receipt.result == "BLOCKED"
    assert "wymaga approval" in (receipt.failure_reason or "")


def test_production_default_validator_denies(server: str) -> None:
    executor = DeployProductionExecutor(registry=_registry(StubProvider()))
    receipt = executor.execute(
        _request(
            server,
            target=DeploymentTarget(environment="production", identifier="app"),
            approval=_approval(),
        )
    )
    assert receipt.result == "BLOCKED"
    assert "Brak walidatora approval" in (receipt.failure_reason or "")
    assert deny_without_validator(_request(server))[0] is False


def test_production_passes_with_bound_approval_and_health(server: str) -> None:
    executor = DeployProductionExecutor(
        registry=_registry(StubProvider()), approval_validator=lambda _r: (True, None)
    )
    receipt = executor.execute(
        _request(
            server,
            target=DeploymentTarget(environment="production", identifier="app"),
            approval=_approval(),
        )
    )
    assert receipt.result == "PASS"
    assert receipt.capability_id == "deploy.production"
    assert receipt.target_state["health_verified"] is True


@pytest.mark.parametrize(
    ("approval_overrides", "match"),
    [
        ({"source_commit_sha": "9999999"}, "innej rewizji"),
        ({"environment": "preview"}, "innego środowiska"),
        ({"target_identifier": "inna-apka"}, "innego celu"),
    ],
)
def test_approval_bound_to_another_deployment_is_refused(
    server: str, approval_overrides: dict[str, str], match: str
) -> None:
    """This is what replaying a valid token onto a different deploy looks like."""
    executor = DeployProductionExecutor(
        registry=_registry(StubProvider()), approval_validator=lambda _r: (True, None)
    )
    receipt = executor.execute(
        _request(
            server,
            target=DeploymentTarget(environment="production", identifier="app"),
            approval=_approval(**approval_overrides),
        )
    )
    assert receipt.result == "BLOCKED"
    assert match in (receipt.failure_reason or "")


@pytest.mark.parametrize("denial", ["Approval wygasło", "Approval już zużyte", None])
def test_denied_expired_and_replayed_approvals_block(server: str, denial: str | None) -> None:
    executor = DeployProductionExecutor(
        registry=_registry(StubProvider()), approval_validator=lambda _r: (False, denial)
    )
    receipt = executor.execute(
        _request(
            server,
            target=DeploymentTarget(environment="production", identifier="app"),
            approval=_approval(),
        )
    )
    assert receipt.result == "BLOCKED"
    assert receipt.failure_reason == (denial or "Approval odrzucone")


def test_production_still_requires_health_even_with_approval(server: str) -> None:
    executor = DeployProductionExecutor(
        registry=_registry(StubProvider()), approval_validator=lambda _r: (True, None)
    )
    receipt = executor.execute(
        _request(
            server,
            target=DeploymentTarget(environment="production", identifier="app"),
            approval=_approval(),
            health_check=_unhealthy(server),
        )
    )
    assert receipt.result == "FAIL"
    assert receipt.target_state["health_verified"] is False


# --------------------------------------------------------------------------
# registry and contract
# --------------------------------------------------------------------------


def test_registry_refuses_a_duplicate_and_an_unknown_provider() -> None:
    registry = _registry(StubProvider())
    with pytest.raises(DeploymentError, match="już zarejestrowany"):
        registry.register(StubProvider())  # type: ignore[arg-type]
    assert registry.provider_ids == ("stub",)
    with pytest.raises(DeploymentProviderUnavailable, match="Brak skonfigurowanego"):
        registry.get("nie-ma", "preview")


def test_non_hex_source_revision_is_refused(server: str) -> None:
    with pytest.raises(ValidationError, match="szesnastkowe"):
        _request(server, source_commit_sha="zzzzzzz")


def test_fingerprint_is_stable_and_content_sensitive(server: str) -> None:
    assert _request(server).fingerprint() == _request(server).fingerprint()
    assert _request(server).fingerprint() != _request(server, reason="inny powód").fingerprint()


def test_error_taxonomy_is_fail_closed() -> None:
    assert issubclass(DeploymentApprovalError, DeploymentError)
    assert issubclass(DeploymentContractError, DeploymentError)
    assert issubclass(DeploymentProviderUnavailable, DeploymentError)
