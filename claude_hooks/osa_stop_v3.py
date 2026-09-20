#!/usr/bin/env python3
"""Canonical Stop hook for a V3-authorized RuntimeV2 execution chain."""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import osa_gate_state as gate_state  # noqa: E402
import osa_stop as legacy  # noqa: E402
import osa_v3_state as v3_state  # noqa: E402


def main() -> int:
    try:
        payload = json.load(sys.stdin)
    except (json.JSONDecodeError, OSError):
        return 0

    session_id = payload.get("session_id") or "unknown-session"
    runtime_state = gate_state.load_state(session_id)
    authority_state = v3_state.load_state(session_id)
    authority = v3_state.live_authorization(authority_state)

    if authority is not None and runtime_state.get("mission_id") is None:
        print(
            json.dumps(
                {
                    "decision": "block",
                    "reason": (
                        "OSA GODMODE V3 authority: authorization "
                        f"{authority.get('authorization_id')} exists but no RuntimeV2 mission "
                        "was opened after it. Continue through RuntimeV2 before finishing."
                    ),
                }
            )
        )
        return 0

    if gate_state.resume_still_required(runtime_state):
        print(json.dumps({"decision": "block", "reason": legacy.build_block_reason(runtime_state)}))
        return 0

    if gate_state.finalization_authorization(runtime_state) is not None:
        spent = gate_state.consume_finalization(runtime_state)
        spent["session_id"] = session_id
        gate_state.save_state(spent)

    if authority is not None:
        v3_state.save_state(v3_state.consume(authority_state))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
