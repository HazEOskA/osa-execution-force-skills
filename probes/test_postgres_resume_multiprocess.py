from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path
from urllib.parse import urlparse

import pytest

ROOT = Path(__file__).resolve().parents[1]


def _postgres_test_url() -> str:
    value = os.environ.get("OSA_POSTGRES_TEST_URL", "")
    if not value:
        pytest.skip("OSA_POSTGRES_TEST_URL is unavailable; PostgreSQL multi-process remains UNKNOWN")
    parsed = urlparse(value.replace("postgresql+psycopg://", "postgresql://", 1))
    if parsed.scheme != "postgresql":
        pytest.fail("OSA_POSTGRES_TEST_URL must use PostgreSQL")
    database_name = parsed.path.rsplit("/", 1)[-1].casefold()
    if not any(marker in database_name for marker in ("test", "fixture", "disposable")):
        pytest.fail("PostgreSQL probe refuses a database not explicitly named as disposable test data")
    if os.environ.get("OSA_POSTGRES_TEST_ALLOW_DESTRUCTIVE") != "1":
        pytest.fail("OSA_POSTGRES_TEST_ALLOW_DESTRUCTIVE=1 is required for the disposable database")
    return value


def _run_child(source: str, environment: dict[str, str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-c", source],
        cwd=ROOT,
        env=environment,
        check=False,
        capture_output=True,
        text=True,
        timeout=60,
    )


def test_postgres_two_process_contention_crash_recovery_and_stale_worker(tmp_path: Path):
    database_url = _postgres_test_url()
    environment = os.environ.copy()
    environment["OSA_DATABASE_URL"] = database_url
    environment["OSA_RESUME_LEASE_SECONDS"] = "1"
    environment["PYTHONPATH"] = str(ROOT)

    from fastapi.testclient import TestClient
    from sqlalchemy import select

    from app.main import (
        Base,
        RuntimeEvidenceV2,
        RuntimeExecutionEventV2,
        RuntimeMissionV2,
        SessionLocal,
        _load_runtime_snapshot,
        app,
        engine,
    )
    from app.runtime_v2.engine import RuntimeV2

    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    headers = {"Authorization": "Bearer development-only-actions-key-change-me"}
    try:
        with TestClient(app) as client:
            waiting_response = client.post(
                "/api/v2/missions/run",
                headers=headers,
                json={
                    "task": "Create a test strategy for PostgreSQL resume contention",
                    "context": {"requirements": []},
                },
            )
            waiting_response.raise_for_status()
            waiting = waiting_response.json()
        base_payload = {
            "expected_mission_version": waiting["mission_version"],
            "expected_execution_id": waiting["context"]["execution_id"],
            "user_response": {
                "actor_id": "osa",
                "answers": {"testing-requirements": ["one accepted PostgreSQL transition"]},
            },
        }
        start_at = time.time() + 1.0
        processes: list[subprocess.Popen[str]] = []
        for suffix in ("a", "b"):
            child_environment = environment.copy()
            child_environment["OSA_CONTENTION_INPUT"] = json.dumps(
                {
                    "mission_id": waiting["context"]["mission_id"],
                    "payload": base_payload | {"idempotency_key": f"postgres-competing-resume-{suffix}"},
                    "worker": f"postgres-worker-{suffix}",
                    "start_at": start_at,
                },
                separators=(",", ":"),
            )
            source = r"""
import json
import os
import time
from fastapi.testclient import TestClient
from app.main import app

value = json.loads(os.environ["OSA_CONTENTION_INPUT"])
time.sleep(max(0.0, value["start_at"] - time.time()))
with TestClient(app) as client:
    response = client.post(
        f"/api/v2/missions/{value['mission_id']}/resume",
        headers={
            "Authorization": "Bearer development-only-actions-key-change-me",
            "X-OSA-Worker-ID": value["worker"],
        },
        json=value["payload"],
    )
print(json.dumps({"status": response.status_code, "body": response.json()}, separators=(",", ":")))
"""
            processes.append(
                subprocess.Popen(
                    [sys.executable, "-c", source],
                    cwd=ROOT,
                    env=child_environment,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                )
            )
        contention_results = []
        for process in processes:
            stdout, stderr = process.communicate(timeout=60)
            assert process.returncode == 0, stderr
            contention_results.append(json.loads(stdout.strip().splitlines()[-1]))
        statuses = sorted(item["status"] for item in contention_results)
        assert statuses == [200, 409]

        db = SessionLocal()
        try:
            contention_item = db.get(RuntimeMissionV2, waiting["context"]["mission_id"])
            contention_snapshot = _load_runtime_snapshot(db, contention_item)
            RuntimeV2.verify_snapshot_integrity(contention_snapshot)
            assert (
                sum(item.event_type == "MISSION_RESUME_CLAIMED" for item in contention_snapshot.events) == 1
            )
            assert len({item.evidence_id for item in contention_snapshot.evidence}) == len(
                contention_snapshot.evidence
            )
        finally:
            db.close()

        with TestClient(app) as client:
            crash_wait_response = client.post(
                "/api/v2/missions/run",
                headers=headers,
                json={
                    "task": "Create a test strategy for PostgreSQL lease crash recovery",
                    "context": {"requirements": []},
                },
            )
            crash_wait_response.raise_for_status()
            crash_wait = crash_wait_response.json()
        crash_payload = {
            "expected_mission_version": crash_wait["mission_version"],
            "expected_execution_id": crash_wait["context"]["execution_id"],
            "idempotency_key": "postgres-crash-recovery-resume",
            "user_response": {
                "actor_id": "osa",
                "answers": {"testing-requirements": ["recover a crashed PostgreSQL lease"]},
            },
        }
        lease_file = tmp_path / "postgres-worker-a-lease.json"
        crash_environment = environment.copy()
        crash_environment["OSA_CRASH_INPUT"] = json.dumps(
            {
                "mission_id": crash_wait["context"]["mission_id"],
                "payload": crash_payload,
                "lease_file": str(lease_file),
            },
            separators=(",", ":"),
        )
        acquire_source = r"""
import hashlib
import json
import os
from pathlib import Path
from app.main import (
    ResumeMissionV2In, RuntimeMissionV2, RuntimeResumeRequestV2, SessionLocal,
    _acquire_runtime_resume_lease, _load_runtime_snapshot, get_runtime_v2,
)
from app.runtime_v2.contracts import MissionResumeCommand, ResumeInputKind, UserResponseInput

value = json.loads(os.environ["OSA_CRASH_INPUT"])
payload = ResumeMissionV2In.model_validate(value["payload"])
canonical = payload.model_dump(mode="json")
request_hash = hashlib.sha256(
    json.dumps(canonical, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
).hexdigest()
db = SessionLocal()
item = db.get(RuntimeMissionV2, value["mission_id"])
snapshot = _load_runtime_snapshot(db, item)
command = MissionResumeCommand(
    kind=ResumeInputKind.USER_RESPONSE,
    expected_mission_version=payload.expected_mission_version,
    expected_execution_id=payload.expected_execution_id,
    idempotency_key=payload.idempotency_key,
    user_response=UserResponseInput.model_validate(payload.user_response.model_dump()),
)
prepared = get_runtime_v2().prepare_resume(snapshot, command)
record = RuntimeResumeRequestV2(
    mission_id=item.id,
    idempotency_key=payload.idempotency_key,
    request_hash=request_hash,
    expected_mission_version=payload.expected_mission_version,
    expected_execution_id=payload.expected_execution_id,
    kind="USER_RESPONSE",
    actor_id="osa",
    status="IN_PROGRESS",
)
db.add(record)
db.flush()
lease = _acquire_runtime_resume_lease(
    db, item, record, prepared, "osa:postgres-worker-a", lease_seconds=1
)
Path(value["lease_file"]).write_text(
    json.dumps(
        {
            "mission_id": item.id,
            "request_id": lease.request_id,
            "lease_id": lease.lease_id,
            "owner": lease.owner,
            "generation": lease.generation,
            "acquired_at": lease.acquired_at.isoformat(),
            "expires_at": lease.expires_at.isoformat(),
        },
        separators=(",", ":"),
    ),
    encoding="utf-8",
)
os._exit(23)
"""
        crashed = _run_child(acquire_source, crash_environment)
        assert crashed.returncode == 23
        stale_lease = json.loads(lease_file.read_text(encoding="utf-8"))
        time.sleep(1.2)
        recover_environment = environment.copy()
        recover_environment["OSA_RECOVERY_INPUT"] = json.dumps(
            {"mission_id": stale_lease["mission_id"], "payload": crash_payload},
            separators=(",", ":"),
        )
        recover_source = r"""
import json
import os
from fastapi.testclient import TestClient
from app.main import app

value = json.loads(os.environ["OSA_RECOVERY_INPUT"])
with TestClient(app) as client:
    response = client.post(
        f"/api/v2/missions/{value['mission_id']}/resume",
        headers={
            "Authorization": "Bearer development-only-actions-key-change-me",
            "X-OSA-Worker-ID": "postgres-worker-b",
        },
        json=value["payload"],
    )
response.raise_for_status()
print(json.dumps(response.json(), separators=(",", ":")))
"""
        recovered = _run_child(recover_source, recover_environment)
        assert recovered.returncode == 0, recovered.stderr
        recovered_result = json.loads(recovered.stdout.strip().splitlines()[-1])
        assert recovered_result["resume"]["recovered"] is True

        stale_environment = environment.copy()
        stale_environment["OSA_STALE_LEASE"] = json.dumps(stale_lease, separators=(",", ":"))
        stale_source = r"""
import json
import os
from datetime import datetime
from app.main import (
    RuntimeMissionV2, RuntimeResumeLease, RuntimeResumeRequestV2, SessionLocal,
    _load_runtime_snapshot, _persist_runtime_resume_result, _record_stale_resume_worker,
)
from app.runtime_v2.engine import StateTransitionError

value = json.loads(os.environ["OSA_STALE_LEASE"])
db = SessionLocal()
item = db.get(RuntimeMissionV2, value["mission_id"])
snapshot = _load_runtime_snapshot(db, item)
record = db.get(RuntimeResumeRequestV2, value["request_id"])
lease = RuntimeResumeLease(
    request_id=value["request_id"], lease_id=value["lease_id"], owner=value["owner"],
    generation=value["generation"], acquired_at=datetime.fromisoformat(value["acquired_at"]),
    expires_at=datetime.fromisoformat(value["expires_at"]),
)
try:
    _persist_runtime_resume_result(
        db, item, snapshot, record, {"state": "COMPLETED"}, lease,
        prior_event_ids={event.event_id for event in snapshot.events},
        prior_evidence_ids={evidence.evidence_id for evidence in snapshot.evidence},
    )
except StateTransitionError as exc:
    _record_stale_resume_worker(db, item.id, lease, str(exc))
else:
    raise SystemExit("stale PostgreSQL worker unexpectedly committed")
"""
        stale = _run_child(stale_source, stale_environment)
        assert stale.returncode == 0, stale.stderr

        db = SessionLocal()
        try:
            final_item = db.get(RuntimeMissionV2, stale_lease["mission_id"])
            final = _load_runtime_snapshot(db, final_item)
            RuntimeV2.verify_snapshot_integrity(final)
            event_types = [item.event_type for item in final.events]
            assert event_types.count("RESUME_LEASE_ACQUIRED") == 1
            assert event_types.count("RESUME_LEASE_EXPIRED") == 1
            assert event_types.count("RESUME_RECOVERY_CLAIMED") == 1
            assert event_types.count("MISSION_RESUME_CLAIMED") == 1
            assert event_types.count("RESUME_STALE_WORKER_REJECTED") == 1
            assert len(
                db.scalars(
                    select(RuntimeEvidenceV2).where(RuntimeEvidenceV2.mission_id == stale_lease["mission_id"])
                ).all()
            ) == len({item.evidence_id for item in final.evidence})
            assert len(
                db.scalars(
                    select(RuntimeExecutionEventV2).where(
                        RuntimeExecutionEventV2.mission_id == stale_lease["mission_id"]
                    )
                ).all()
            ) == len(final.events)
            report_path = Path(os.environ["OSA_POSTGRES_PROBE_REPORT"])
            report_path.write_text(
                json.dumps(
                    {
                        "status": "VERIFIED",
                        "database_dialect": "postgresql",
                        "separate_processes": True,
                        "simultaneous_statuses": statuses,
                        "crashed_worker_exit": crashed.returncode,
                        "recovery_generation": recovered_result["resume"]["lease_generation"],
                        "event_types": event_types,
                        "event_chain_valid": True,
                        "duplicate_transition_count": event_types.count("MISSION_RESUME_CLAIMED"),
                        "evidence_ids_unique": True,
                    },
                    indent=2,
                    sort_keys=True,
                )
                + "\n",
                encoding="utf-8",
            )
        finally:
            db.close()
    finally:
        Base.metadata.drop_all(engine)
