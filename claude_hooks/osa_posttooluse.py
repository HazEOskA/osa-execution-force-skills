#!/usr/bin/env python3
"""OSA PostToolUse observer hook.

Watches for successful calls to the three OSA MCP tools that carry mission
state (osa_run_mission, osa_get_mission, osa_resume_mission) and copies the
*real* response fields (state, context.mission_id, context.pending_host_action)
into the session-local enforcement cache. It never infers or guesses mission
state -- if the response doesn't parse into a recognisable mission payload,
the local cache is left untouched.

stdlib only. Always exits 0: this hook only observes, it never blocks.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))

import osa_gate_state as gate_state  # noqa: E402

# Matches both a raw name ("osa_run_mission") and an MCP-prefixed name
# ("mcp__osa__osa_run_mission", or any other server-name prefix a user
# configured their .mcp.json with).
OBSERVED_SUFFIXES = ("osa_run_mission", "osa_get_mission", "osa_resume_mission")


def _is_observed_tool(tool_name: str) -> bool:
    return any(tool_name == suffix or tool_name.endswith(f"__{suffix}") for suffix in OBSERVED_SUFFIXES)


def _looks_like_error(node: Any) -> bool:
    if isinstance(node, dict):
        return bool(node.get("isError") or node.get("is_error"))
    return False


def _find_mission_payload(node: Any, depth: int = 0) -> dict | None:
    if depth > 4 or node is None:
        return None
    if isinstance(node, dict):
        if "state" in node and "context" in node and isinstance(node.get("context"), dict):
            return node
        for key in ("structuredContent", "result", "output", "response"):
            if key in node:
                found = _find_mission_payload(node[key], depth + 1)
                if found:
                    return found
        content = node.get("content")
        if isinstance(content, list):
            for item in content:
                found = _find_mission_payload(item, depth + 1)
                if found:
                    return found
        text = node.get("text")
        if isinstance(text, str):
            try:
                parsed = json.loads(text)
            except json.JSONDecodeError:
                parsed = None
            if parsed is not None:
                found = _find_mission_payload(parsed, depth + 1)
                if found:
                    return found
    return None


def apply_mission_payload(payload: dict, state: dict) -> dict:
    """Copy real response fields verbatim into a new gate-state dict. Never
    invents a field that isn't literally present in `payload`."""
    updated = dict(state)
    context = payload.get("context") or {}
    mission_state = payload.get("state")
    updated["mission_id"] = context.get("mission_id")
    updated["mission_state"] = mission_state
    pending = context.get("pending_host_action")
    if mission_state == gate_state.OPEN_HOST_ACTION_STATE and isinstance(pending, dict):
        updated["action_id"] = pending.get("action_id")
        updated["allowed_repository"] = pending.get("repository")
        updated["allowed_scope"] = list(pending.get("allowed_scope") or [])
        updated["source_commit_before"] = pending.get("expected_source_commit")
        updated["host_action_status"] = "OPEN"
        updated["resume_required"] = True
        updated["verification_state"] = "PENDING"
        return updated

    updated["action_id"] = None
    updated["allowed_repository"] = None
    updated["allowed_scope"] = []
    updated["host_action_status"] = "SUBMITTED" if state.get("action_id") else None
    if mission_state in gate_state.VERIFIED_TERMINAL_STATES:
        updated["verification_state"] = "VERIFIED"
        updated["resume_required"] = False
    elif mission_state in gate_state.BLOCKING_TERMINAL_STATES:
        updated["verification_state"] = "REJECTED"
        updated["resume_required"] = True
    else:
        updated["verification_state"] = "NONE"
        updated["resume_required"] = False
    return updated


def main() -> int:
    try:
        payload = json.load(sys.stdin)
    except (json.JSONDecodeError, OSError):
        return 0
    tool_name = payload.get("tool_name") or ""
    if not _is_observed_tool(tool_name):
        return 0
    tool_response = payload.get("tool_response")
    if _looks_like_error(tool_response):
        return 0
    mission_payload = _find_mission_payload(tool_response)
    if mission_payload is None:
        return 0
    session_id = payload.get("session_id") or "unknown-session"
    state = gate_state.load_state(session_id)
    updated = apply_mission_payload(mission_payload, state)
    updated["session_id"] = session_id
    gate_state.save_state(updated)
    return 0


if __name__ == "__main__":
    sys.exit(main())
