"""Tests for the real ``metrics.read`` backing.

The value of this capability is entirely in what it refuses to produce. A
metrics reader that returns a plausible number when nothing measured one is
worse than no reader at all, so the tests below spend most of their effort on
the paths where no value may appear: no provider, an unknown provider, a
metric the provider cannot measure, and a provider that answered a different
question than the one asked.

The one positive test compares the reported value against an independent
count, so "it returned a number" is never mistaken for "it returned the right
number".
"""

from __future__ import annotations

import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from pydantic import ValidationError

from app.runtime_v2.capabilities.metrics import (
    METRICS_MAX_SAMPLES,
    METRICS_MAX_WINDOW_SECONDS,
    MetricQuery,
    MetricSample,
    MetricsContractError,
    MetricSeries,
    MetricsError,
    MetricsProviderRegistry,
    MetricsProviderUnavailable,
    MetricsReadExecutor,
    MetricsReadRequest,
    RepositoryMetricsProvider,
    default_metrics_verifier,
)

KEY = "metrics-read-test-key"
NOW = datetime(2026, 8, 18, 12, 0, 0, tzinfo=UTC)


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
    root.mkdir()
    _git(root, "init", "--initial-branch", "main")
    for index in range(3):
        (root / f"plik{index}.txt").write_text(f"{index}\n", encoding="utf-8")
        _git(root, "add", "-A")
        _git(root, "commit", "-m", f"commit {index}")
    return root


def _request(**overrides: object) -> MetricsReadRequest:
    payload: dict[str, object] = {
        "provider_id": "repository",
        "query": MetricQuery(metric_name="repository.commits"),
        "reason": "odczyt metryk testowy",
        "idempotency_key": KEY,
    }
    payload.update(overrides)
    return MetricsReadRequest(**payload)  # type: ignore[arg-type]


def _series(**overrides: object) -> MetricSeries:
    payload: dict[str, object] = {
        "metric_name": "repository.commits",
        "provider": "repository",
        "unit": "commits",
        "samples": [MetricSample(timestamp=NOW, value=3.0)],
        "provenance": "git w /tmp/x",
        "collected_at": NOW,
        "window_start": NOW - timedelta(seconds=3600),
        "window_end": NOW,
    }
    payload.update(overrides)
    return MetricSeries(**payload)  # type: ignore[arg-type]


# --------------------------------------------------------------------------
# nothing measured means nothing reported
# --------------------------------------------------------------------------


def test_empty_registry_blocks_and_reports_unavailable() -> None:
    receipt = MetricsReadExecutor().execute(_request())
    assert receipt.result == "BLOCKED"
    assert receipt.execution_performed is False
    assert receipt.target_state["availability"] == "UNAVAILABLE"
    assert receipt.target_state["read"] is False
    assert "Brak skonfigurowanego providera" in (receipt.failure_reason or "")


def test_unknown_provider_blocks_even_when_others_exist(workspace: Path) -> None:
    registry = MetricsProviderRegistry()
    registry.register(RepositoryMetricsProvider(str(workspace)))
    receipt = MetricsReadExecutor(registry=registry).execute(_request(provider_id="datadog"))
    assert receipt.result == "BLOCKED"
    assert receipt.source_state["registered_providers"] == ["repository"]


@pytest.mark.parametrize(
    "metric", ["latency.p99", "uptime", "error_rate", "slo.attainment", "cost.monthly", "throughput"]
)
def test_the_tempting_metrics_cannot_be_invented(workspace: Path, metric: str) -> None:
    """Exactly the values a model would be most willing to supply from prior
    expectation. The provider cannot measure them, so it must refuse."""
    registry = MetricsProviderRegistry()
    registry.register(RepositoryMetricsProvider(str(workspace)))
    receipt = MetricsReadExecutor(registry=registry).execute(_request(query=MetricQuery(metric_name=metric)))
    assert receipt.result == "BLOCKED"
    assert "nie mierzy" in (receipt.failure_reason or "")
    assert "series" not in receipt.target_state


# --------------------------------------------------------------------------
# real measurement, checked against an independent count
# --------------------------------------------------------------------------


def test_commit_count_matches_an_independent_git_count(workspace: Path) -> None:
    registry = MetricsProviderRegistry()
    registry.register(RepositoryMetricsProvider(str(workspace)))
    receipt = MetricsReadExecutor(registry=registry).execute(
        _request(query=MetricQuery(metric_name="repository.commits", window_seconds=86_400))
    )
    assert receipt.result == "PASS"
    reported = receipt.target_state["series"]["samples"][0]["value"]
    independent = len(
        subprocess.run(
            ["git", "log", "--since=1 day ago", "--pretty=format:%H"],
            cwd=workspace,
            check=True,
            capture_output=True,
            text=True,
        ).stdout.split()
    )
    assert reported == float(independent) == 3.0
    assert receipt.target_state["series"]["unit"] == "commits"
    assert receipt.target_state["series"]["provenance"].startswith("git w ")


def test_tracked_file_count_matches_an_independent_count(workspace: Path) -> None:
    registry = MetricsProviderRegistry()
    registry.register(RepositoryMetricsProvider(str(workspace)))
    receipt = MetricsReadExecutor(registry=registry).execute(
        _request(query=MetricQuery(metric_name="repository.tracked_files"))
    )
    assert receipt.result == "PASS"
    reported = receipt.target_state["series"]["samples"][0]["value"]
    independent = len(
        subprocess.run(
            ["git", "ls-files"], cwd=workspace, check=True, capture_output=True, text=True
        ).stdout.split()
    )
    assert reported == float(independent) == 3.0
    assert receipt.target_state["series"]["unit"] == "files"


# --------------------------------------------------------------------------
# a provider that answers a different question fails
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("overrides", "match"),
    [
        ({"metric_name": "coś.innego"}, "inną metrykę"),
        ({"provider": "ktoś.inny"}, "cudzą tożsamość"),
        ({"samples": []}, "żadnej próbki"),
        (
            {"window_start": NOW, "window_end": NOW - timedelta(seconds=1)},
            "puste albo odwrócone",
        ),
        (
            {"samples": [MetricSample(timestamp=NOW + timedelta(seconds=10), value=1.0)]},
            "spoza okna pomiaru",
        ),
        ({"collected_at": NOW - timedelta(seconds=5000)}, "przeterminowane"),
    ],
)
def test_inconsistent_provider_output_fails_verification(overrides: dict[str, object], match: str) -> None:
    ok, _observed, reason = default_metrics_verifier(_request(), _series(**overrides), NOW)
    assert ok is False
    assert match in (reason or "")


def test_too_many_samples_fails_verification() -> None:
    series = _series(samples=[MetricSample(timestamp=NOW, value=float(i)) for i in range(5)])
    ok, _observed, reason = default_metrics_verifier(_request(max_samples=2), series, NOW)
    assert ok is False
    assert "przekroczył max_samples" in (reason or "")


def test_consistent_series_passes_verification() -> None:
    ok, observed, reason = default_metrics_verifier(_request(), _series(), NOW)
    assert ok is True
    assert reason is None
    assert observed["sample_count"] == 1
    assert observed["staleness_seconds"] == 0.0


def test_verifier_disagreement_forces_fail(workspace: Path) -> None:
    registry = MetricsProviderRegistry()
    registry.register(RepositoryMetricsProvider(str(workspace)))
    executor = MetricsReadExecutor(
        registry=registry, verifier=lambda *_: (False, {}, "Verifier się nie zgadza")
    )
    receipt = executor.execute(_request())
    assert receipt.result == "FAIL"
    assert receipt.execution_performed is True
    assert receipt.failure_reason == "Verifier się nie zgadza"


def test_verifier_failure_without_reason_still_reports_one(workspace: Path) -> None:
    registry = MetricsProviderRegistry()
    registry.register(RepositoryMetricsProvider(str(workspace)))
    executor = MetricsReadExecutor(registry=registry, verifier=lambda *_: (False, {}, None))
    assert executor.execute(_request()).failure_reason == "Weryfikacja serii nie powiodła się"


# --------------------------------------------------------------------------
# registry and contract
# --------------------------------------------------------------------------


def test_registry_refuses_a_duplicate_provider(workspace: Path) -> None:
    registry = MetricsProviderRegistry()
    registry.register(RepositoryMetricsProvider(str(workspace)))
    with pytest.raises(MetricsError, match="już zarejestrowany"):
        registry.register(RepositoryMetricsProvider(str(workspace)))
    assert registry.provider_ids == ("repository",)
    with pytest.raises(MetricsProviderUnavailable, match="Brak skonfigurowanego"):
        registry.get("nie-ma")


def test_provider_refuses_an_unsupported_metric_directly(workspace: Path) -> None:
    provider = RepositoryMetricsProvider(str(workspace))
    with pytest.raises(MetricsContractError, match="nie mierzy"):
        provider.read(MetricQuery(metric_name="uptime"), NOW)


@pytest.mark.parametrize(
    ("payload", "match"),
    [
        ({"window_seconds": 0}, "większe od zera"),
        ({"window_seconds": METRICS_MAX_WINDOW_SECONDS + 1}, "twardy limit"),
    ],
)
def test_malformed_queries_are_refused(payload: dict[str, object], match: str) -> None:
    with pytest.raises(ValidationError, match=match):
        MetricQuery(metric_name="x", **payload)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("overrides", "match"),
    [
        ({"max_samples": 0}, "większe od zera"),
        ({"max_samples": METRICS_MAX_SAMPLES + 1}, "twardy limit"),
        ({"max_staleness_seconds": 0}, "większe od zera"),
    ],
)
def test_malformed_requests_are_refused(overrides: dict[str, object], match: str) -> None:
    with pytest.raises(ValidationError, match=match):
        _request(**overrides)


def test_valid_bounds_are_accepted() -> None:
    request = _request(max_samples=50, max_staleness_seconds=120)
    assert request.max_samples == 50
    assert request.max_staleness_seconds == 120
    assert MetricQuery(metric_name="x", window_seconds=60).window_seconds == 60


def test_fingerprint_is_stable_and_content_sensitive() -> None:
    assert _request().fingerprint() == _request().fingerprint()
    assert _request().fingerprint() != _request(reason="inny powód odczytu").fingerprint()
