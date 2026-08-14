"""Session-local OSA host-action enforcement gate state.

This module is intentionally dependency-free (stdlib only): it is installed
at user scope (~/.claude/osa-enforcement/) and must run under whatever bare
`python3` Claude Code's hook runner invokes, independent of any project
virtualenv.

This is a local ENFORCEMENT CACHE, not evidence authority. OSA Runtime v2
remains the sole source of truth for mission/host-action state. Every field
here is populated verbatim from a real MCP tool response (see
osa_posttooluse.py) -- this module never invents or infers mission state.
On any doubt (missing file, malformed JSON, wrong schema version) callers
must fail closed: treat the session as having no active host action.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
import time
from pathlib import Path
from typing import Any

SCHEMA_VERSION = 1

# Mission states in which a host action's mutation window is genuinely open.
OPEN_HOST_ACTION_STATE = "HOST_ACTION_REQUIRED"

# Mission states that permit finalization (commit/push, Stop) after a
# resume was submitted for the tracked action.
VERIFIED_TERMINAL_STATES = {"COMPLETED"}

# Mission states that mean OSA rejected or is still waiting on something --
# commit/push and Stop must stay denied in every one of these.
BLOCKING_TERMINAL_STATES = {
    "BLOCKED",
    "FAILED",
    "WAITING_FOR_USER",
    "WAITING_FOR_APPROVAL",
}


def _state_root() -> Path:
    override = os.environ.get("OSA_ENFORCEMENT_STATE_DIR")
    if override:
        return Path(override)
    return Path.home() / ".claude" / "osa-enforcement" / "state"


def _session_state_path(session_id: str) -> Path:
    safe = re.sub(r"[^A-Za-z0-9_.-]", "_", session_id) or "unknown-session"
    return _state_root() / f"{safe}.json"


def default_state(session_id: str) -> dict[str, Any]:
    return {
        "schema_version": SCHEMA_VERSION,
        "session_id": session_id,
        "mission_id": None,
        "action_id": None,
        "mission_state": None,
        "allowed_repository": None,
        "allowed_scope": [],
        "source_commit_before": None,
        "host_action_status": None,  # "OPEN" | "SUBMITTED" | None
        "resume_required": False,
        "verification_state": "NONE",  # NONE | PENDING | VERIFIED | REJECTED
        "updated_at": None,
    }


def load_state(session_id: str) -> dict[str, Any]:
    """Fail closed: any read/parse/schema problem returns default_state()
    (== "no active host action"), never raises, never fabricates fields."""
    path = _session_state_path(session_id)
    try:
        raw = path.read_text(encoding="utf-8")
    except OSError:
        return default_state(session_id)
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        return default_state(session_id)
    if not isinstance(data, dict):
        return default_state(session_id)
    if data.get("schema_version") != SCHEMA_VERSION:
        return default_state(session_id)
    if data.get("session_id") != session_id:
        return default_state(session_id)
    merged = default_state(session_id)
    for key in merged:
        if key in data:
            merged[key] = data[key]
    if not isinstance(merged.get("allowed_scope"), list):
        return default_state(session_id)
    return merged


def save_state(state: dict[str, Any]) -> None:
    session_id = state["session_id"]
    path = _session_state_path(session_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    state = dict(state)
    state["schema_version"] = SCHEMA_VERSION
    state["updated_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    fd, tmp_name = tempfile.mkstemp(dir=str(path.parent), prefix=".osa-gate-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(state, handle, sort_keys=True)
        os.replace(tmp_name, path)
    finally:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)


def clear_state(session_id: str) -> None:
    path = _session_state_path(session_id)
    try:
        path.unlink()
    except OSError:
        pass


def has_open_host_action(state: dict[str, Any]) -> bool:
    return state.get("mission_state") == OPEN_HOST_ACTION_STATE and bool(state.get("action_id"))


def is_verified(state: dict[str, Any]) -> bool:
    return (
        state.get("verification_state") == "VERIFIED"
        and state.get("mission_state") in VERIFIED_TERMINAL_STATES
    )


def resume_still_required(state: dict[str, Any]) -> bool:
    """True whenever the session has unfinished OSA business: an open,
    unsubmitted host action, or a submitted one that OSA has not (yet)
    accepted."""
    if has_open_host_action(state):
        return True
    if state.get("verification_state") in {"PENDING", "REJECTED"}:
        return True
    return bool(state.get("resume_required"))
