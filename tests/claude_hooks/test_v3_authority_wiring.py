"""Mechanical P0 proof for GODMODE V3 authority wiring.

These tests execute the real V3 wrapper hooks as subprocesses. RuntimeV2 is
still represented by the same response shapes the legacy enforcement suite
already validates; the point here is the V3 ordering/authority invariant.
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

PROJECT_DIR = Path(__file__).resolve().parents[2]
HOOKS_DIR = PROJECT_DIR / "claude_hooks"
V3_SOURCE_SHA = "0123456789abcdef0123456789abcdef01234567"


def _run(script: str, payload: dict, env: dict[str, str]) -> tuple[int, dict | None, str]:
    completed = subprocess.run(
        [sys.executable, str(HOOKS_DIR / script)],
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )
    stdout = completed.stdout.strip()
    parsed = json.loads(stdout) if stdout else None
    return completed.returncode, parsed, completed.stderr


def _denied(parsed: dict | None) -> bool:
    return bool(
        parsed
        and parsed.get("hookSpecificOutput", {}).get("permissionDecision") == "deny"
    )


@pytest.fixture
def hook_env(tmp_path: Path) -> dict[str, str]:
    env = os.environ.copy()
    env["OSA_ENFORCEMENT_STATE_DIR"] = str(tmp_path / "state")
    return env


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    repository = tmp_path / "repo"
    (repository / "server").mkdir(parents=True)
    (repository / "other").mkdir(parents=True)
    return repository


def _runtime_payload(repository: str) -> dict:
    return {
        "task": "A01",
        "goal": "A01",
        "context": {
            "constraints": ["[GODMODE A01] read first"],
            "requirements": ["[GODMODE A01 EVIDENCE] proof"],
            "decisions": [],
            "known_facts": {
                "godmode_policy": {
                    "card_id": "A01",
                    "source": "OSA-EXECUTE-v3",
                }
            },
            "repository": repository,
            "commit_sha": "deadbeef",
        },
        "environment": "development",
        "approvals": [],
    }


def _payload_digest(payload: dict) -> str:
    canonical = json.dumps(
        payload,
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
    ).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


def _v3_response(
    *,
    repository: str,
    allowed_scope: list[str] | None = None,
    source_commit_sha: str = V3_SOURCE_SHA,
    target_source_commit_before: str | None = "deadbeef",
    card_id: str = "A01",
    runtime_payload: dict | None = None,
) -> dict:
    payload = runtime_payload or _runtime_payload(repository)
    return {
        "authority": "OSA-EXECUTE-V3",
        "status": "AUTHORIZED",
        "authorization_id": "auth-1",
        "source_commit_sha": source_commit_sha,
        "repository": repository,
        "allowed_scope": allowed_scope or [],
        "target_source_commit_before": target_source_commit_before,
        "card_id": card_id,
        "risk": "R1",
        "task_digest": "a" * 64,
        "runtime_payload_digest": _payload_digest(payload),
        "runtime_payload": payload,
        "flow": "TASK -> GODMODE_V3 -> CARD_POLICY -> RUNTIME_V2",
    }


def _runtime_open(
    *,
    repository: str,
    allowed_scope: list[str] | None = None,
    expected_source_commit: str | None = "deadbeef",
) -> dict:
    return {
        "mission_version": 1,
        "state": "HOST_ACTION_REQUIRED",
        "context": {
            "mission_id": "mission-1",
            "pending_host_action": {
                "action_id": "action-1",
                "mission_id": "mission-1",
                "skill_id": "backend.platform-engineering",
                "operation": "implement_backend_change",
                "repository": repository,
                "expected_source_commit": expected_source_commit,
                "allowed_scope": allowed_scope or [],
                "instructions": "do it",
                "constraints": [],
                "required_evidence": ["x"],
                "attempt": 1,
            },
        },
    }


def _runtime_terminal(state: str = "COMPLETED") -> dict:
    return {
        "mission_version": 2,
        "state": state,
        "context": {"mission_id": "mission-1", "pending_host_action": None},
        "resume": {"duplicate": False},
    }


def _post(tool_name: str, response: dict, session_id: str, env: dict[str, str]) -> None:
    code, _, stderr = _run(
        "osa_posttooluse_v3.py",
        {
            "session_id": session_id,
            "tool_name": tool_name,
            "tool_input": {},
            "tool_response": response,
        },
        env,
    )
    assert code == 0, stderr


def _pre(
    tool_name: str,
    tool_input: dict,
    session_id: str,
    env: dict[str, str],
    cwd: Path,
) -> dict | None:
    code, parsed, stderr = _run(
        "osa_pretooluse_v3.py",
        {
            "session_id": session_id,
            "tool_name": tool_name,
            "tool_input": tool_input,
            "cwd": str(cwd),
        },
        env,
    )
    assert code == 0, stderr
    return parsed


def _pre_edit(path: Path, session_id: str, env: dict[str, str], cwd: Path) -> dict | None:
    return _pre(
        "Edit",
        {"file_path": str(path), "old_string": "a", "new_string": "b"},
        session_id,
        env,
        cwd,
    )


def _pre_bash(command: str, session_id: str, env: dict[str, str], cwd: Path) -> dict | None:
    return _pre("Bash", {"command": command}, session_id, env, cwd)


def test_runtimev2_run_tool_denied_before_v3(hook_env, repo):
    payload = _runtime_payload(str(repo))
    result = _pre(
        "mcp__osa_runtime_v2__osa_run_mission",
        {"value": payload},
        "s0",
        hook_env,
        repo,
    )
    assert _denied(result)
    assert "downstream-only" in result["hookSpecificOutput"]["permissionDecisionReason"]


def test_runtimev2_without_v3_cannot_open_mutation(hook_env, repo):
    _post("mcp__osa_runtime_v2__osa_run_mission", _runtime_open(repository=str(repo)), "s1", hook_env)
    result = _pre_edit(repo / "server" / "app.py", "s1", hook_env, repo)
    assert _denied(result)
    assert "GODMODE V3" in result["hookSpecificOutput"]["permissionDecisionReason"]


def test_v3_authorizes_exact_runtime_payload(hook_env, repo):
    payload = _runtime_payload(str(repo))
    _post(
        "mcp__osa__osagm_authorize",
        _v3_response(repository=str(repo), runtime_payload=payload),
        "s2",
        hook_env,
    )
    result = _pre(
        "mcp__osa_runtime_v2__osa_run_mission",
        {"value": payload},
        "s2",
        hook_env,
        repo,
    )
    assert not _denied(result)


def test_v3_rejects_modified_runtime_payload(hook_env, repo):
    payload = _runtime_payload(str(repo))
    _post(
        "mcp__osa__osagm_authorize",
        _v3_response(repository=str(repo), runtime_payload=payload),
        "s3",
        hook_env,
    )
    modified = json.loads(json.dumps(payload))
    modified["context"]["constraints"] = []
    result = _pre(
        "mcp__osa_runtime_v2__osa_run_mission",
        {"value": modified},
        "s3",
        hook_env,
        repo,
    )
    assert _denied(result)
    assert "exact GODMODE policy payload" in result["hookSpecificOutput"]["permissionDecisionReason"]


def test_v3_then_runtimev2_allows_bound_scope(hook_env, repo):
    _post(
        "mcp__osa__osagm_authorize",
        _v3_response(repository=str(repo), allowed_scope=["server/app.py"]),
        "s4",
        hook_env,
    )
    _post(
        "mcp__osa_runtime_v2__osa_run_mission",
        _runtime_open(repository=str(repo), allowed_scope=["server/app.py"]),
        "s4",
        hook_env,
    )
    assert not _denied(_pre_edit(repo / "server" / "app.py", "s4", hook_env, repo))


def test_v3_authorization_invalidates_runtime_action_opened_before_it(hook_env, repo):
    _post("mcp__osa_runtime_v2__osa_run_mission", _runtime_open(repository=str(repo)), "s5", hook_env)
    _post("mcp__osa__osagm_authorize", _v3_response(repository=str(repo)), "s5", hook_env)

    result = _pre_edit(repo / "server" / "app.py", "s5", hook_env, repo)
    assert _denied(result)
    assert "RuntimeV2 has no HOST_ACTION_REQUIRED" in result["hookSpecificOutput"]["permissionDecisionReason"]


def test_runtime_scope_cannot_exceed_v3_scope(hook_env, repo):
    _post(
        "mcp__osa__osagm_authorize",
        _v3_response(repository=str(repo), allowed_scope=["server/app.py"]),
        "s6",
        hook_env,
    )
    _post(
        "mcp__osa_runtime_v2__osa_run_mission",
        _runtime_open(repository=str(repo), allowed_scope=["other/secret.py"]),
        "s6",
        hook_env,
    )
    result = _pre_edit(repo / "other" / "secret.py", "s6", hook_env, repo)
    assert _denied(result)
    assert "scope is broader" in result["hookSpecificOutput"]["permissionDecisionReason"]


def test_unknown_v3_source_sha_fails_closed(hook_env, repo):
    _post(
        "mcp__osa__osagm_authorize",
        _v3_response(repository=str(repo), source_commit_sha="UNKNOWN"),
        "s7",
        hook_env,
    )
    payload = _runtime_payload(str(repo))
    result = _pre(
        "mcp__osa_runtime_v2__osa_run_mission",
        {"value": payload},
        "s7",
        hook_env,
        repo,
    )
    assert _denied(result)


def test_fallback_contract_cannot_mint_live_authority(hook_env, repo):
    _post(
        "mcp__osa__osagm_authorize",
        _v3_response(repository=str(repo), card_id="§0"),
        "s8",
        hook_env,
    )
    payload = _runtime_payload(str(repo))
    result = _pre(
        "mcp__osa_runtime_v2__osa_run_mission",
        {"value": payload},
        "s8",
        hook_env,
        repo,
    )
    assert _denied(result)


def test_verified_runtime_finalization_still_requires_live_v3_authority(hook_env, repo):
    _post("mcp__osa__osagm_authorize", _v3_response(repository=str(repo)), "s9", hook_env)
    _post("mcp__osa_runtime_v2__osa_run_mission", _runtime_open(repository=str(repo)), "s9", hook_env)
    _post("mcp__osa_runtime_v2__osa_resume_mission", _runtime_terminal("COMPLETED"), "s9", hook_env)

    assert not _denied(_pre_bash("git commit -m verified", "s9", hook_env, repo))
    assert not _denied(_pre_bash("git push", "s9", hook_env, repo))


def test_project_configuration_wires_v3_as_authority():
    settings = json.loads((PROJECT_DIR / ".claude" / "settings.json").read_text(encoding="utf-8"))
    hooks = settings["hooks"]

    assert "osa_pretooluse_v3.py" in hooks["PreToolUse"][0]["hooks"][0]["command"]
    assert "osa_posttooluse_v3.py" in hooks["PostToolUse"][0]["hooks"][0]["command"]
    assert "osa_stop_v3.py" in hooks["Stop"][0]["hooks"][0]["command"]

    mcp = json.loads((PROJECT_DIR / ".mcp.json").read_text(encoding="utf-8"))["mcpServers"]
    assert mcp["osa"]["args"] == ["claude_hooks/osagm_mcp_launch.py"]
    assert mcp["osa_runtime_v2"]["args"] == ["claude_hooks/osa_runtime_v2_mcp_launch.py"]
