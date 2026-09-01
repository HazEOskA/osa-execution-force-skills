"""One-shot resume worker for local orchestration.

Feeds a HostActionResult back into an existing mission through the SAME
``app.main.resume_mission_v2`` the REST API uses -- including its resume lease,
optimistic concurrency and idempotency replay -- then returns the persisted
snapshot from ``app.main.get_mission_v2``.

It verifies nothing itself. Whether the host's claim is true is decided by the
skill's own Phase E mechanical re-verification inside RuntimeV2: a real Git diff
and a real tests.run, never the host's word.
"""

from __future__ import annotations

import json
import sys
from typing import Any

from app.main import (
    Base,
    ResumeMissionV2In,
    SessionLocal,
    engine,
    get_mission_v2,
    resume_mission_v2,
)


def resume(payload: dict[str, Any]) -> dict[str, Any]:
    Base.metadata.create_all(bind=engine)
    mission_id = str(payload["mission_id"])
    value = ResumeMissionV2In(
        expected_mission_version=int(payload["expected_mission_version"]),
        expected_execution_id=str(payload["expected_execution_id"]),
        idempotency_key=str(payload["idempotency_key"]),
        host_action_result=payload["host_action_result"],
    )

    db = SessionLocal()
    try:
        resume_mission_v2(
            mission_id,
            value,
            principal="osa",
            worker_id=str(payload.get("worker_id") or "osa-revenue-loop"),
            db=db,
        )
        db.commit()
    finally:
        db.close()

    db = SessionLocal()
    try:
        return get_mission_v2(mission_id, db=db)
    finally:
        db.close()


def main() -> int:
    snapshot = resume(json.loads(sys.stdin.read()))
    sys.stdout.write(json.dumps(snapshot, indent=2, ensure_ascii=False, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
