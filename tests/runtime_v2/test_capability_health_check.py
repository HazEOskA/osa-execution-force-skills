"""Tests for the real ``health.check`` backing.

These run against a real HTTP server on a real socket rather than a mocked
transport: a health capability whose tests never touch the network would prove
nothing about the one thing it exists to do.

The important assertions are the negative ones -- an unreachable target, a
wrong status, a body that does not satisfy the declared contract, and a
redirect that would have moved the probe to a host nobody asked about.
"""

from __future__ import annotations

import json
import ssl
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from pydantic import ValidationError

from app.runtime_v2.capabilities.health import (
    HEALTH_MAX_RESPONSE_BYTES,
    HEALTH_MAX_RETRIES,
    HEALTH_MAX_TIMEOUT_SECONDS,
    HealthCheckExecutor,
    HealthCheckRequest,
    _NoRedirect,
    _tls_context,
    default_health_evaluator,
    default_health_transport,
)

KEY = "health-check-test-key"


class _Handler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler API
        if self.path == "/health":
            payload = json.dumps({"status": "ok", "version": "1.0.0"}).encode()
            self.send_response(200)
        elif self.path == "/down":
            payload, _ = b"unavailable", self.send_response(503)
        elif self.path == "/plain":
            payload, _ = b"not json at all", self.send_response(200)
        elif self.path == "/list":
            payload, _ = b"[1, 2, 3]", self.send_response(200)
        elif self.path == "/moved":
            self.send_response(302)
            self.send_header("Location", "http://example.invalid/elsewhere")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        else:
            payload, _ = b"not found", self.send_response(404)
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


def _request(url: str, **overrides: object) -> HealthCheckRequest:
    payload: dict[str, object] = {"target_url": url, "idempotency_key": KEY, "timeout_seconds": 5.0}
    payload.update(overrides)
    return HealthCheckRequest(**payload)  # type: ignore[arg-type]


# --------------------------------------------------------------------------
# real probes
# --------------------------------------------------------------------------


def test_healthy_endpoint_passes_with_measured_latency(server: str) -> None:
    receipt = HealthCheckExecutor().execute(_request(f"{server}/health"))
    assert receipt.result == "PASS"
    assert receipt.capability_id == "health.check"
    assert receipt.target_state["observed"]["status_code"] == 200
    assert float(receipt.target_state["observed"]["latency_ms"]) > 0.0
    assert receipt.target_state["attempts_made"] == 1
    assert receipt.source_state["tls_verification_disabled"] is False


def test_json_contract_is_enforced(server: str) -> None:
    ok = HealthCheckExecutor().execute(
        _request(f"{server}/health", expected_json_fields={"status": "ok", "version": "1.0.0"})
    )
    assert ok.result == "PASS"
    bad = HealthCheckExecutor().execute(
        _request(f"{server}/health", expected_json_fields={"status": "degraded"})
    )
    assert bad.result == "FAIL"
    assert "Pole JSON status" in (bad.failure_reason or "")


def test_body_fragment_contract_is_enforced(server: str) -> None:
    ok = HealthCheckExecutor().execute(_request(f"{server}/health", expected_body_contains="version"))
    assert ok.result == "PASS"
    bad = HealthCheckExecutor().execute(_request(f"{server}/health", expected_body_contains="NIEMA"))
    assert bad.result == "FAIL"
    assert "nie zawiera oczekiwanego" in (bad.failure_reason or "")


def test_unexpected_and_expected_error_statuses(server: str) -> None:
    unexpected = HealthCheckExecutor().execute(_request(f"{server}/down"))
    assert unexpected.result == "FAIL"
    assert "Nieoczekiwany status HTTP: 503" in (unexpected.failure_reason or "")
    expected = HealthCheckExecutor().execute(_request(f"{server}/down", expected_status_codes=[503]))
    assert expected.result == "PASS"


def test_non_json_body_fails_a_json_contract(server: str) -> None:
    receipt = HealthCheckExecutor().execute(
        _request(f"{server}/plain", expected_json_fields={"status": "ok"})
    )
    assert receipt.result == "FAIL"
    assert "nie jest poprawnym JSON" in (receipt.failure_reason or "")


def test_json_array_is_not_accepted_as_an_object_contract(server: str) -> None:
    receipt = HealthCheckExecutor().execute(_request(f"{server}/list", expected_json_fields={"status": "ok"}))
    assert receipt.result == "FAIL"
    assert "nie jest obiektem" in (receipt.failure_reason or "")


def test_redirects_are_not_followed(server: str) -> None:
    """A followed redirect would report on a host the request never declared."""
    receipt = HealthCheckExecutor().execute(_request(f"{server}/moved", expected_status_codes=[302]))
    assert receipt.result == "PASS"
    assert receipt.target_state["observed"]["status_code"] == 302
    assert _NoRedirect().redirect_request() is None


def test_unreachable_target_fails_and_exhausts_bounded_retries() -> None:
    slept: list[float] = []
    executor = HealthCheckExecutor(sleep=slept.append)
    receipt = executor.execute(
        _request("http://127.0.0.1:1/health", retries=2, retry_delay_seconds=0.5, timeout_seconds=1.0)
    )
    assert receipt.result == "FAIL"
    assert receipt.target_state["attempts_made"] == 3
    assert slept == [0.5, 0.5]
    assert "Nie osiągnięto celu" in (receipt.failure_reason or "")


def test_retry_stops_as_soon_as_a_probe_passes(server: str) -> None:
    receipt = HealthCheckExecutor().execute(_request(f"{server}/health", retries=5))
    assert receipt.result == "PASS"
    assert receipt.target_state["attempts_made"] == 1


def test_bounded_response_read_is_respected(server: str) -> None:
    observation = default_health_transport(_request(f"{server}/health", max_response_bytes=4))
    assert observation["body_bytes"] == 4
    assert len(str(observation["body"])) == 4


# --------------------------------------------------------------------------
# contract validation
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("overrides", "match"),
    [
        ({"target_url": "file:///etc/passwd"}, "wyłącznie http/https"),
        ({"target_url": "gopher://x/1"}, "wyłącznie http/https"),
        ({"target_url": "http:///nohost"}, "wymaga hosta"),
        ({"timeout_seconds": 0.0}, "większe od zera"),
        ({"timeout_seconds": HEALTH_MAX_TIMEOUT_SECONDS + 1}, "twardy limit"),
        ({"retries": -1}, "nie może być ujemne"),
        ({"retries": HEALTH_MAX_RETRIES + 1}, "twardy limit"),
        ({"max_response_bytes": 0}, "większe od zera"),
        ({"max_response_bytes": HEALTH_MAX_RESPONSE_BYTES + 1}, "twardy limit"),
        ({"retry_delay_seconds": -1.0}, "nie może być ujemne"),
        ({"retry_delay_seconds": HEALTH_MAX_TIMEOUT_SECONDS + 1}, "twardy limit"),
    ],
)
def test_malformed_requests_are_refused(overrides: dict[str, object], match: str) -> None:
    payload: dict[str, object] = {
        "target_url": "http://127.0.0.1:8643/health",
        "idempotency_key": KEY,
    }
    payload.update(overrides)
    with pytest.raises(ValidationError, match=match):
        HealthCheckRequest(**payload)  # type: ignore[arg-type]


def test_fingerprint_is_stable_and_content_sensitive() -> None:
    first = _request("http://127.0.0.1:8643/health")
    same = _request("http://127.0.0.1:8643/health")
    other = _request("http://127.0.0.1:8643/other")
    assert first.fingerprint() == same.fingerprint()
    assert first.fingerprint() != other.fingerprint()


# --------------------------------------------------------------------------
# TLS posture
# --------------------------------------------------------------------------


def test_tls_verification_is_on_by_default_and_opting_out_is_recorded(server: str) -> None:
    verifying = _tls_context(True)
    assert verifying is not None
    assert verifying.verify_mode is ssl.CERT_REQUIRED
    assert verifying.check_hostname is True

    disabled = _tls_context(False)
    assert disabled is not None
    assert disabled.verify_mode is ssl.CERT_NONE
    assert disabled.check_hostname is False

    receipt = HealthCheckExecutor().execute(_request(f"{server}/health", verify_tls=False))
    assert receipt.source_state["verify_tls"] is False
    assert receipt.source_state["tls_verification_disabled"] is True


def test_transport_reports_a_malformed_url_without_raising() -> None:
    """Defensive branch: the validator normally prevents this, so the transport
    is exercised directly to prove it fails closed rather than propagating."""
    request = HealthCheckRequest.model_construct(
        target_url="http://",
        expected_status_codes=[200],
        timeout_seconds=1.0,
        retries=0,
        retry_delay_seconds=0.0,
        expected_body_contains=None,
        expected_json_fields=None,
        max_response_bytes=1024,
        verify_tls=True,
        mission_id=None,
        idempotency_key=KEY,
    )
    observation = default_health_transport(request)
    assert observation["reached"] is False
    assert observation["transport_error"]


# --------------------------------------------------------------------------
# evaluator authority
# --------------------------------------------------------------------------


def test_evaluator_disagreement_forces_fail(server: str) -> None:
    receipt = HealthCheckExecutor(evaluator=lambda *_: (False, {}, "Evaluator się nie zgadza")).execute(
        _request(f"{server}/health")
    )
    assert receipt.result == "FAIL"
    assert receipt.failure_reason == "Evaluator się nie zgadza"


def test_evaluator_failure_without_reason_still_reports_one(server: str) -> None:
    receipt = HealthCheckExecutor(evaluator=lambda *_: (False, {}, None)).execute(
        _request(f"{server}/health")
    )
    assert receipt.failure_reason == "Health check nie przeszedł"


def test_evaluator_reports_an_unreached_target_directly() -> None:
    request = _request("http://127.0.0.1:1/health")
    ok, observed, reason = default_health_evaluator(
        request,
        {"reached": False, "transport_error": "URLError: refused", "status_code": None},
    )
    assert ok is False
    assert "Nie osiągnięto celu" in (reason or "")
    assert observed["status_code"] is None
