"""``health.check`` -- real HTTP/HTTPS probing for Runtime v2.

A health check is the one capability where "it looked fine" is most tempting
and least acceptable. Nothing here is inferred: the probe performs a real
request, measures real latency, reads a bounded slice of the real body, and an
independent evaluator then decides PASS or FAIL against the contract the
request declared. A model may not describe a service as healthy; only an
observed response can.

TLS verification is on by default and turning it off is both explicit and
recorded in the receipt, so a green check obtained by disabling verification
can never be mistaken for one obtained honestly.
"""

from __future__ import annotations

import json
import ssl
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from typing import Protocol
from urllib.parse import urlparse

from pydantic import Field, JsonValue, field_validator, model_validator

from app.runtime_v2.capabilities.contracts import (
    CapabilityExecutionError,
    CapabilityExecutionReceipt,
    canonical_sha256,
    content_sha256,
    new_operation_id,
)
from app.runtime_v2.contracts import StrictModel

CAPABILITY_ID = "health.check"

HEALTH_MAX_TIMEOUT_SECONDS = 120.0
HEALTH_MAX_RETRIES = 10
HEALTH_MAX_RESPONSE_BYTES = 1_048_576
HEALTH_DEFAULT_RESPONSE_BYTES = 65_536
ALLOWED_SCHEMES: frozenset[str] = frozenset({"http", "https"})


class HealthCheckError(CapabilityExecutionError):
    """Base failure for health probing. Always fail-closed."""


class HealthTargetError(HealthCheckError):
    """The declared target is not a probeable http/https URL."""


class HealthCheckRequest(StrictModel):
    target_url: str = Field(min_length=8)
    expected_status_codes: list[int] = Field(default_factory=lambda: [200], min_length=1)
    timeout_seconds: float = 10.0
    retries: int = 0
    retry_delay_seconds: float = 0.0
    expected_body_contains: str | None = None
    expected_json_fields: dict[str, JsonValue] | None = None
    max_response_bytes: int = HEALTH_DEFAULT_RESPONSE_BYTES
    verify_tls: bool = True
    mission_id: str | None = Field(default=None, min_length=3)
    idempotency_key: str = Field(min_length=8, max_length=128)

    @field_validator("target_url")
    @classmethod
    def probeable_url(cls, value: str) -> str:
        parsed = urlparse(value)
        if parsed.scheme not in ALLOWED_SCHEMES:
            raise ValueError(f"health.check obsługuje wyłącznie http/https: {parsed.scheme or 'brak'}")
        if not parsed.hostname:
            raise ValueError("health.check wymaga hosta w URL")
        return value

    @field_validator("timeout_seconds")
    @classmethod
    def bounded_timeout(cls, value: float) -> float:
        if value <= 0:
            raise ValueError("timeout_seconds musi być większe od zera")
        if value > HEALTH_MAX_TIMEOUT_SECONDS:
            raise ValueError(f"timeout_seconds przekracza twardy limit {HEALTH_MAX_TIMEOUT_SECONDS}s")
        return value

    @field_validator("retries")
    @classmethod
    def bounded_retries(cls, value: int) -> int:
        if value < 0:
            raise ValueError("retries nie może być ujemne")
        if value > HEALTH_MAX_RETRIES:
            raise ValueError(f"retries przekracza twardy limit {HEALTH_MAX_RETRIES}")
        return value

    @field_validator("max_response_bytes")
    @classmethod
    def bounded_response(cls, value: int) -> int:
        if value <= 0:
            raise ValueError("max_response_bytes musi być większe od zera")
        if value > HEALTH_MAX_RESPONSE_BYTES:
            raise ValueError(f"max_response_bytes przekracza twardy limit {HEALTH_MAX_RESPONSE_BYTES}")
        return value

    @model_validator(mode="after")
    def retry_delay_is_sane(self) -> HealthCheckRequest:
        if self.retry_delay_seconds < 0:
            raise ValueError("retry_delay_seconds nie może być ujemne")
        if self.retry_delay_seconds > HEALTH_MAX_TIMEOUT_SECONDS:
            raise ValueError("retry_delay_seconds przekracza twardy limit")
        return self

    def fingerprint(self) -> str:
        return canonical_sha256(self.model_dump(mode="json"))


class HealthTransport(Protocol):
    """Seam for the actual request, so tests can drive a real local server."""

    def __call__(self, request: HealthCheckRequest) -> dict[str, JsonValue]: ...


def _tls_context(verify_tls: bool) -> ssl.SSLContext | None:
    if verify_tls:
        return ssl.create_default_context()
    # Explicit, narrow and recorded in the receipt. Never the default.
    context = ssl.create_default_context()
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE
    return context


def default_health_transport(request: HealthCheckRequest) -> dict[str, JsonValue]:
    """Perform one real HTTP/HTTPS request and report only what was observed.

    Redirects are not followed: a redirect would silently move the probe to a
    host the request never declared, and a health check that reports on a
    different target than it was asked about is worse than no check.
    """
    probe = urllib.request.Request(request.target_url, method="GET")
    opener = urllib.request.build_opener(
        urllib.request.HTTPSHandler(context=_tls_context(request.verify_tls)),
        _NoRedirect(),
        urllib.request.ProxyHandler({}),
    )
    started = time.monotonic()
    try:
        with opener.open(probe, timeout=request.timeout_seconds) as response:
            body = response.read(request.max_response_bytes)
            latency_ms = (time.monotonic() - started) * 1000.0
            return {
                "reached": True,
                "status_code": int(response.status),
                "latency_ms": latency_ms,
                "body": body.decode("utf-8", errors="replace"),
                "body_sha256": content_sha256(body),
                "body_bytes": len(body),
                "transport_error": None,
            }
    except urllib.error.HTTPError as exc:
        body = exc.read(request.max_response_bytes)
        return {
            "reached": True,
            "status_code": int(exc.code),
            "latency_ms": (time.monotonic() - started) * 1000.0,
            "body": body.decode("utf-8", errors="replace"),
            "body_sha256": content_sha256(body),
            "body_bytes": len(body),
            "transport_error": None,
        }
    except (urllib.error.URLError, OSError, ValueError) as exc:
        return {
            "reached": False,
            "status_code": None,
            "latency_ms": (time.monotonic() - started) * 1000.0,
            "body": "",
            "body_sha256": content_sha256(b""),
            "body_bytes": 0,
            "transport_error": f"{type(exc).__name__}: {exc}",
        }


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *_args: object, **_kwargs: object) -> None:
        return None


VerifierResult = tuple[bool, dict[str, JsonValue], str | None]
HealthEvaluator = Callable[[HealthCheckRequest, dict[str, JsonValue]], VerifierResult]


def default_health_evaluator(
    request: HealthCheckRequest, observation: dict[str, JsonValue]
) -> VerifierResult:
    """Decide PASS/FAIL from the observation alone.

    Receives no opinion from the transport about whether things went well --
    only what came back on the wire.
    """
    observed: dict[str, JsonValue] = {
        "status_code": observation.get("status_code"),
        "latency_ms": observation.get("latency_ms"),
        "body_sha256": observation.get("body_sha256"),
    }
    if not observation.get("reached"):
        return False, observed, f"Nie osiągnięto celu: {observation.get('transport_error')}"
    status = observation.get("status_code")
    if status not in request.expected_status_codes:
        return False, observed, f"Nieoczekiwany status HTTP: {status}"
    body = str(observation.get("body") or "")
    if request.expected_body_contains is not None and request.expected_body_contains not in body:
        return False, observed, "Treść odpowiedzi nie zawiera oczekiwanego fragmentu"
    if request.expected_json_fields is not None:
        try:
            payload = json.loads(body)
        except json.JSONDecodeError:
            return False, observed, "Odpowiedź nie jest poprawnym JSON-em"
        if not isinstance(payload, dict):
            return False, observed, "Odpowiedź JSON nie jest obiektem"
        for key, expected in request.expected_json_fields.items():
            if payload.get(key) != expected:
                return False, observed, f"Pole JSON {key} nie zgadza się z kontraktem"
    return True, observed, None


class HealthCheckExecutor:
    """Fail-closed executor for ``health.check``."""

    identity = "osa-runtime:health-check-executor:v1"
    verifier_identity = "osa-runtime:health-check-response-evaluator:v1"
    capability_id = CAPABILITY_ID

    def __init__(
        self,
        transport: HealthTransport = default_health_transport,
        evaluator: HealthEvaluator = default_health_evaluator,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.transport = transport
        self.evaluator = evaluator
        self.sleep = sleep

    def execute(self, request: HealthCheckRequest) -> CapabilityExecutionReceipt:
        operation_id = new_operation_id()
        operation_hash = canonical_sha256(
            {"capability": CAPABILITY_ID, "request": request.model_dump(mode="json")}
        )
        source_state: dict[str, JsonValue] = {
            "target_url": request.target_url,
            "expected_status_codes": list(request.expected_status_codes),
            "verify_tls": request.verify_tls,
            "tls_verification_disabled": not request.verify_tls,
            "retries": request.retries,
        }

        attempts: list[JsonValue] = []
        verified = False
        observed: dict[str, JsonValue] = {}
        failure: str | None = None
        for attempt in range(request.retries + 1):
            if attempt:
                self.sleep(request.retry_delay_seconds)
            observation = self.transport(request)
            verified, observed, failure = self.evaluator(request, observation)
            attempts.append(
                {
                    "attempt": attempt + 1,
                    "reached": observation.get("reached"),
                    "status_code": observation.get("status_code"),
                    "latency_ms": observation.get("latency_ms"),
                    "verified": verified,
                    "failure_reason": failure,
                }
            )
            if verified:
                break

        target_state: dict[str, JsonValue] = {
            "attempts": attempts,
            "attempts_made": len(attempts),
            "observed": observed,
        }
        return CapabilityExecutionReceipt(
            capability_id=CAPABILITY_ID,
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
            failure_reason=None if verified else (failure or "Health check nie przeszedł"),
            evidence_digest=canonical_sha256({"source": source_state, "target": target_state}),
            verification_method="observed-http-response-against-declared-contract",
            exact_assertion=(
                "Status HTTP, opcjonalny fragment treści i opcjonalne pola JSON sprawdzone wobec "
                "kontraktu żądania na realnie odebranej odpowiedzi; przekierowania nie są śledzone."
            ),
        )
