"""Focused tests for the OSA remote-mutation gate (GitHub MCP tools + a
generic heuristic net over other MCP servers) and for the installer's
bootstrap safety (stage -> self-check -> atomic activate, settings.json
last, clean rollback on any failure).

These close the two gaps found during the first live autonomous-proof
attempt: (1) GitHub API tool calls bypassed the mutation gate entirely
because it only recognised local Edit/Write/NotebookEdit/Bash; (2) writing
.claude/settings.json directly (not through the installer) could activate
enforcement mid-setup and lock out the very session doing the setup.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

HOOKS_DIR = Path(__file__).resolve().parents[2] / "claude_hooks"

# Shared with the installer bootstrap tests below: every adapter file except
# osa_pretooluse.py itself, which each test deliberately overwrites with a
# broken stand-in to force a self-check failure.
_NON_PRETOOLUSE_ADAPTER_FILES = (
    "osa_gate_state.py",
    "osa_bash_classify.py",
    "osa_mcp_tool_classify.py",
    "osa_posttooluse.py",
    "osa_stop.py",
)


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


def _pre(
    tool_name: str, tool_input: dict, session_id: str, env: dict[str, str], cwd: str = "/tmp"
) -> dict | None:
    code, parsed, stderr = _run(
        "osa_pretooluse.py",
        {"session_id": session_id, "tool_name": tool_name, "tool_input": tool_input, "cwd": cwd},
        env,
    )
    assert code == 0, stderr
    return parsed


def _post(tool_name: str, tool_response: dict, session_id: str, env: dict[str, str]) -> None:
    code, _, stderr = _run(
        "osa_posttooluse.py",
        {"session_id": session_id, "tool_name": tool_name, "tool_input": {}, "tool_response": tool_response},
        env,
    )
    assert code == 0, stderr


def _post_tool(
    tool_name: str, tool_input: dict, tool_response: dict, session_id: str, env: dict[str, str]
) -> None:
    """PostToolUse for a non-OSA tool -- used to observe a finalize actually
    happening, which is what spends the authorization."""
    code, _, stderr = _run(
        "osa_posttooluse.py",
        {
            "session_id": session_id,
            "tool_name": tool_name,
            "tool_input": tool_input,
            "tool_response": tool_response,
        },
        env,
    )
    assert code == 0, stderr


@pytest.fixture
def hook_env(tmp_path: Path) -> dict[str, str]:
    import os

    env = os.environ.copy()
    env["OSA_ENFORCEMENT_STATE_DIR"] = str(tmp_path / "state")
    return env


def _run_mission_response(
    *,
    mission_id: str = "mission-1",
    action_id: str = "action-1",
    repository: str = "HazEOskA/osa-execution-force-skills",
    allowed_scope: list[str] | None = None,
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
                "expected_source_commit": "deadbeef",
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


# --------------------------------------------------------------------------
# GitHub write / commit / merge without a mission -> DENIED
# --------------------------------------------------------------------------


def test_github_create_or_update_file_without_mission_denied(hook_env):
    result = _pre(
        "mcp__github__create_or_update_file",
        {"owner": "HazEOskA", "repo": "osa-execution-force-skills", "path": "app/main.py", "content": "x"},
        "gh1",
        hook_env,
    )
    assert _is_denied(result)


def test_github_push_files_without_mission_denied(hook_env):
    result = _pre(
        "mcp__github__push_files",
        {
            "owner": "HazEOskA",
            "repo": "osa-execution-force-skills",
            "branch": "main",
            "files": [{"path": "x.py", "content": "y"}],
        },
        "gh2",
        hook_env,
    )
    assert _is_denied(result)


def test_github_delete_file_without_mission_denied(hook_env):
    result = _pre(
        "mcp__github__delete_file",
        {"owner": "HazEOskA", "repo": "osa-execution-force-skills", "path": "app/main.py"},
        "gh3",
        hook_env,
    )
    assert _is_denied(result)


def test_github_merge_pull_request_without_mission_denied(hook_env):
    result = _pre(
        "mcp__github__merge_pull_request",
        {"owner": "HazEOskA", "repo": "osa-execution-force-skills", "pullNumber": 1},
        "gh4",
        hook_env,
    )
    assert _is_denied(result)


def test_github_update_pull_request_branch_without_mission_denied(hook_env):
    result = _pre(
        "mcp__github__update_pull_request_branch",
        {"owner": "HazEOskA", "repo": "osa-execution-force-skills", "pullNumber": 1},
        "gh5",
        hook_env,
    )
    assert _is_denied(result)


# --------------------------------------------------------------------------
# Read-only GitHub operations -> ALLOWED, with or without a mission
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "tool_name,tool_input",
    [
        ("mcp__github__get_file_contents", {"owner": "HazEOskA", "repo": "osa-execution-force-skills"}),
        ("mcp__github__list_branches", {"owner": "HazEOskA", "repo": "osa-execution-force-skills"}),
        ("mcp__github__search_code", {"query": "def main"}),
        ("mcp__github__get_me", {}),
        ("mcp__github__list_pull_requests", {"owner": "HazEOskA", "repo": "osa-execution-force-skills"}),
    ],
)
def test_github_read_only_operations_allowed(hook_env, tool_name, tool_input):
    result = _pre(tool_name, tool_input, "gh6", hook_env)
    assert not _is_denied(result)


# --------------------------------------------------------------------------
# Valid host action: scoped remote mutation permitted, out-of-scope/wrong
# repo still denied, finalize (merge) still gated on verification
# --------------------------------------------------------------------------


def test_github_write_in_scope_allowed_with_open_host_action(hook_env):
    _post(
        "osa_run_mission",
        _run_mission_response(allowed_scope=["app/main.py"]),
        "gh7",
        hook_env,
    )
    result = _pre(
        "mcp__github__create_or_update_file",
        {"owner": "HazEOskA", "repo": "osa-execution-force-skills", "path": "app/main.py", "content": "x"},
        "gh7",
        hook_env,
    )
    assert not _is_denied(result)


def test_github_write_out_of_scope_denied_with_open_host_action(hook_env):
    _post(
        "osa_run_mission",
        _run_mission_response(allowed_scope=["app/main.py"]),
        "gh8",
        hook_env,
    )
    result = _pre(
        "mcp__github__create_or_update_file",
        {
            "owner": "HazEOskA",
            "repo": "osa-execution-force-skills",
            "path": "app/other_secret.py",
            "content": "x",
        },
        "gh8",
        hook_env,
    )
    assert _is_denied(result)


def test_github_write_wrong_repository_denied(hook_env):
    _post(
        "osa_run_mission",
        _run_mission_response(
            repository="HazEOskA/osa-execution-force-skills", allowed_scope=["app/main.py"]
        ),
        "gh9",
        hook_env,
    )
    result = _pre(
        "mcp__github__create_or_update_file",
        {"owner": "SomeoneElse", "repo": "unrelated-repo", "path": "app/main.py", "content": "x"},
        "gh9",
        hook_env,
    )
    assert _is_denied(result)


def test_github_merge_denied_even_with_open_host_action_until_verified(hook_env):
    _post("osa_run_mission", _run_mission_response(), "gh10", hook_env)
    result = _pre(
        "mcp__github__merge_pull_request",
        {"owner": "HazEOskA", "repo": "osa-execution-force-skills", "pullNumber": 1},
        "gh10",
        hook_env,
    )
    assert _is_denied(result)


def test_github_merge_allowed_after_verified(hook_env):
    _post("osa_run_mission", _run_mission_response(), "gh11", hook_env)
    _post("osa_resume_mission", _terminal_response(state="COMPLETED"), "gh11", hook_env)
    result = _pre(
        "mcp__github__merge_pull_request",
        {"owner": "HazEOskA", "repo": "osa-execution-force-skills", "pullNumber": 1},
        "gh11",
        hook_env,
    )
    assert not _is_denied(result)


# --------------------------------------------------------------------------
# Generic (non-GitHub) MCP tool heuristic
# --------------------------------------------------------------------------


def test_generic_mcp_write_verb_tool_denied_without_mission(hook_env):
    result = _pre("mcp__Slack__slack_send_message", {"channel": "x", "text": "y"}, "gen1", hook_env)
    assert _is_denied(result)


def test_generic_mcp_read_verb_tool_allowed(hook_env):
    result = _pre("mcp__Slack__slack_read_channel", {"channel": "x"}, "gen2", hook_env)
    assert not _is_denied(result)


# --------------------------------------------------------------------------
# Installer bootstrap safety: self-check before activation, atomic, no
# half-active enforcement on failure
# --------------------------------------------------------------------------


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


def test_installer_self_check_failure_refuses_install_and_leaves_no_trace(installer_env, tmp_path: Path):
    # A deliberately-broken source tree: osa_pretooluse.py raises instead of
    # exiting 0 on a benign self-check payload.
    broken_source = tmp_path / "broken-adapter-source"
    broken_source.mkdir()
    for filename in _NON_PRETOOLUSE_ADAPTER_FILES:
        shutil.copy2(HOOKS_DIR / filename, broken_source / filename)
    (broken_source / "osa_pretooluse.py").write_text("import sys\nsys.exit(1)\n", encoding="utf-8")

    installer_env = dict(installer_env)
    installer_env["OSA_ENFORCEMENT_SOURCE_DIR"] = str(broken_source)

    result = _run_installer("install", installer_env)
    assert result.returncode == 1
    assert "REFUSING TO INSTALL" in result.stdout

    home = Path(installer_env["OSA_ENFORCEMENT_CLAUDE_HOME"])
    assert not (home / "settings.json").exists()
    assert not (home / "osa-enforcement" / "adapter").exists()
    assert not (home / "osa-enforcement" / ".adapter-staging").exists()
    assert not (home / "osa-enforcement" / "installed_manifest.json").exists()


def test_installer_self_check_failure_does_not_disturb_previous_good_install(installer_env, tmp_path: Path):
    # First, a real, working install.
    assert _run_installer("install", installer_env).returncode == 0
    home = Path(installer_env["OSA_ENFORCEMENT_CLAUDE_HOME"])
    settings_before = (home / "settings.json").read_text(encoding="utf-8")

    # Now attempt to re-install from a broken source -- must fail without
    # touching the previously-good, already-active installation.
    broken_source = tmp_path / "broken-adapter-source-2"
    broken_source.mkdir()
    for filename in _NON_PRETOOLUSE_ADAPTER_FILES:
        shutil.copy2(HOOKS_DIR / filename, broken_source / filename)
    (broken_source / "osa_pretooluse.py").write_text("import sys\nsys.exit(1)\n", encoding="utf-8")

    broken_env = dict(installer_env)
    broken_env["OSA_ENFORCEMENT_SOURCE_DIR"] = str(broken_source)
    result = _run_installer("install", broken_env)
    assert result.returncode == 1

    assert (home / "settings.json").read_text(encoding="utf-8") == settings_before
    verify_result = _run_installer("verify", installer_env)
    assert verify_result.returncode == 0
    assert json.loads(verify_result.stdout)["healthy"] is True


def test_installer_uninstall_still_removes_only_osa_owned_hooks_with_new_bootstrap(installer_env):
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
    assert pretooluse[0]["hooks"][0]["command"] == "echo mine"
    assert not (home / "osa-enforcement").exists() or not any((home / "osa-enforcement").iterdir())


# --------------------------------------------------------------------------
# Verified-finalization authorization
#
# osa_resume_mission -> COMPLETED clears pending_host_action, which used to
# take allowed_repository with it -- leaving FINALIZE_MUTATING operations
# unable to prove they targeted the repository OSA had just verified, so a
# legitimate merge was denied against its own repo. The state model now
# retains a bounded authorization carrying that provenance and nothing else:
# it can finalize the verified work, and cannot reopen a mutation window.
# --------------------------------------------------------------------------


def _state_path(env: dict[str, str], session_id: str) -> Path:
    return Path(env["OSA_ENFORCEMENT_STATE_DIR"]) / f"{session_id}.json"


def _read_state(env: dict[str, str], session_id: str) -> dict:
    return json.loads(_state_path(env, session_id).read_text(encoding="utf-8"))


def _write_state(env: dict[str, str], session_id: str, state: dict) -> None:
    path = _state_path(env, session_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(state), encoding="utf-8")


def _verified_session(session_id: str, env: dict[str, str], **kwargs) -> None:
    """Drive a session through open-action -> OSA-verified completion using
    the real hooks, exactly as a live session would."""
    _post("osa_run_mission", _run_mission_response(**kwargs), session_id, env)
    _post(
        "osa_resume_mission",
        _terminal_response(mission_id=kwargs.get("mission_id", "mission-1"), state="COMPLETED"),
        session_id,
        env,
    )


def _merge(session_id: str, env: dict[str, str], *, owner="HazEOskA", repo="osa-execution-force-skills"):
    return _pre(
        "mcp__github__merge_pull_request", {"owner": owner, "repo": repo, "pullNumber": 1}, session_id, env
    )


def test_verified_resume_grants_a_bounded_finalization_authorization(hook_env):
    _verified_session("fin1", hook_env)
    authorization = _read_state(hook_env, "fin1")["finalization"]
    assert authorization["permitted"] is True
    assert authorization["repository"] == "HazEOskA/osa-execution-force-skills"
    assert authorization["mission_id"] == "mission-1"
    assert authorization["action_id"] == "action-1"
    assert authorization["result_state"] == "COMPLETED"
    assert authorization["expires_at"] > authorization["granted_at"]
    # Provenance only: nothing here can widen what may be edited.
    assert "allowed_scope" not in authorization


def test_verified_resume_allows_in_scope_github_finalize(hook_env):
    _verified_session("fin2", hook_env)
    assert not _is_denied(_merge("fin2", hook_env))


def test_verified_resume_denies_a_new_edit(hook_env, tmp_path: Path):
    _verified_session("fin3", hook_env, repository=str(tmp_path))
    code, parsed, stderr = _run(
        "osa_pretooluse.py",
        {
            "session_id": "fin3",
            "tool_name": "Edit",
            "tool_input": {"file_path": str(tmp_path / "app.py"), "old_string": "a", "new_string": "b"},
            "cwd": str(tmp_path),
        },
        hook_env,
    )
    assert code == 0, stderr
    assert _is_denied(parsed)


def test_verified_resume_denies_a_new_github_file_write(hook_env):
    _verified_session("fin4", hook_env)
    result = _pre(
        "mcp__github__create_or_update_file",
        {
            "owner": "HazEOskA",
            "repo": "osa-execution-force-skills",
            "path": "app/main.py",
            "content": "x",
        },
        "fin4",
        hook_env,
    )
    assert _is_denied(result)


def test_verified_resume_denies_finalize_against_the_wrong_repository(hook_env):
    _verified_session("fin5", hook_env)
    result = _merge("fin5", hook_env, owner="attacker", repo="somewhere-else")
    assert _is_denied(result)


def test_failed_resume_denies_finalize(hook_env):
    _post("osa_run_mission", _run_mission_response(), "fin6", hook_env)
    _post("osa_resume_mission", _terminal_response(state="FAILED"), "fin6", hook_env)
    assert _read_state(hook_env, "fin6")["finalization"] is None
    assert _is_denied(_merge("fin6", hook_env))


def test_blocked_resume_denies_finalize(hook_env):
    _post("osa_run_mission", _run_mission_response(), "fin7", hook_env)
    _post("osa_resume_mission", _terminal_response(state="BLOCKED"), "fin7", hook_env)
    assert _is_denied(_merge("fin7", hook_env))


def test_completed_mission_this_session_never_worked_on_authorizes_nothing(hook_env):
    # No host action was ever opened here -- a COMPLETED response alone must
    # not mint an authorization.
    _post("osa_get_mission", _terminal_response(state="COMPLETED"), "fin8", hook_env)
    assert _read_state(hook_env, "fin8")["finalization"] is None
    assert _is_denied(_merge("fin8", hook_env))


def test_stale_authorization_from_another_mission_denies_finalize(hook_env):
    _verified_session("fin9", hook_env)
    state = _read_state(hook_env, "fin9")
    # The session has moved on to a different mission; the old
    # authorization must not follow it.
    state["mission_id"] = "mission-2"
    _write_state(hook_env, "fin9", state)
    assert _is_denied(_merge("fin9", hook_env))


def test_expired_authorization_denies_finalize(hook_env):
    _verified_session("fin10", hook_env)
    state = _read_state(hook_env, "fin10")
    state["finalization"]["expires_at"] = state["finalization"]["granted_at"] - 1
    _write_state(hook_env, "fin10", state)
    assert _is_denied(_merge("fin10", hook_env))


def test_authorization_is_spent_by_the_finalize_it_authorized(hook_env):
    _verified_session("fin11", hook_env)
    assert not _is_denied(_merge("fin11", hook_env))
    _post_tool(
        "mcp__github__merge_pull_request",
        {"owner": "HazEOskA", "repo": "osa-execution-force-skills", "pullNumber": 1},
        {"merged": True},
        "fin11",
        hook_env,
    )
    assert _read_state(hook_env, "fin11")["finalization"]["permitted"] is False
    assert _is_denied(_merge("fin11", hook_env))


def test_local_commit_does_not_spend_the_authorization_that_push_still_needs(hook_env, tmp_path: Path):
    _verified_session("fin12", hook_env, repository=str(tmp_path))
    _post_tool("Bash", {"command": "git commit -m done"}, {"stdout": "ok"}, "fin12", hook_env)
    assert _read_state(hook_env, "fin12")["finalization"]["permitted"] is True
    code, parsed, stderr = _run(
        "osa_pretooluse.py",
        {
            "session_id": "fin12",
            "tool_name": "Bash",
            "tool_input": {"command": "git push"},
            "cwd": str(tmp_path),
        },
        hook_env,
    )
    assert code == 0, stderr
    assert not _is_denied(parsed)


def test_session_end_closes_an_unspent_finalization_window(hook_env):
    _verified_session("fin13", hook_env)
    code, parsed, stderr = _run("osa_stop.py", {"session_id": "fin13", "stop_hook_active": False}, hook_env)
    assert code == 0, stderr
    assert parsed is None or parsed.get("decision") != "block"
    assert _read_state(hook_env, "fin13")["finalization"]["permitted"] is False
    assert _is_denied(_merge("fin13", hook_env))
