"""Izolacja stanu współdzielonego przez cały proces testowy.

`app.main.app` powstaje raz na import, więc jego `SecurityMiddleware` trzyma
jeden limiter okienkowy (120 żądań / 60 s) dla całego przebiegu pytest. Każdy
`TestClient` uderza w ten sam obiekt pod tym samym kluczem klienta, więc okno
przenosi się między testami. Test, który limitowania w ogóle nie dotyczy,
dostaje wtedy 429 wyłącznie dlatego, że poprzednie testy zdążyły zużyć okno --
a to, czy zdążyły, zależy od szybkości maszyny i kolejności testów, nie od
poprawności kodu.

Dokładnie tak wywracał się CI: krok z coverage (instrumentowany, wolniejszy)
rozkładał żądania na wiele okien i przechodził, a krok acceptance (bez
instrumentacji, szybszy) upychał ponad 120 żądań w jedną minutę i padał na
`assert 429 == 200` w teście pobierania pakietu skilla.

Testy, które celowo weryfikują 429, budują własną aplikację z własnym limiterem
(`tests/test_registry_and_security_guards.py::_app`), więc czyszczenie
współdzielonego limitera niczego w nich nie osłabia.
"""

from __future__ import annotations

import sys
from collections.abc import Iterator

import pytest

from app.security import OgranicznikRuchu, SecurityMiddleware


def _wspoldzielone_limitery() -> Iterator[OgranicznikRuchu]:
    """Zwraca limitery żyjące w zbudowanym stosie middleware `app.main.app`.

    Import `app.main` nie jest tu wymuszany: dopóki żaden test go nie
    zaimportował, nie istnieje współdzielony stan do wyczyszczenia.
    """
    modul = sys.modules.get("app.main")
    if modul is None:
        return
    wezel = getattr(getattr(modul, "app", None), "middleware_stack", None)
    while wezel is not None:
        if isinstance(wezel, SecurityMiddleware):
            yield wezel.limiter
        wezel = getattr(wezel, "app", None)


@pytest.fixture(autouse=True)
def _czysty_limiter_ruchu() -> Iterator[None]:
    for limiter in _wspoldzielone_limitery():
        limiter.wyczysc()
    yield
