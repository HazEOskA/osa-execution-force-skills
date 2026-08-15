#!/usr/bin/env python3
"""OSA PreToolUse enforcement hook.

Denies substantive repository mutation -- local (Edit/Write/NotebookEdit,
mutating Bash) and remote (GitHub MCP tools, and a conservative heuristic
net over other MCP servers) -- unless the current Claude Code session has
an OSA host action open (mission_state == HOST_ACTION_REQUIRED), and further
confines it to the action's bound repository and scope. "Finalize" surfaces
(git commit/push, GitHub merge/branch-update/workflow-trigger) are held to a
stricter bar: they require a live finalization authorization, minted only
when OSA verified the host action this session actually submitted
(mission_state == COMPLETED after osa_resume_mission). That authorization
carries the verified repository and nothing else -- it can finalize the work
OSA approved, and cannot reopen a mutation window for new edits.

stdlib only. Reads the hook payload from stdin, writes a deny decision (or
nothing, to allow normal permission handling to proceed) to stdout, and
always exits 0 -- OSA's decision is expressed in the JSON payload, not the
exit code, so a hook bug never accidentally hard-blocks Claude Code itself.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import osa_bash_classify as bash_classify  # noqa: E402
import osa_gate_state as gate_state  # noqa: E402
import osa_mcp_tool_classify as mcp_classify  # noqa: E402

MUTATING_FILE_TOOLS = {"Edit", "Write", "NotebookEdit"}


def _target_path(tool_name: str, tool_input: dict) -> str | None:
    if tool_name == "NotebookEdit":
        return tool_input.get("notebook_path")
    return tool_input.get("file_path")


def _within_scope(relative_path: str, allowed_scope: list[str]) -> bool:
    if not allowed_scope:
        return True
    relative_path = relative_path.lstrip("/")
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


def _git_toplevel(cwd: str | None) -> str | None:
    if not cwd:
        return None
    try:
        completed = subprocess.run(
            ["git", "-C", cwd, "rev-parse", "--show-toplevel"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if completed.returncode != 0:
        return None
    return completed.stdout.strip() or None


def _normalize_repo_identifier(value: str) -> str:
    normalized = value.strip()
    normalized = normalized.removeprefix("git@github.com:")
    normalized = normalized.removeprefix("https://github.com/")
    normalized = normalized.removeprefix("http://github.com/")
    normalized = normalized.removesuffix(".git")
    return normalized.strip("/").lower()


def _github_repo_matches(owner: str, repo: str, allowed_repository: str | None) -> bool:
    if not allowed_repository or not owner or not repo:
        return False
    target = f"{owner}/{repo}".lower()
    normalized_allowed = _normalize_repo_identifier(str(allowed_repository))
    return (
        normalized_allowed == target
        or normalized_allowed.endswith(f"/{target}")
        or target in normalized_allowed
    )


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


def evaluate_bash(tool_input: dict, cwd: str | None, state: dict) -> str | None:
    command = tool_input.get("command") or ""
    category = bash_classify.classify_command(command)
    if category == bash_classify.SAFE_READONLY:
        return None
    if category in (bash_classify.PUSH, bash_classify.COMMIT):
        label = "git push" if category == bash_classify.PUSH else "git commit"
        if not gate_state.is_verified(state):
            return (
                f"OSA enforcement: {label} is blocked until OSA has independently verified the "
                "submitted host action (osa_resume_mission -> mission COMPLETED)."
            )
        # The mutation window is already closed by this point, so
        # allowed_repository is gone; the finalization authorization is what
        # still remembers which repository OSA verified.
        repository = gate_state.finalization_repository(state)
        toplevel = _git_toplevel(cwd)
        if repository and toplevel:
            repo_resolved = _resolve(repository, cwd)
            toplevel_resolved = _resolve(toplevel, cwd)
            mismatch = (
                repo_resolved is not None
                and toplevel_resolved is not None
                and repo_resolved != toplevel_resolved
            )
            if mismatch:
                return (
                    f"OSA enforcement: {label} targets a repository outside the "
                    f"verified host action ({repository})."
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


def evaluate_github_tool(tool_name: str, tool_input: dict, state: dict) -> str | None:
    category, bare_name = mcp_classify.classify_github_tool(tool_name)
    if category == mcp_classify.ALLOW:
        return None
    owner = tool_input.get("owner")
    repo = tool_input.get("repo")

    if category == mcp_classify.FINALIZE_MUTATING:
        if not gate_state.is_verified(state):
            return (
                f"OSA enforcement: GitHub {bare_name} is blocked until OSA has independently "
                "verified the submitted host action (osa_resume_mission -> mission COMPLETED)."
            )
        verified_repository = gate_state.finalization_repository(state)
        if owner and repo and not _github_repo_matches(owner, repo, verified_repository):
            return (
                f"OSA enforcement: GitHub {bare_name} targets {owner}/{repo}, which is not the "
                f"repository OSA verified for this host action ({verified_repository})."
            )
        return None

    # SCOPED_MUTATING
    if not gate_state.has_open_host_action(state):
        return (
            f"OSA enforcement: no active OSA host action for this session; GitHub {bare_name} is a "
            "repository-mutating operation. Call osa_resolve_skill / osa_run_mission and wait for "
            "HOST_ACTION_REQUIRED first."
        )
    if owner and repo and not _github_repo_matches(owner, repo, state.get("allowed_repository")):
        return (
            f"OSA enforcement: GitHub {bare_name} targets a repository outside the OSA-authorized "
            f"host action ({owner}/{repo})."
        )
    if mcp_classify.is_github_file_scoped(bare_name):
        scope = state.get("allowed_scope") or []
        paths: list[str] = []
        if bare_name == "push_files":
            for item in tool_input.get("files") or []:
                if isinstance(item, dict) and item.get("path"):
                    paths.append(str(item["path"]))
        else:
            single = tool_input.get("path")
            if single:
                paths.append(str(single))
        out_of_scope = [path for path in paths if not _within_scope(path, scope)]
        if out_of_scope:
            return (
                f"OSA enforcement: GitHub {bare_name} targets file(s) outside the OSA-authorized "
                f"action scope ({scope}): {out_of_scope}."
            )
    return None


def evaluate_generic_mcp_tool(tool_name: str, state: dict) -> str | None:
    category = mcp_classify.classify_generic_mcp_tool(tool_name)
    if category == mcp_classify.ALLOW:
        return None
    if not gate_state.has_open_host_action(state):
        return (
            f"OSA enforcement: no active OSA host action for this session; {tool_name} looks like a "
            "mutating operation by name. Call osa_resolve_skill / osa_run_mission and wait for "
            "HOST_ACTION_REQUIRED first."
        )
    return None


def evaluate(tool_name: str, tool_input: dict, cwd: str | None, state: dict) -> str | None:
    if tool_name in MUTATING_FILE_TOOLS:
        return evaluate_file_mutation(tool_name, tool_input, cwd, state)
    if tool_name == "Bash":
        return evaluate_bash(tool_input, cwd, state)
    if not tool_name.startswith("mcp__"):
        return None
    if mcp_classify.is_osa_control_plane_tool(tool_name):
        # Never gate the sanctioned path; see OSA_CONTROL_PLANE_TOOLS.
        return None
    if mcp_classify.is_github_tool(tool_name):
        return evaluate_github_tool(tool_name, tool_input, state)
    return evaluate_generic_mcp_tool(tool_name, state)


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
