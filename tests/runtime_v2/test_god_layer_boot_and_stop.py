from __future__ import annotations

from pathlib import Path

import pytest

from app.runtime_v2 import MissionContext, MissionState, RuntimeV2, TransitionType
from app.runtime_v2.god_layer import (
    DEFAULT_CONSTITUTION_PATH,
    ConstitutionLoadError,
    load_locked_constitution,
)


def _context(intent: str) -> MissionContext:
    return MissionContext(goal="Protect the active mission", original_intent=intent)


def test_constitution_is_loaded_before_routing() -> None:
    result = RuntimeV2().run(_context("Create a test strategy for the runtime"))

    assert result.events[0].event_type == "CONSTITUTION_LOADED"
    event_types = [event.event_type for event in result.events]
    assert event_types.index("CONSTITUTION_LOADED") < event_types.index("MISSION_RESOLVING")
    assert event_types[1:4] == [
        "OPERATOR_INTENT_CLASSIFIED",
        "SESSION_MODE_CLASSIFIED",
        "ANTI_DRIFT_ENFORCED",
    ]
    fact = result.context.known_facts["policy.constitution"]
    assert fact["status"] == "LOADED_AND_LOCKED"
    assert fact["runtime_authority"] == "RuntimeV2"
    assert len(fact["sha256"]) == 64


def test_missing_constitution_fails_closed_before_runtime_boot(tmp_path: Path) -> None:
    with pytest.raises(ConstitutionLoadError, match="CONSTITUTION_UNAVAILABLE"):
        RuntimeV2(constitution_path=tmp_path / "missing-constitution.md")


def test_modified_constitution_fails_closed_before_runtime_boot(tmp_path: Path) -> None:
    path = tmp_path / "OPERATOR_CONSTITUTION.md"
    path.write_text("Status: LOCKED\nRuntime authority: RuntimeV2\n", encoding="utf-8")

    with pytest.raises(ConstitutionLoadError, match="CONSTITUTION_INVALID"):
        RuntimeV2(constitution_path=path)


def test_structurally_valid_but_modified_constitution_fails_hash_lock(tmp_path: Path) -> None:
    path = tmp_path / "OPERATOR_CONSTITUTION.md"
    locked = DEFAULT_CONSTITUTION_PATH.read_text(encoding="utf-8")
    path.write_text(f"{locked}\nunauthorised drift\n", encoding="utf-8")

    with pytest.raises(ConstitutionLoadError, match="CONSTITUTION_HASH_MISMATCH"):
        load_locked_constitution(path)


@pytest.mark.parametrize("command", ["STOP", "stop", " STOP! "])
def test_stop_preempts_routing_and_all_execution(command: str) -> None:
    result = RuntimeV2().run(_context(command))

    assert result.state == MissionState.PAUSED
    assert result.resolution.selected_starting_skills == []
    assert result.graph is None
    assert result.context.completed_skills == []
    assert result.context.failed_skills == []
    assert result.evidence == []
    assert [event.event_type for event in result.events] == [
        "CONSTITUTION_LOADED",
        "STOP_PREEMPTED",
    ]
    assert result.events[-1].payload["executed_skills"] == 0
    assert result.transitions[0].kind == TransitionType.PAUSE


def test_stop_mentioned_inside_a_task_does_not_preempt_routing() -> None:
    result = RuntimeV2().run(_context("Add a STOP preemption test to the runtime"))

    assert result.state != MissionState.PAUSED
    assert any(event.event_type == "MISSION_RESOLVING" for event in result.events)
