"""One-shot mission worker for local orchestration.

Reads a RunMissionV2In payload on stdin, runs it through the SAME
``app.main.run_mission_v2`` the REST API and the MCP layer use, then reads the
mission back with ``app.main.get_mission_v2`` and writes that persisted snapshot
to stdout.

It owns no routing, no executors and no mission-state semantics of its own -- it
is a process boundary, not a second runtime. The snapshot it emits is exactly
the canonical contract an orchestrator is expected to ingest.
"""

from __future__ import annotations

import json
import sys
from typing import Any

from app.main import (
    Base,
    RunMissionV2In,
    SessionLocal,
    engine,
    get_mission_v2,
    run_mission_v2,
)


def execute(payload: dict[str, Any]) -> dict[str, Any]:
    Base.metadata.create_all(bind=engine)
    value = RunMissionV2In(**payload)

    db = SessionLocal()
    try:
        result = run_mission_v2(value, db=db)
        mission_id = result["context"]["mission_id"]
        db.commit()
    finally:
        db.close()

    db = SessionLocal()
    try:
        return get_mission_v2(mission_id, db=db)
    finally:
        db.close()


def main() -> int:
    payload = json.loads(sys.stdin.read())
    # `requested_operation: null` is a legal absence, not a value to validate.
    payload = {
        key: value for key, value in payload.items() if not (key == "requested_operation" and value is None)
    }
    snapshot = execute(payload)
    sys.stdout.write(json.dumps(snapshot, indent=2, ensure_ascii=False, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
