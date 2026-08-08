from __future__ import annotations

import pytest

from app.runtime_v2 import MissionContext, RuntimeV2


@pytest.fixture
def runtime_v2() -> RuntimeV2:
    return RuntimeV2()


@pytest.fixture
def mission_context() -> MissionContext:
    return MissionContext(
        goal="Zweryfikuj Runtime v2",
        original_intent="Create a test strategy for the resolver and DAG runtime",
        requirements=[
            "resolver abstains on unknown intent",
            "runtime executes two ordered skills",
        ],
        repository="HazEOskA/osa-execution-force-skills",
        branch="feat/skill-runtime-v2",
        commit_sha="82b04c44224b7d24c7001527e32677c399add22b",
    )
