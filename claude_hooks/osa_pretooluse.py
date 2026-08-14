#!/usr/bin/env python3
"""OSA PreToolUse enforcement hook.

Denies substantive repository mutation (Edit/Write/NotebookEdit, and Bash
commands classified as mutating) unless the current Claude Code session has
an OSA host action open (mission_state == HOST_ACTION_REQUIRED), and further
confines it to the action's bound repository and scope. git commit/push are
held to a stricter bar: they require OSA to have already verified the
submitted host action (mission_state == COMPLETED after osa_resume_mission).

stdlib only. Reads the hook payload from stdin, writes a deny decision (or
nothing, to allow normal permission handling to proceed) to stdout, and
always exits 0 -- OSA's decision is expressed in the JSON payload, not the
exit code, so a hook bug never accidentally hard-blocks Claude Code itself.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import osa_bash_classify as bash_classify  # noqa: E402
import osa_gate_state as gate_state  # noqa: E402

MUTATING_FILE_TOOLS = {"Edit", "Write", "NotebookEdit"}


def _target_path(tool_name: str, tool_input: dict) -> str | None:
    if tool_name == "NotebookEdit":
        return tool_input.get("notebook_path")
    return tool_input.get("file_path")


def _within_scope(relative_path: str, allowed_scope: list[str]) -> bool:
    if not allowed_scope:
        return True
    return any(
        relative_path == scope or relative_path.startswith(scope.rstrip("/") + "/") for scope in allowed_scope
    )


def _resolve(path_str: str, cwd: str | None) -> Path | None:
    candidate = Path(path_str)
    if not candidate.is_absolute():
        candidate = Path(cwd or ".") / candidate
    try:
        return candidate.resolve()
    except OSError:
        return None


def evaluate_file_mutation(tool_name: str, tool_input: dict, cwd: str | None, state: dict) -> str | None:
    path_str = _target_path(tool_name, tool_input)
    if not path_str:
        return f"OSA enforcement: cannot determine target file for {tool_name}; denying conservatively."
    if not gate_state.has_open_host_action(state):
        return (
            "OSA enforcement: no active OSA host action for this session. Call osa_resolve_skill / "
            "osa_run_mission and wait for HOST_ACTION_REQUIRED before editing repository files."
        )
    repository = state.get("allowed_repository")
    if not repository:
        return "OSA enforcement: host action has no bound repository; denying conservatively."
    target_resolved = _resolve(path_str, cwd)
    repo_resolved = _resolve(repository, cwd)
    if target_resolved is None or repo_resolved is None:
        return "OSA enforcement: could not resolve target/repository path; denying conservatively."
    try:
        relative = target_resolved.relative_to(repo_resolved)
    except ValueError:
        return f"OSA enforcement: target file is outside the OSA-authorized repository ({repository})."
    scope = state.get("allowed_scope") or []
    relative_posix = str(relative).replace(os.sep, "/")
    if not _within_scope(relative_posix, scope):
        return f"OSA enforcement: target file is outside the OSA-authorized action scope ({scope})."
    return None


def evaluate_bash(tool_input: dict, state: dict) -> str | None:
    command = tool_input.get("command") or ""
    category = bash_classify.classify_command(command)
    if category == bash_classify.SAFE_READONLY:
        return None
    if category == bash_classify.PUSH:
        if not gate_state.is_verified(state):
            return (
                "OSA enforcement: git push is blocked until OSA has independently verified the "
                "submitted host action (osa_resume_mission -> mission COMPLETED)."
            )
        return None
    if category == bash_classify.COMMIT:
        if not gate_state.is_verified(state):
            return (
                "OSA enforcement: git commit is blocked until OSA has independently verified the "
                "submitted host action (osa_resume_mission -> mission COMPLETED)."
            )
        return None
    # MUTATING (includes anything unrecognised -- fail closed)
    if not gate_state.has_open_host_action(state):
        return (
            "OSA enforcement: no active OSA host action for this session; this shell command is "
            "classified as mutating. Call osa_resolve_skill / osa_run_mission and wait for "
            "HOST_ACTION_REQUIRED first."
        )
    return None


def evaluate(tool_name: str, tool_input: dict, cwd: str | None, state: dict) -> str | None:
    if tool_name in MUTATING_FILE_TOOLS:
        return evaluate_file_mutation(tool_name, tool_input, cwd, state)
    if tool_name == "Bash":
        return evaluate_bash(tool_input, state)
    return None


def main() -> int:
    try:
        payload = json.load(sys.stdin)
    except (json.JSONDecodeError, OSError):
        # Cannot even parse the hook payload -- do not block Claude Code
        # itself over a malformed invocation; let normal permissions apply.
        return 0
    session_id = payload.get("session_id") or "unknown-session"
    tool_name = payload.get("tool_name") or ""
    tool_input = payload.get("tool_input") or {}
    cwd = payload.get("cwd")

    state = gate_state.load_state(session_id)
    reason = evaluate(tool_name, tool_input, cwd, state)
    if reason is not None:
        print(
            json.dumps(
                {
                    "hookSpecificOutput": {
                        "hookEventName": "PreToolUse",
                        "permissionDecision": "deny",
                        "permissionDecisionReason": reason,
                    }
                }
            )
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
