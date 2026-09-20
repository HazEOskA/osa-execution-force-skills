from __future__ import annotations

import pytest

from app.main import app
from app.security import SecurityMiddleware


@pytest.fixture(autouse=True)
def isolate_process_rate_limit_between_tests():
    """Nie pozwalaj procesowemu limiterowi HTTP przeciekać między testcase'ami.

    Produkcyjny limiter pozostaje nietknięty. Fixture czyści jego in-memory bucket
    dopiero po zakończeniu testcase, więc testy limitera nadal mogą wykonywać
    wiele requestów i obserwować 429 w ramach jednego testu.
    """

    yield

    layer = app.middleware_stack
    while layer is not None:
        if isinstance(layer, SecurityMiddleware):
            with layer.limiter._blokada:
                layer.limiter._zdarzenia.clear()
            return
        layer = getattr(layer, "app", None)
