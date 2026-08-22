"""Regresja izolacji procesowego limitera ruchu między testami.

`app.main.app` powstaje raz na import, więc jego `SecurityMiddleware` trzyma jeden
limiter okienkowy (120 żądań / 60 s) dla całego przebiegu pytest. Każdy `TestClient`
uderza w ten sam obiekt pod tym samym kluczem klienta, więc zużyte okno przenosi się
z testu na test. Test, który limitowania w ogóle nie dotyczy, dostaje wtedy 429 tylko
dlatego, że poprzednie testy zdążyły zużyć okno -- a to, czy zdążyły, zależy od
szybkości maszyny, nie od poprawności kodu. Tak wywracał się krok acceptance w CI
(bez instrumentacji, szybszy) przy jednoczesnym przejściu kroku z coverage.

Fixture `client` w `tests/test_backend.py` broni się sama, zerując
`app.middleware_stack`, ale robi to tylko dla siebie. Pozostałe kilkanaście miejsc
budujących `TestClient(app)` -- w `tests/runtime_v2/`, `tests/security/`,
`tests/test_edge_coverage.py`, `tests/test_api_refusal_paths.py` -- korzysta ze
współdzielonego stosu i chroni je dopiero autouse fixture z `tests/conftest.py`.
Dlatego ta para celowo NIE używa fixture `client`: gdyby jej użyła, przechodziłaby
także bez tej ochrony i nie pilnowałaby niczego.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.main import app


def test_the_shared_rate_limit_window_can_be_exhausted():
    """Zużywa okno współdzielonego limitera aż do odmowy."""
    with TestClient(app) as client:
        for _ in range(300):
            if client.get("/api/v1/dashboard").status_code == 429:
                return
    pytest.fail("Współdzielony limiter nigdy nie odmówił -- ten test nie bada tego, co deklaruje")


def test_an_exhausted_window_does_not_leak_into_the_next_test():
    """Poprzedni test zostawia okno wyczerpane; bez izolacji tu przyjdzie 429.

    Endpoint jest wywoływany bez poświadczeń, więc oczekiwany jest 401 -- liczy się
    wyłącznie to, że odpowiedź pochodzi z aplikacji, a nie z limitera.
    """
    with TestClient(app) as client:
        assert client.get("/api/v1/dashboard").status_code == 401
