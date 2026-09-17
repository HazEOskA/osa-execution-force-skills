#!/usr/bin/env python3
"""Canonical PreToolUse gate: GODMODE V3 authority -> RuntimeV2 gate."""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import osa_bash_classify as bash_classify  # noqa: E402
import osa_gate_state as gate_state  # noqa: E402
import osa_mcp_tool_classify as mcp_classify  # noqa: E402
import osa_pretooluse as legacy  # noqa: E402
import osa_v3_state as v3_state  # noqa: E402

V3_CONTROL_PLANE = {
    "osagm_authorize",
    "osagm_runtime",
    "osagm_cards",
    "osagm_card",
    "osagm/authorize",
    "osagm/runtime",
    "osagm/cards",
    "osagm/card",
}
RUNTIME_V2_READ_ONLY = {"osa_get_mission", "osa_runtime_info"}
RUNTIME_V2_REQUIRES_V3 = {"osa_resolve_skill"}
RUNTIME_V2_REQUIRES_BOUND_PAYLOAD = {"osa_run_mission"}
RUNTIME_V2_REQUIRES_BOUND_ACTION = {"osa_resume_mission"}


def _bare_tool_name(tool_name: str) -> str:
    return tool_name.rsplit("__", 1)[-1]


def _is_v3_control_plane(tool_name: str) -> bool:
    return _bare_tool_name(tool_name) in V3_CONTROL_PLANE


def _runtime_v2_reason(
    tool_name: str,
    tool_input: dict,
    runtime_state: dict,
    authority_state: dict,
) -> str | None:
    bare = _bare_tool_name(tool_name)
    if bare in RUNTIME_V2_READ_ONLY:
        return None
    if bare in RUNTIME_V2_REQUIRES_V3:
        if v3_state.live_authorization(authority_state) is None:
            return (
                "OSA GODMODE V3 authority: RuntimeV2 execution is downstream-only. "
                "Call mcp__osa__osagm_authorize and obtain a live V3 authorization first."
            )
        return None
    if bare in RUNTIME_V2_REQUIRES_BOUND_PAYLOAD:
        if v3_state.live_authorization(authority_state) is None:
            return (
                "OSA GODMODE V3 authority: RuntimeV2 execution is downstream-only. "
                "Call mcp__osa__osagm_authorize and obtain a live V3 authorization first."
            )
        if not v3_state.runtime_payload_matches(authority_state, tool_input):
            return (
                "OSA GODMODE V3 authority: osa_run_mission payload does not match the exact "
                "GODMODE policy payload authorized for this session. Pass the runtime_payload "
                "returned by mcp__osa__osagm_authorize unchanged."
            )
        return None
    if bare in RUNTIME_V2_REQUIRES_BOUND_ACTION:
        ok, reason = v3_state.authorize_open_runtime_action(authority_state, runtime_state)
        return None if ok else reason
    return None


def _mutation_kind(tool_name: str, tool_input: dict) -> str | None:
    if tool_name in legacy.MUTATING_FILE_TOOLS:
        return "scoped"
    if tool_name == "Bash":
        category = bash_classify.classify_command(tool_input.get("command") or "")
        if category == bash_classify.SAFE_READONLY:
            return None
        if category in (bash_classify.COMMIT, bash_classify.PUSH):
            return "finalize"
        return "scoped"
    if not tool_name.startswith("mcp__"):
        return None
    if _is_v3_control_plane(tool_name) or mcp_classify.is_osa_control_plane_tool(tool_name):
        return None
    if mcp_classify.is_github_tool(tool_name):
        category, _ = mcp_classify.classify_github_tool(tool_name)
        if category == mcp_classify.ALLOW:
            return None
        if category == mcp_classify.FINALIZE_MUTATING:
            return "finalize"
        return "scoped"
    category = mcp_classify.classify_generic_mcp_tool(tool_name)
    return None if category == mcp_classify.ALLOW else "scoped"


def _v3_reason(kind: str, runtime_state: dict, authority_state: dict) -> str | None:
    if kind == "finalize":
        authorization = gate_state.finalization_authorization(runtime_state)
        repository = authorization.get("repository") if authorization else None
        source_before = authorization.get("source_commit_before") if authorization else None
        ok, reason = v3_state.authorize_finalization(authority_state, repository, source_before)
        return None if ok else reason

    ok, reason = v3_state.authorize_open_runtime_action(authority_state, runtime_state)
    return None if ok else reason


def _emit_deny(reason: str) -> None:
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


def main() -> int:
    try:
        payload = json.load(sys.stdin)
    except (json.JSONDecodeError, OSError):
        return 0

    session_id = payload.get("session_id") or "unknown-session"
    tool_name = payload.get("tool_name") or ""
    tool_input = payload.get("tool_input") or {}
    cwd = payload.get("cwd")

    runtime_state = gate_state.load_state(session_id)
    authority_state = v3_state.load_state(session_id)

    if mcp_classify.is_osa_control_plane_tool(tool_name):
        reason = _runtime_v2_reason(tool_name, tool_input, runtime_state, authority_state)
        if reason is not None:
            _emit_deny(reason)
            return 0

    kind = _mutation_kind(tool_name, tool_input)
    if kind is not None:
        reason = _v3_reason(kind, runtime_state, authority_state)
        if reason is not None:
            _emit_deny(reason)
            return 0

    legacy_reason = legacy.evaluate(tool_name, tool_input, cwd, runtime_state)
    if legacy_reason is not None:
        _emit_deny(legacy_reason)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
