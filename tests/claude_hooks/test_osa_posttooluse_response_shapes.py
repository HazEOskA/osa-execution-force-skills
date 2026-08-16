"""PostToolUse observer regressions driven through the hook's real `main()`.

The observer's job is narrow and unforgiving: read a *real* MCP tool response
and copy only what is literally in it into the session enforcement cache. An
MCP client may hand a tool result back in several shapes -- a dict, a bare JSON
string, a top-level list, `content: [{type: "text", text: "<json>"}]`,
`structuredContent`, and so on -- and getting any of them wrong silently
strands the session: the gate stays shut with no way to open it, or (worse)
stays open after OSA has closed the action.

Every test here feeds a payload to the actual hook process over stdin and then
reads the state file the hook wrote, so a helper that parses correctly while
`main()` does not cannot make these pass.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

HOOKS_DIR = Path(__file__).resolve().parents[2] / "claude_hooks"

MISSION_ID = "mission-shapes-1"
ACTION_ID = "action-shapes-1"


def _host_action_payload(repository: str) -> dict:
    return {
        "mission_version": 1,
        "state": "HOST_ACTION_REQUIRED",
        "context": {
            "mission_id": MISSION_ID,
            "pending_host_action": {
                "action_id": ACTION_ID,
                "mission_id": MISSION_ID,
                "skill_id": "backend.platform-engineering",
                "operation": "implement_backend_change",
                "repository": repository,
                "expected_source_commit": "c0ffee",
                "allowed_scope": ["app/"],
                "instructions": "do it",
                "constraints": [],
                "required_evidence": ["x"],
                "attempt": 1,
            },
        },
    }


def _completed_payload(mission_id: str = MISSION_ID) -> dict:
    return {
        "mission_version": 2,
        "state": "COMPLETED",
        "context": {"mission_id": mission_id, "pending_host_action": None},
    }


@pytest.fixture
def env(tmp_path: Path) -> dict[str, str]:
    environment = os.environ.copy()
    environment["OSA_ENFORCEMENT_STATE_DIR"] = str(tmp_path / "state")
    environment["OSA_ENFORCEMENT_CLAUDE_HOME"] = str(tmp_path / "claude-home")
    return environment


def _observe(tool_response, env: dict[str, str], *, session_id: str = "shapes-session") -> None:
    completed = subprocess.run(
        [sys.executable, str(HOOKS_DIR / "osa_posttooluse.py")],
        input=json.dumps(
            {
                "session_id": session_id,
                "tool_name": "mcp__osa__osa_run_mission",
                "tool_input": {},
                "tool_response": tool_response,
            }
        ),
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr


def _state(env: dict[str, str], session_id: str = "shapes-session") -> dict:
    safe = re.sub(r"[^A-Za-z0-9_.-]", "_", session_id)
    path = Path(env["OSA_ENFORCEMENT_STATE_DIR"]) / f"{safe}.json"
    if not path.is_file():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def _shapes(payload: dict) -> dict[str, object]:
    """Every response shape a conforming MCP client may hand back."""
    text = json.dumps(payload, ensure_ascii=False)
    return {
        "dict": payload,
        "bare_json_string": text,
        "top_level_list": [payload],
        "list_of_json_strings": [text],
        "content_text_blocks": {"content": [{"type": "text", "text": text}]},
        "structured_content": {"structuredContent": payload},
        "result_wrapper": {"result": payload},
        "output_wrapper": {"output": text},
        "response_wrapper": {"response": [{"type": "text", "text": text}]},
        "nested_content_list": {"content": [[{"type": "text", "text": text}]]},
    }


@pytest.mark.parametrize("shape", sorted(_shapes({}).keys()))
def test_host_action_opens_the_mutation_window_in_every_response_shape(env, tmp_path, shape):
    repository = str(tmp_path / "repo")
    _observe(_shapes(_host_action_payload(repository))[shape], env)
    state = _state(env)
    assert state["mission_state"] == "HOST_ACTION_REQUIRED", shape
    assert state["mission_id"] == MISSION_ID
    assert state["action_id"] == ACTION_ID
    assert state["allowed_repository"] == repository
    assert state["allowed_scope"] == ["app/"]
    assert state["source_commit_before"] == "c0ffee"
    assert state["host_action_status"] == "OPEN"
    assert state["resume_required"] is True
    assert state["finalization"] is None


@pytest.mark.parametrize("shape", sorted(_shapes({}).keys()))
def test_terminal_verified_state_closes_the_mutation_window_in_every_shape(env, tmp_path, shape):
    repository = str(tmp_path / "repo")
    _observe(_host_action_payload(repository), env)
    _observe(_shapes(_completed_payload())[shape], env)
    state = _state(env)
    assert state["mission_state"] == "COMPLETED", shape
    assert state["action_id"] is None
    assert state["allowed_repository"] is None
    assert state["allowed_scope"] == []
    assert state["verification_state"] == "VERIFIED"
    assert state["host_action_status"] == "SUBMITTED"
    assert state["finalization"] is not None
    assert state["finalization"]["mission_id"] == MISSION_ID
    assert state["finalization"]["action_id"] == ACTION_ID


@pytest.mark.parametrize(
    "tool_response",
    [
        "not json at all",
        "{ broken json",
        '["unterminated',
        [],
        {},
        {"content": []},
        {"content": [{"type": "text", "text": "not json"}]},
        {"structuredContent": {"unrelated": True}},
        {"result": {"state": "COMPLETED"}},  # no context -> not a mission payload
        {"context": {"mission_id": "x"}},  # no state -> not a mission payload
        None,
        123,
    ],
)
def test_unrecognisable_responses_leave_the_cache_untouched(env, tmp_path, tool_response):
    repository = str(tmp_path / "repo")
    _observe(_host_action_payload(repository), env)
    before = _state(env)
    _observe(tool_response, env)
    after = _state(env)
    assert {key: value for key, value in after.items() if key != "updated_at"} == {
        key: value for key, value in before.items() if key != "updated_at"
    }


def test_error_responses_never_move_the_gate(env, tmp_path):
    repository = str(tmp_path / "repo")
    _observe(_host_action_payload(repository), env)
    before = _state(env)
    for error_response in (
        {"isError": True, "content": [{"type": "text", "text": json.dumps(_completed_payload())}]},
        {"is_error": True, "structuredContent": _completed_payload()},
    ):
        _observe(error_response, env)
        after = _state(env)
        assert after["mission_state"] == before["mission_state"]
        assert after["action_id"] == ACTION_ID
        assert after["finalization"] is None


def test_finalization_is_only_minted_for_the_mission_this_session_tracked(env, tmp_path):
    repository = str(tmp_path / "repo")
    _observe(_host_action_payload(repository), env)
    _observe(_completed_payload(mission_id="some-other-mission"), env)
    state = _state(env)
    assert state["verification_state"] == "VERIFIED"
    assert state["finalization"] is None, "a COMPLETED for another mission authorizes nothing"


def test_rejected_terminal_state_keeps_resume_required(env, tmp_path):
    repository = str(tmp_path / "repo")
    _observe(_host_action_payload(repository), env)
    _observe(
        json.dumps(
            {
                "mission_version": 2,
                "state": "BLOCKED",
                "context": {"mission_id": MISSION_ID, "pending_host_action": None},
            }
        ),
        env,
    )
    state = _state(env)
    assert state["verification_state"] == "REJECTED"
    assert state["resume_required"] is True
    assert state["finalization"] is None
    assert state["allowed_repository"] is None


def test_a_new_host_action_supersedes_an_earlier_finalization_window(env, tmp_path):
    repository = str(tmp_path / "repo")
    _observe(_host_action_payload(repository), env)
    _observe(_completed_payload(), env)
    assert _state(env)["finalization"] is not None
    _observe(_host_action_payload(repository), env)
    state = _state(env)
    assert state["finalization"] is None
    assert state["host_action_status"] == "OPEN"


def test_a_non_observed_tool_response_is_ignored(env, tmp_path):
    repository = str(tmp_path / "repo")
    _observe(_host_action_payload(repository), env)
    before = _state(env)
    completed = subprocess.run(
        [sys.executable, str(HOOKS_DIR / "osa_posttooluse.py")],
        input=json.dumps(
            {
                "session_id": "shapes-session",
                "tool_name": "mcp__osa__osa_runtime_info",
                "tool_input": {},
                "tool_response": _completed_payload(),
            }
        ),
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    assert _state(env)["mission_state"] == before["mission_state"]


def test_malformed_hook_payload_is_survived_without_writing_state(env):
    completed = subprocess.run(
        [sys.executable, str(HOOKS_DIR / "osa_posttooluse.py")],
        input="{ not a hook payload",
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    assert _state(env) == {}
