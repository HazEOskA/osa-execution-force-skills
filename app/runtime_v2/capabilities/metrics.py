"""``metrics.read`` -- provider-neutral, read-only measurement.

The failure mode this module exists to prevent is a model narrating numbers.
Latency, uptime, error rate, SLO attainment, cost and throughput are exactly
the values an agent is most tempted to supply from prior expectation, so
nothing here can produce a value that a provider did not measure. There is no
default provider and no fallback: an unknown or unconfigured provider is
``UNAVAILABLE`` and blocks, never a plausible-looking zero.

The registry ships empty. This repository has no external observability
backend (Prometheus, Datadog, CloudWatch), and pretending otherwise would be
the same lie in a different place. What it does ship is one provider that
measures real facts about the repository itself through real ``git`` calls --
narrow on purpose, but measured rather than imagined.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timedelta
from pathlib import Path
from typing import Protocol

from pydantic import Field, JsonValue, field_validator

from app.runtime_v2.capabilities.contracts import (
    CapabilityExecutionError,
    CapabilityExecutionReceipt,
    canonical_sha256,
    new_operation_id,
    resolve_workspace,
    run_git,
    utc_now,
)
from app.runtime_v2.contracts import StrictModel

CAPABILITY_ID = "metrics.read"

METRICS_MAX_WINDOW_SECONDS = 30 * 24 * 3600
METRICS_MAX_SAMPLES = 10_000


class MetricsError(CapabilityExecutionError):
    """Base failure for metrics reading. Always fail-closed."""


class MetricsProviderUnavailable(MetricsError):
    """No provider is registered under the requested id."""


class MetricsContractError(MetricsError):
    """A provider returned something that does not satisfy the query."""


class MetricSample(StrictModel):
    timestamp: datetime
    value: float


class MetricQuery(StrictModel):
    metric_name: str = Field(min_length=1, max_length=200)
    window_seconds: int = 3600

    @field_validator("window_seconds")
    @classmethod
    def bounded_window(cls, value: int) -> int:
        if value <= 0:
            raise ValueError("window_seconds musi być większe od zera")
        if value > METRICS_MAX_WINDOW_SECONDS:
            raise ValueError(f"window_seconds przekracza twardy limit {METRICS_MAX_WINDOW_SECONDS}s")
        return value


class MetricSeries(StrictModel):
    """What a provider returns. Every field is a fact the provider must own."""

    metric_name: str = Field(min_length=1)
    provider: str = Field(min_length=1)
    unit: str = Field(min_length=1)
    samples: list[MetricSample]
    provenance: str = Field(min_length=3)
    collected_at: datetime
    window_start: datetime
    window_end: datetime


class MetricsProvider(Protocol):
    provider_id: str

    def read(self, query: MetricQuery, now: datetime) -> MetricSeries: ...


class MetricsReadRequest(StrictModel):
    provider_id: str = Field(min_length=1, max_length=100)
    query: MetricQuery
    reason: str = Field(min_length=3)
    max_samples: int = 1000
    max_staleness_seconds: int = 900
    mission_id: str | None = Field(default=None, min_length=3)
    idempotency_key: str = Field(min_length=8, max_length=128)

    @field_validator("max_samples")
    @classmethod
    def bounded_samples(cls, value: int) -> int:
        if value <= 0:
            raise ValueError("max_samples musi być większe od zera")
        if value > METRICS_MAX_SAMPLES:
            raise ValueError(f"max_samples przekracza twardy limit {METRICS_MAX_SAMPLES}")
        return value

    @field_validator("max_staleness_seconds")
    @classmethod
    def bounded_staleness(cls, value: int) -> int:
        if value <= 0:
            raise ValueError("max_staleness_seconds musi być większe od zera")
        return value

    def fingerprint(self) -> str:
        return canonical_sha256(self.model_dump(mode="json"))


class MetricsProviderRegistry:
    """Explicit registry. Ships empty on purpose."""

    def __init__(self) -> None:
        self._providers: dict[str, MetricsProvider] = {}

    def register(self, provider: MetricsProvider) -> None:
        if provider.provider_id in self._providers:
            raise MetricsError(f"Provider metryk już zarejestrowany: {provider.provider_id}")
        self._providers[provider.provider_id] = provider

    def get(self, provider_id: str) -> MetricsProvider:
        try:
            return self._providers[provider_id]
        except KeyError as exc:
            raise MetricsProviderUnavailable(
                f"Brak skonfigurowanego providera metryk: {provider_id}"
            ) from exc

    @property
    def provider_ids(self) -> tuple[str, ...]:
        return tuple(sorted(self._providers))


class RepositoryMetricsProvider:
    """Measures real repository facts through real ``git`` calls.

    Deliberately narrow. It reports only what it can count, and it is not a
    stand-in for an observability backend -- there is no way to ask it for
    latency or uptime, because it cannot measure them.
    """

    provider_id = "repository"
    SUPPORTED: tuple[str, ...] = ("repository.commits", "repository.tracked_files")

    def __init__(self, repository: str) -> None:
        self.repository = repository

    def read(self, query: MetricQuery, now: datetime) -> MetricSeries:
        if query.metric_name not in self.SUPPORTED:
            raise MetricsContractError(
                f"Provider repository nie mierzy {query.metric_name!r}; "
                f"obsługiwane: {', '.join(self.SUPPORTED)}"
            )
        workspace: Path = resolve_workspace(self.repository)
        window_start = now - timedelta(seconds=query.window_seconds)
        if query.metric_name == "repository.commits":
            output = run_git(workspace, "log", f"--since={window_start.isoformat()}", "--pretty=format:%H")
            value = float(len([line for line in output.splitlines() if line.strip()]))
            unit = "commits"
        else:
            output = run_git(workspace, "ls-files")
            value = float(len([line for line in output.splitlines() if line.strip()]))
            unit = "files"
        return MetricSeries(
            metric_name=query.metric_name,
            provider=self.provider_id,
            unit=unit,
            samples=[MetricSample(timestamp=now, value=value)],
            provenance=f"git w {workspace}",
            collected_at=now,
            window_start=window_start,
            window_end=now,
        )


VerifierResult = tuple[bool, dict[str, JsonValue], str | None]
MetricsVerifier = Callable[[MetricsReadRequest, MetricSeries, datetime], VerifierResult]


def default_metrics_verifier(
    request: MetricsReadRequest, series: MetricSeries, now: datetime
) -> VerifierResult:
    """Check the returned series against the query that was actually asked.

    A provider is not trusted to have answered the right question: the metric
    name, sample count, window containment and freshness are all re-checked
    here, so an inconsistent provider fails instead of being reported.
    """
    observed: dict[str, JsonValue] = {
        "metric_name": series.metric_name,
        "provider": series.provider,
        "sample_count": len(series.samples),
        "unit": series.unit,
    }
    if series.metric_name != request.query.metric_name:
        return (
            False,
            observed,
            (f"Provider zwrócił inną metrykę: {series.metric_name!r} zamiast {request.query.metric_name!r}"),
        )
    if series.provider != request.provider_id:
        return False, observed, f"Provider zwrócił cudzą tożsamość: {series.provider!r}"
    if not series.samples:
        return False, observed, "Provider nie zwrócił żadnej próbki"
    if len(series.samples) > request.max_samples:
        return False, observed, f"Provider przekroczył max_samples: {len(series.samples)}"
    if series.window_end <= series.window_start:
        return False, observed, "Okno pomiaru jest puste albo odwrócone"
    for sample in series.samples:
        if not series.window_start <= sample.timestamp <= series.window_end:
            return False, observed, f"Próbka spoza okna pomiaru: {sample.timestamp.isoformat()}"
    staleness = (now - series.collected_at).total_seconds()
    observed["staleness_seconds"] = staleness
    if staleness > request.max_staleness_seconds:
        return False, observed, f"Dane przeterminowane o {staleness:.0f}s"
    return True, observed, None


class MetricsReadExecutor:
    """Fail-closed executor for ``metrics.read``."""

    identity = "osa-runtime:metrics-read-executor:v1"
    verifier_identity = "osa-runtime:metrics-series-contract-verifier:v1"
    capability_id = CAPABILITY_ID

    def __init__(
        self,
        registry: MetricsProviderRegistry | None = None,
        verifier: MetricsVerifier = default_metrics_verifier,
        clock: Callable[[], datetime] = utc_now,
    ) -> None:
        self.registry = registry or MetricsProviderRegistry()
        self.verifier = verifier
        self.clock = clock

    def execute(self, request: MetricsReadRequest) -> CapabilityExecutionReceipt:
        operation_id = new_operation_id()
        operation_hash = canonical_sha256(
            {"capability": CAPABILITY_ID, "request": request.model_dump(mode="json")}
        )
        now = self.clock()
        source_state: dict[str, JsonValue] = {
            "provider_id": request.provider_id,
            "metric_name": request.query.metric_name,
            "window_seconds": request.query.window_seconds,
            "registered_providers": list(self.registry.provider_ids),
            "requested_at": now.isoformat(),
        }

        try:
            provider = self.registry.get(request.provider_id)
            series = provider.read(request.query, now)
        except MetricsError as exc:
            return self._blocked(request, operation_id, operation_hash, source_state, str(exc))

        verified, observed, failure = self.verifier(request, series, now)
        target_state: dict[str, JsonValue] = {
            "series": series.model_dump(mode="json"),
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
            failure_reason=None if verified else (failure or "Weryfikacja serii nie powiodła się"),
            evidence_digest=canonical_sha256({"source": source_state, "target": target_state}),
            verification_method="provider-series-rechecked-against-query",
            exact_assertion=(
                "Nazwa metryki, tożsamość providera, liczba próbek, zawieranie się próbek w oknie "
                "pomiaru i świeżość sprawdzone wobec żądania; żadna wartość nie jest generowana."
            ),
        )

    def _blocked(
        self,
        request: MetricsReadRequest,
        operation_id: str,
        operation_hash: str,
        source_state: dict[str, JsonValue],
        reason: str,
    ) -> CapabilityExecutionReceipt:
        target_state: dict[str, JsonValue] = {"read": False, "availability": "UNAVAILABLE"}
        return CapabilityExecutionReceipt(
            capability_id=CAPABILITY_ID,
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
            verification_method="fail-closed-provider-availability",
            exact_assertion="Brak dostępnego providera lub metryki -- nie wygenerowano żadnej wartości.",
        )
