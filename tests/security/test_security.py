from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.main import Settings, app
from app.security import OgranicznikRuchu, redaguj_sekrety


def test_bezpieczne_naglowki_i_correlation_id():
    with TestClient(app) as client:
        response = client.get("/health", headers={"X-Correlation-ID": "trace-test-1234"})
    assert response.status_code == 200
    assert response.headers["x-correlation-id"] == "trace-test-1234"
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["x-frame-options"] == "DENY"
    assert "frame-ancestors 'none'" in response.headers["content-security-policy"]
    assert "strict-transport-security" not in response.headers


def test_niepoprawny_correlation_id_jest_zastepowany():
    with TestClient(app) as client:
        response = client.get("/health", headers={"X-Correlation-ID": "x\nlog-injection"})
    correlation = response.headers["x-correlation-id"]
    assert len(correlation) == 36
    assert "\n" not in correlation


def test_cors_jest_jawny_i_nie_uzywa_wildcard():
    with TestClient(app) as client:
        allowed = client.options(
            "/api/v1/auth/status",
            headers={
                "Origin": "http://localhost:8643",
                "Access-Control-Request-Method": "GET",
                "Access-Control-Request-Headers": "authorization",
            },
        )
        denied = client.options(
            "/api/v1/auth/status",
            headers={"Origin": "https://atak.example", "Access-Control-Request-Method": "GET"},
        )
    assert allowed.status_code == 200
    assert allowed.headers["access-control-allow-origin"] == "http://localhost:8643"
    assert denied.status_code == 400
    assert denied.headers.get("access-control-allow-origin") is None


def test_limit_rozmiaru_odrzuca_request_przed_obsluga():
    with TestClient(app) as client:
        response = client.post(
            "/api/v1/evidence",
            headers={"Content-Length": str(2_097_153)},
            content=b"",
        )
    assert response.status_code == 413
    assert "limit rozmiaru" in response.text


def test_rate_limiter_ma_ruchome_okno():
    limiter = OgranicznikRuchu(limit=2, okno_sekund=60)
    assert limiter.zezwol("aktor", teraz=0.0)
    assert limiter.zezwol("aktor", teraz=1.0)
    assert not limiter.zezwol("aktor", teraz=2.0)
    assert limiter.zezwol("aktor", teraz=61.0)


def test_redakcja_sekretow_i_log_injection():
    source = "zdarzenie=ok\napi_key=jawny token:drugi password=trzeci"
    result = redaguj_sekrety(source)
    assert "jawny" not in result
    assert "drugi" not in result
    assert "trzeci" not in result
    assert "\\n" in result
    assert result.count("[USUNIĘTO]") == 3


@pytest.mark.parametrize(
    "changes",
    [
        {"database_url": "sqlite:///prod.db"},
        {"actions_api_key": "development-only-actions-key-change-me"},
        {"approval_signing_secret": "replace-with-secret"},
        {"cors_origins": []},
    ],
)
def test_produkcja_fail_closed(changes):
    settings = {
        "environment": "production",
        "database_url": "postgresql+psycopg://osa:haslo@db/osa",
        "actions_api_key": "a" * 40,
        "approval_signing_secret": "b" * 40,
        "cors_origins": ["https://panel.example"],
    }
    with pytest.raises(ValidationError):
        Settings(**(settings | changes))


def test_produkcja_akceptuje_pelny_kontrakt():
    settings = Settings(
        environment="production",
        database_url="postgresql+psycopg://osa:haslo@db/osa",
        actions_api_key="a" * 40,
        approval_signing_secret="b" * 40,
        cors_origins=["https://panel.example"],
    )
    assert settings.environment == "production"
    assert json.loads(settings.model_dump_json())["cors_origins"] == ["https://panel.example"]


def test_ogranicznik_ruchu_mozna_wyczyscic():
    """Czyszczenie przywraca izolację, ale nie zmienia samego limitu."""
    limiter = OgranicznikRuchu(limit=1)
    assert limiter.zezwol("klucz") is True
    assert limiter.zezwol("klucz") is False
    limiter.wyczysc()
    assert limiter.zezwol("klucz") is True
    assert limiter.zezwol("klucz") is False
