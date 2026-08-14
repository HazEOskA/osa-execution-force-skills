"""Focused tests for OSA Claude Code host enforcement v1.

Every test invokes the real adapter scripts as subprocesses with real JSON
on stdin -- nothing about the hook logic itself is mocked. Each test gets
an isolated OSA_ENFORCEMENT_STATE_DIR / OSA_ENFORCEMENT_CLAUDE_HOME so tests
never touch the real user's ~/.claude.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

HOOKS_DIR = Path(__file__).resolve().parents[2] / "claude_hooks"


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


def _is_denied(parsed: dict | None) -> bool:
    if not parsed:
        return False
    return parsed.get("hookSpecificOutput", {}).get("permissionDecision") == "deny"


def _is_stop_blocked(parsed: dict | None) -> bool:
    return bool(parsed and parsed.get("decision") == "block")


@pytest.fixture
def hook_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, str]:
    import os

    env = os.environ.copy()
    env["OSA_ENFORCEMENT_STATE_DIR"] = str(tmp_path / "state")
    return env


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    repository = tmp_path / "repo"
    (repository / "server").mkdir(parents=True)
    (repository / "other").mkdir(parents=True)
    return repository


def _run_mission_response(
    *,
    mission_id: str = "mission-1",
    action_id: str = "action-1",
    repository: str,
    allowed_scope: list[str] | None = None,
    expected_source_commit: str | None = "deadbeef",
) -> dict:
    return {
        "mission_version": 1,
        "state": "HOST_ACTION_REQUIRED",
        "context": {
            "mission_id": mission_id,
            "pending_host_action": {
                "action_id": action_id,
                "mission_id": mission_id,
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


def _terminal_response(*, mission_id: str = "mission-1", state: str) -> dict:
    return {
        "mission_version": 2,
        "state": state,
        "context": {"mission_id": mission_id, "pending_host_action": None},
        "resume": {"duplicate": False},
    }


def _post(tool_name: str, tool_response: dict, session_id: str, env: dict[str, str]) -> None:
    code, _, stderr = _run(
        "osa_posttooluse.py",
        {"session_id": session_id, "tool_name": tool_name, "tool_input": {}, "tool_response": tool_response},
        env,
    )
    assert code == 0, stderr


def _pre_edit(path: Path, session_id: str, env: dict[str, str], cwd: Path) -> dict | None:
    code, parsed, stderr = _run(
        "osa_pretooluse.py",
        {
            "session_id": session_id,
            "tool_name": "Edit",
            "tool_input": {"file_path": str(path), "old_string": "a", "new_string": "b"},
            "cwd": str(cwd),
        },
        env,
    )
    assert code == 0, stderr
    return parsed


def _pre_write(path: Path, session_id: str, env: dict[str, str], cwd: Path) -> dict | None:
    code, parsed, stderr = _run(
        "osa_pretooluse.py",
        {
            "session_id": session_id,
            "tool_name": "Write",
            "tool_input": {"file_path": str(path), "content": "hi"},
            "cwd": str(cwd),
        },
        env,
    )
    assert code == 0, stderr
    return parsed


def _pre_bash(command: str, session_id: str, env: dict[str, str], cwd: Path) -> dict | None:
    code, parsed, stderr = _run(
        "osa_pretooluse.py",
        {"session_id": session_id, "tool_name": "Bash", "tool_input": {"command": command}, "cwd": str(cwd)},
        env,
    )
    assert code == 0, stderr
    return parsed


def _stop(session_id: str, env: dict[str, str]) -> dict | None:
    code, parsed, stderr = _run("osa_stop.py", {"session_id": session_id, "stop_hook_active": False}, env)
    assert code == 0, stderr
    return parsed


# 1/2/3/4 -----------------------------------------------------------------


def test_edit_without_mission_denied(hook_env, repo):
    result = _pre_edit(repo / "server" / "app.py", "s1", hook_env, repo)
    assert _is_denied(result)


def test_write_without_mission_denied(hook_env, repo):
    result = _pre_write(repo / "server" / "new.py", "s2", hook_env, repo)
    assert _is_denied(result)


def test_mutating_bash_without_mission_denied(hook_env, repo):
    result = _pre_bash("rm -rf server/app.py", "s3", hook_env, repo)
    assert _is_denied(result)


@pytest.mark.parametrize(
    "command",
    [
        "git status",
        "git diff",
        "git log --oneline",
        "ls -la",
        "cat server/app.py",
        "pwd",
        "grep foo -r .",
        "pytest -q",
        "python3 -m pytest tests/ -q",
        "ruff check .",
        "mypy app",
    ],
)
def test_read_only_inspection_without_mission_allowed(hook_env, repo, command):
    result = _pre_bash(command, "s4", hook_env, repo)
    assert not _is_denied(result)


# 5/6/7/8 -------------------------------------------------------------------


def test_valid_run_mission_opens_gate(hook_env, repo):
    _post(
        "mcp__osa__osa_run_mission",
        _run_mission_response(repository=str(repo), allowed_scope=["server/app.py"]),
        "s5",
        hook_env,
    )
    result = _pre_edit(repo / "server" / "app.py", "s5", hook_env, repo)
    assert not _is_denied(result)


def test_edit_inside_allowed_scope_allowed(hook_env, repo):
    _post(
        "osa_run_mission",
        _run_mission_response(repository=str(repo), allowed_scope=["server/app.py"]),
        "s6",
        hook_env,
    )
    result = _pre_edit(repo / "server" / "app.py", "s6", hook_env, repo)
    assert not _is_denied(result)


def test_edit_outside_allowed_scope_denied(hook_env, repo):
    _post(
        "osa_run_mission",
        _run_mission_response(repository=str(repo), allowed_scope=["server/app.py"]),
        "s7",
        hook_env,
    )
    result = _pre_edit(repo / "other" / "secret.py", "s7", hook_env, repo)
    assert _is_denied(result)


def test_wrong_repository_denied(hook_env, repo, tmp_path):
    other_repo = tmp_path / "other-repo"
    (other_repo / "server").mkdir(parents=True)
    _post("osa_run_mission", _run_mission_response(repository=str(repo)), "s8", hook_env)
    result = _pre_edit(other_repo / "server" / "app.py", "s8", hook_env, other_repo)
    assert _is_denied(result)


# 9 --------------------------------------------------------------------------


def test_stale_mission_state_refreshed_and_denied(hook_env, repo):
    _post(
        "osa_run_mission",
        _run_mission_response(repository=str(repo), allowed_scope=["server/app.py"]),
        "s9",
        hook_env,
    )
    assert not _is_denied(_pre_edit(repo / "server" / "app.py", "s9", hook_env, repo))
    # OSA independently moved on (e.g. another worker already resumed this
    # mission) -- refreshing via osa_get_mission must close the local window.
    _post("osa_get_mission", _terminal_response(state="BLOCKED"), "s9", hook_env)
    result = _pre_edit(repo / "server" / "app.py", "s9", hook_env, repo)
    assert _is_denied(result)


# 10/11 ------------------------------------------------------------------


def test_commit_denied_while_host_result_pending(hook_env, repo):
    _post("osa_run_mission", _run_mission_response(repository=str(repo)), "s10", hook_env)
    result = _pre_bash("git commit -m wip", "s10", hook_env, repo)
    assert _is_denied(result)


def test_push_denied_while_host_result_pending(hook_env, repo):
    _post("osa_run_mission", _run_mission_response(repository=str(repo)), "s11", hook_env)
    result = _pre_bash("git push", "s11", hook_env, repo)
    assert _is_denied(result)


# 12/13 ------------------------------------------------------------------


def test_resume_with_failed_verification_keeps_completion_denied(hook_env, repo):
    _post("osa_run_mission", _run_mission_response(repository=str(repo)), "s12", hook_env)
    _post("osa_resume_mission", _terminal_response(state="FAILED"), "s12", hook_env)
    assert _is_denied(_pre_bash("git commit -m wip", "s12", hook_env, repo))
    assert _is_denied(_pre_bash("git push", "s12", hook_env, repo))
    assert _is_stop_blocked(_stop("s12", hook_env))


def test_resume_with_verified_result_unlocks_completion(hook_env, repo):
    _post("osa_run_mission", _run_mission_response(repository=str(repo)), "s13", hook_env)
    _post("osa_resume_mission", _terminal_response(state="COMPLETED"), "s13", hook_env)
    assert not _is_denied(_pre_bash("git commit -m wip", "s13", hook_env, repo))
    assert not _is_denied(_pre_bash("git push", "s13", hook_env, repo))


# 14/15 --------------------------------------------------------------------


def test_stop_blocked_while_host_action_pending(hook_env, repo):
    _post("osa_run_mission", _run_mission_response(repository=str(repo)), "s14", hook_env)
    assert _is_stop_blocked(_stop("s14", hook_env))


def test_stop_allowed_after_verified_completion(hook_env, repo):
    _post("osa_run_mission", _run_mission_response(repository=str(repo)), "s15", hook_env)
    _post("osa_resume_mission", _terminal_response(state="COMPLETED"), "s15", hook_env)
    assert not _is_stop_blocked(_stop("s15", hook_env))


def test_stop_allowed_for_session_that_never_engaged_osa(hook_env):
    assert not _is_stop_blocked(_stop("s15b", hook_env))


# 16 --------------------------------------------------------------------


def test_session_restart_refresh_reopens_gate_from_osa(hook_env, repo):
    # Simulates a brand-new process (no prior state) whose first action is a
    # recovery osa_get_mission call -- the gate must open from that alone.
    _post(
        "osa_get_mission",
        _run_mission_response(repository=str(repo), allowed_scope=["server/app.py"]),
        "s16",
        hook_env,
    )
    assert not _is_denied(_pre_edit(repo / "server" / "app.py", "s16", hook_env, repo))


# 17 --------------------------------------------------------------------


def test_malformed_local_state_fails_closed(hook_env, repo):
    state_dir = Path(hook_env["OSA_ENFORCEMENT_STATE_DIR"])
    state_dir.mkdir(parents=True, exist_ok=True)
    (state_dir / "s17.json").write_text("{not valid json", encoding="utf-8")
    result = _pre_edit(repo / "server" / "app.py", "s17", hook_env, repo)
    assert _is_denied(result)


# 18/19 -- installer -------------------------------------------------------


@pytest.fixture
def installer_env(tmp_path: Path) -> dict[str, str]:
    import os

    fake_home = tmp_path / "claude-home"
    fake_home.mkdir()
    env = os.environ.copy()
    env["OSA_ENFORCEMENT_CLAUDE_HOME"] = str(fake_home)
    return env


def _run_installer(action: str, env: dict[str, str]) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(HOOKS_DIR / "install_osa_enforcement.py"), action],
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )


def test_installer_preserves_existing_non_osa_hooks(installer_env):
    home = Path(installer_env["OSA_ENFORCEMENT_CLAUDE_HOME"])
    settings_path = home / "settings.json"
    settings_path.write_text(
        json.dumps(
            {
                "theme": "dark",
                "hooks": {
                    "PreToolUse": [
                        {"matcher": "Bash", "hooks": [{"type": "command", "command": "echo mine"}]}
                    ]
                },
            }
        ),
        encoding="utf-8",
    )
    result = _run_installer("install", installer_env)
    assert result.returncode == 0, result.stderr
    settings = json.loads(settings_path.read_text(encoding="utf-8"))
    assert settings["theme"] == "dark"
    pretooluse = settings["hooks"]["PreToolUse"]
    assert any(
        block.get("matcher") == "Bash"
        and any(item.get("command") == "echo mine" for item in block.get("hooks", []))
        for block in pretooluse
    )
    # OSA's own PreToolUse registration deliberately carries no "matcher" at
    # all (it must see every tool call, including MCP tools, and decide
    # internally) -- assert that shape rather than a name-restricted regex.
    assert any(
        "matcher" not in block
        and any("osa_pretooluse.py" in item.get("command", "") for item in block.get("hooks", []))
        for block in pretooluse
    )


def test_installer_uninstall_removes_only_osa_owned_hooks(installer_env):
    home = Path(installer_env["OSA_ENFORCEMENT_CLAUDE_HOME"])
    settings_path = home / "settings.json"
    settings_path.write_text(
        json.dumps(
            {
                "theme": "dark",
                "hooks": {
                    "PreToolUse": [
                        {"matcher": "Bash", "hooks": [{"type": "command", "command": "echo mine"}]}
                    ]
                },
            }
        ),
        encoding="utf-8",
    )
    assert _run_installer("install", installer_env).returncode == 0
    result = _run_installer("uninstall", installer_env)
    assert result.returncode == 0, result.stderr
    settings = json.loads(settings_path.read_text(encoding="utf-8"))
    assert settings["theme"] == "dark"
    pretooluse = settings["hooks"]["PreToolUse"]
    assert len(pretooluse) == 1
    assert pretooluse[0]["matcher"] == "Bash"
    assert pretooluse[0]["hooks"][0]["command"] == "echo mine"
    assert not (home / "osa-enforcement" / "adapter").exists()
    assert not (home / "osa-enforcement" / "installed_manifest.json").exists()


def test_installer_verify_reports_healthy_after_install(installer_env):
    assert _run_installer("install", installer_env).returncode == 0
    result = _run_installer("verify", installer_env)
    assert result.returncode == 0
    assert json.loads(result.stdout)["healthy"] is True


# 20 --------------------------------------------------------------------


def test_mcp_surface_remains_exactly_five_tools():
    import asyncio

    import app.mcp_server as mcp_server

    tools = asyncio.run(mcp_server.mcp.list_tools())
    assert sorted(tool.name for tool in tools) == sorted(
        [
            "osa_resolve_skill",
            "osa_run_mission",
            "osa_get_mission",
            "osa_resume_mission",
            "osa_runtime_info",
        ]
    )


# 21 -- local finalize is confined by the verified authorization ----------


def _git_init(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q", str(path)], check=True, capture_output=True)
    return path


def test_verified_push_allowed_inside_the_verified_repository(hook_env, tmp_path):
    repository = _git_init(tmp_path / "verified-repo")
    _post("osa_run_mission", _run_mission_response(repository=str(repository)), "s21", hook_env)
    _post("osa_resume_mission", _terminal_response(state="COMPLETED"), "s21", hook_env)
    assert not _is_denied(_pre_bash("git push", "s21", hook_env, repository))


def test_verified_push_denied_from_a_different_repository(hook_env, tmp_path):
    # The mutation window is closed by now, so the repository confinement
    # can only come from the finalization authorization. A verified action
    # for one repository must not authorize publishing from another.
    verified = _git_init(tmp_path / "verified-repo")
    elsewhere = _git_init(tmp_path / "somewhere-else")
    _post("osa_run_mission", _run_mission_response(repository=str(verified)), "s22", hook_env)
    _post("osa_resume_mission", _terminal_response(state="COMPLETED"), "s22", hook_env)
    assert _is_denied(_pre_bash("git push", "s22", hook_env, elsewhere))
