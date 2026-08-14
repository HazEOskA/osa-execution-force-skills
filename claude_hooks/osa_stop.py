#!/usr/bin/env python3
"""OSA Stop enforcement hook.

Prevents Claude Code from claiming a task is finished while this session has
unfinished OSA business: an open, unsubmitted host action, or a submitted
one OSA has not accepted (REJECTED/PENDING). A session that never engaged
OSA at all (no tracked mission) has nothing to enforce and may stop freely --
this hook only fires once a host action has actually been opened.

stdlib only. Always exits 0; the block/allow decision is expressed in the
JSON payload.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import osa_gate_state as gate_state  # noqa: E402


def build_block_reason(state: dict) -> str:
    if gate_state.has_open_host_action(state):
        return (
            "OSA enforcement: a HOST_ACTION_REQUIRED action "
            f"({state.get('action_id')}) is still open for mission {state.get('mission_id')}. "
            "Finish the requested change and submit it via osa_resume_mission before finishing."
        )
    if state.get("verification_state") == "REJECTED":
        return (
            f"OSA enforcement: OSA rejected the submitted host action "
            f"(mission_state={state.get('mission_state')}) for mission {state.get('mission_id')}. "
            "Resolve the reported issue and resume the mission again before finishing."
        )
    if state.get("verification_state") == "PENDING":
        return (
            f"OSA enforcement: mission {state.get('mission_id')} has not been resumed with a "
            "host action result yet. Call osa_resume_mission before finishing."
        )
    return (
        f"OSA enforcement: mission {state.get('mission_id')} is not in a state that permits "
        f"finishing (mission_state={state.get('mission_state')}). Continue through OSA."
    )


def main() -> int:
    try:
        payload = json.load(sys.stdin)
    except (json.JSONDecodeError, OSError):
        return 0
    session_id = payload.get("session_id") or "unknown-session"
    state = gate_state.load_state(session_id)
    if gate_state.resume_still_required(state):
        print(json.dumps({"decision": "block", "reason": build_block_reason(state)}))
        return 0
    # The session is finishing with no outstanding OSA business, so any
    # unspent finalization authorization has outlived its purpose. Closing
    # it here keeps the window tied to the work that earned it instead of
    # lingering for whatever the session does next.
    if gate_state.finalization_authorization(state) is not None:
        spent = gate_state.consume_finalization(state)
        spent["session_id"] = session_id
        gate_state.save_state(spent)
    return 0


if __name__ == "__main__":
    sys.exit(main())
