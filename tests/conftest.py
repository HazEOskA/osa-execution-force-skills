from __future__ import annotations

from collections.abc import Generator

import pytest

from app.main import app


@pytest.fixture(autouse=True)
def isolate_application_middleware_state() -> Generator[None, None, None]:
    """Give every testcase a fresh process-local security middleware state."""

    app.middleware_stack = None
    yield
    app.middleware_stack = None
