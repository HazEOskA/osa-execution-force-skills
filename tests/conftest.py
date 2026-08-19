"""Test-wide isolation for process-wide state.

``app.main.app`` is a module-level FastAPI application, so the security
middleware it carries holds one rate-limiter window for the whole test
process. Without resetting it, every test spends from the same per-minute
budget and unrelated tests begin to fail with 429 purely because of how many
requests ran before them -- a coupling that stays invisible until the suite
grows and the ordering shifts.

Rate limiting itself is exercised against dedicated application instances in
tests/test_registry_and_security_guards.py and against OgranicznikRuchu
directly in tests/security/test_security.py, so clearing the shared window
here weakens no assertion about rate limiting.
"""

from __future__ import annotations

from collections.abc import Iterator

import pytest

from app.security import SecurityMiddleware


def _shared_security_middleware() -> SecurityMiddleware | None:
    from app.main import app

    node = app.middleware_stack
    while node is not None:
        if isinstance(node, SecurityMiddleware):
            return node
        node = getattr(node, "app", None)
    return None


@pytest.fixture(autouse=True)
def clear_shared_rate_limit_window() -> Iterator[None]:
    middleware = _shared_security_middleware()
    if middleware is not None:
        middleware.limiter.wyczysc()
    yield
