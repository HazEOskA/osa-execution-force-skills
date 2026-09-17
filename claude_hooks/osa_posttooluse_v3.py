#!/usr/bin/env python3
"""Canonical PostToolUse observer for V3 authority plus RuntimeV2 evidence."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))

import osa_gate_state as gate_state  # noqa: E402
import osa_posttooluse as legacy  # noqa: E402
import osa_v3_state as v3_state  # noqa: E402

V3_AUTHORIZE_SUFFIXES = ("osagm_authorize", "osagm/authorize")


def _is_v3_authorize_tool(tool_name: str) -> bool:
    return any(tool_name == suffix or tool_name.endswith(f"__{suffix}") for suffix in V3_AUTHORIZE_SUFFIXES)


def _find_authorization_payload(node: Any, depth: int = 0) -> dict | None:
    if depth > 8 or node is None:
        return None
    if isinstance(node, str):
        try:
            parsed = json.loads(node)
        except json.JSONDecodeError:
            return None
        return _find_authorization_payload(parsed, depth + 1)
    if isinstance(node, list):
        for item in node:
            found = _find_authorization_payload(item, depth + 1)
            if found:
                return found
        return None
    if isinstance(node, dict):
        if node.get("authority") == "OSA-EXECUTE-V3" and node.get("status") == "AUTHORIZED":
            return node
        for key in ("structuredContent", "result", "output", "response", "content", "text"):
            if key in node:
                found = _find_authorization_payload(node[key], depth + 1)
                if found:
                    return found
    return None


def main() -> int:
    try:
        payload = json.load(sys.stdin)
    except (json.JSONDecodeError, OSError):
        return 0

    session_id = payload.get("session_id") or "unknown-session"
    tool_name = payload.get("tool_name") or ""
    tool_input = payload.get("tool_input") or {}
    tool_response = payload.get("tool_response")

    if _is_v3_authorize_tool(tool_name):
        if legacy._looks_like_error(tool_response):
            return 0
        authorization_payload = _find_authorization_payload(tool_response)
        if authorization_payload is None:
            return 0
        authority_state = v3_state.apply_authorization(authorization_payload, session_id)
        if authority_state is None:
            return 0

        # Ordering lock: a new V3 decision invalidates any RuntimeV2 action
        # observed earlier in the session. RuntimeV2 must be opened *after*
        # GODMODE authorization, making the authority direction mechanical.
        gate_state.clear_state(session_id)
        v3_state.save_state(authority_state)
        return 0

    if legacy._is_publishing_finalize(tool_name, tool_input):
        if legacy._looks_like_error(tool_response):
            return 0
        runtime_state = gate_state.load_state(session_id)
        if gate_state.finalization_authorization(runtime_state) is not None:
            spent = gate_state.consume_finalization(runtime_state)
            spent["session_id"] = session_id
            gate_state.save_state(spent)
        authority_state = v3_state.load_state(session_id)
        if v3_state.live_authorization(authority_state) is not None:
            v3_state.save_state(v3_state.consume(authority_state))
        return 0

    if not legacy._is_observed_tool(tool_name):
        return 0
    if legacy._looks_like_error(tool_response):
        return 0

    mission_payload = legacy._find_mission_payload(tool_response)
    if mission_payload is None:
        return 0

    runtime_state = gate_state.load_state(session_id)
    updated = legacy.apply_mission_payload(mission_payload, runtime_state)
    updated["session_id"] = session_id
    gate_state.save_state(updated)

    if mission_payload.get("state") in gate_state.BLOCKING_TERMINAL_STATES:
        v3_state.clear_state(session_id)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
