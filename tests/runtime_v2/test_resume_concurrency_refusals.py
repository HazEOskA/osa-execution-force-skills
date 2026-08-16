"""Every way a resume can lose a race, and what the API answers when it does.

Resume is the one operation two workers can genuinely attempt at the same
moment: a lease expires, a retry arrives, a crashed worker comes back. The
guards under test all have the same shape -- a conditional UPDATE that matches
zero rows because someone else moved the mission first -- and the required
outcome is always the same: a 409 and a mission left exactly as the winner
left it, never a second execution on stale state.

The races are provoked by mutating the persisted rows between calls, which is
what a competing worker actually does to them.
"""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, delete, select, update
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.main import (
    Base,
    ResumeMissionV2In,
    RuntimeEvidenceV2,
    RuntimeMissionV2,
    RuntimeResumeLease,
    RuntimeResumeRequestV2,
    _renew_runtime_resume_lease,
    _resume_snapshot_and_claim_events,
    app,
    get_db,
    get_runtime_v2,
)
from app.runtime_v2.engine import StateTransitionError

HEADERS = {"Authorization": "Bearer development-only-actions-key-change-me"}


@pytest.fixture
def resume_db() -> Session:
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine, expire_on_commit=False)()
    yield session
    session.close()
    Base.metadata.drop_all(engine)


@pytest.fixture
def resume_client(resume_db: Session):
    def override_db():
        yield resume_db

    get_runtime_v2.cache_clear()
    app.dependency_overrides[get_db] = override_db
    with TestClient(app) as client:
        yield client
    app.dependency_overrides.clear()
    get_runtime_v2.cache_clear()


def _waiting(client: TestClient) -> dict:
    response = client.post(
        "/api/v2/missions/run",
        headers=HEADERS,
        json={
            "task": "Create a test strategy for durable mission resume",
            "goal": "Resume after an explicit user answer",
            "context": {"requirements": []},
        },
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["state"] == "WAITING_FOR_USER"
    return body


def _payload(waiting: dict, *, key: str = "resume-race-000001") -> dict:
    return {
        "expected_mission_version": waiting["mission_version"],
        "expected_execution_id": waiting["context"]["execution_id"],
        "idempotency_key": key,
        "user_response": {
            "actor_id": "osa",
            "answers": {
                "testing-requirements": [
                    "resume must preserve the event chain",
                    "completion requires mechanical evidence",
                ]
            },
        },
    }


def _resume(client: TestClient, mission_id: str, payload: dict, *, worker: str = "worker-a"):
    return client.post(
        f"/api/v2/missions/{mission_id}/resume",
        headers={**HEADERS, "X-OSA-Worker-ID": worker},
        json=payload,
    )


def _mission(db: Session, mission_id: str) -> RuntimeMissionV2:
    db.expire_all()
    item = db.get(RuntimeMissionV2, mission_id)
    assert item is not None
    return item


def _record(db: Session, mission_id: str) -> RuntimeResumeRequestV2:
    db.expire_all()
    record = db.scalars(
        select(RuntimeResumeRequestV2).where(RuntimeResumeRequestV2.mission_id == mission_id)
    ).first()
    assert record is not None
    return record


def _crashed_worker(db: Session, waiting: dict, payload: dict) -> None:
    """Reproduce a worker that acquired a resume lease and then died: the
    mission is RESUMING with an IN_PROGRESS request and an expired lease, and
    the event chain genuinely records the claim."""
    from app.main import _acquire_runtime_resume_lease, _load_runtime_snapshot
    from app.runtime_v2.contracts import MissionResumeCommand, ResumeInputKind, UserResponseInput

    mission_id = waiting["context"]["mission_id"]
    item = db.get(RuntimeMissionV2, mission_id)
    snapshot = _load_runtime_snapshot(db, item)
    command = MissionResumeCommand(
        kind=ResumeInputKind.USER_RESPONSE,
        expected_mission_version=payload["expected_mission_version"],
        expected_execution_id=payload["expected_execution_id"],
        idempotency_key=payload["idempotency_key"],
        user_response=UserResponseInput.model_validate(payload["user_response"]),
    )
    runtime = get_runtime_v2()
    prepared = runtime.prepare_resume(snapshot, command)
    canonical = ResumeMissionV2In.model_validate(payload).model_dump(mode="json")
    request_hash = hashlib.sha256(
        json.dumps(canonical, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    record = RuntimeResumeRequestV2(
        mission_id=mission_id,
        idempotency_key=payload["idempotency_key"],
        request_hash=request_hash,
        expected_mission_version=payload["expected_mission_version"],
        expected_execution_id=payload["expected_execution_id"],
        kind="USER_RESPONSE",
        actor_id="osa",
        status="IN_PROGRESS",
    )
    db.add(record)
    db.flush()
    _acquire_runtime_resume_lease(db, item, record, prepared, "osa:worker-a", lease_seconds=30)
    item.resume_lease_expires_at = datetime.now(UTC) - timedelta(seconds=120)
    db.commit()


# --- guards before any lease is taken ---------------------------------------


def test_a_persisted_resume_belonging_to_another_actor_is_refused(
    resume_client: TestClient, resume_db: Session
):
    waiting = _waiting(resume_client)
    mission_id = waiting["context"]["mission_id"]
    payload = _payload(waiting)
    assert _resume(resume_client, mission_id, payload).status_code == 200

    record = _record(resume_db, mission_id)
    record.actor_id = "someone-else"
    record.status = "IN_PROGRESS"
    resume_db.commit()

    response = _resume(resume_client, mission_id, payload)
    assert response.status_code == 403
    assert response.json()["detail"] == "Persisted resume actor is not authorized"


def test_a_persisted_resume_in_a_terminal_status_cannot_be_reopened(
    resume_client: TestClient, resume_db: Session
):
    waiting = _waiting(resume_client)
    mission_id = waiting["context"]["mission_id"]
    payload = _payload(waiting)
    assert _resume(resume_client, mission_id, payload).status_code == 200

    stored = _record(resume_db, mission_id)
    stored.status = "ABANDONED"
    stored.response = None
    resume_db.commit()

    response = _resume(resume_client, mission_id, payload)
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "RESUME_NOT_RECOVERABLE"


def _make_recoverable(db: Session, mission_id: str, *, state: str = "RESUMING") -> None:
    """Put the mission back into the shape a crashed worker leaves behind."""
    stored = _record(db, mission_id)
    stored.status = "IN_PROGRESS"
    stored.response = None
    item = db.get(RuntimeMissionV2, mission_id)
    item.state = state
    item.active_resume_request_id = stored.id
    item.resume_lease_expires_at = datetime.now(UTC) - timedelta(seconds=120)
    db.commit()


@pytest.mark.parametrize(
    ("mutation", "expected"),
    [
        ({"execution_id": "another-execution-id"}, "Stale execution ID"),
        ({"version": 99}, "Stale mission version"),
        ({"state": "WAITING_FOR_USER"}, "Mission state is not recoverable: WAITING_FOR_USER"),
        ({"active_resume_request_id": "some-other-request"}, "RESUMING mission belongs to another request"),
    ],
)
def test_a_recovery_against_a_mission_that_moved_on_is_refused(
    resume_client: TestClient, resume_db: Session, mutation, expected
):
    waiting = _waiting(resume_client)
    mission_id = waiting["context"]["mission_id"]
    payload = _payload(waiting)
    assert _resume(resume_client, mission_id, payload).status_code == 200
    _make_recoverable(resume_db, mission_id)

    item = _mission(resume_db, mission_id)
    for field, value in mutation.items():
        setattr(item, field, value)
    resume_db.commit()

    response = _resume(resume_client, mission_id, payload)
    assert response.status_code == 409
    assert response.json()["detail"] == expected


def test_a_recovery_whose_lease_was_reclaimed_loses_the_race(
    resume_client: TestClient, resume_db: Session, monkeypatch
):
    """The recovery UPDATE matches zero rows because another worker bumped the
    lease generation between the read and the write."""
    waiting = _waiting(resume_client)
    mission_id = waiting["context"]["mission_id"]
    payload = _payload(waiting)
    _crashed_worker(resume_db, waiting, payload)

    import app.main as main_module

    original = main_module._recover_runtime_resume_lease

    def _lose(db, item, resume_record, prepared, owner, *, lease_seconds):
        # A competing worker bumps the lease generation in the row itself.
        # synchronize_session=False leaves the in-memory item stale, which is
        # exactly what a second process would be holding.
        db.execute(
            update(RuntimeMissionV2)
            .where(RuntimeMissionV2.id == item.id)
            .values(resume_lease_generation=RuntimeMissionV2.resume_lease_generation + 5)
            .execution_options(synchronize_session=False)
        )
        return original(db, item, resume_record, prepared, owner, lease_seconds=lease_seconds)

    monkeypatch.setattr(main_module, "_recover_runtime_resume_lease", _lose)
    response = _resume(resume_client, mission_id, payload, worker="worker-b")
    assert response.status_code == 409
    assert response.json()["detail"] == "Concurrent recovery claim lost"


def test_a_first_claim_that_loses_the_optimistic_update_is_refused(
    resume_client: TestClient, resume_db: Session, monkeypatch
):
    waiting = _waiting(resume_client)
    mission_id = waiting["context"]["mission_id"]
    payload = _payload(waiting)

    import app.main as main_module

    original = main_module._acquire_runtime_resume_lease

    def _lose(db, item, resume_record, prepared, owner, *, lease_seconds):
        competitor = db.get(RuntimeMissionV2, item.id)
        competitor.version = competitor.version + 7
        db.flush()
        return original(db, item, resume_record, prepared, owner, lease_seconds=lease_seconds)

    monkeypatch.setattr(main_module, "_acquire_runtime_resume_lease", _lose)
    response = _resume(resume_client, mission_id, payload)
    assert response.status_code == 409
    assert "lease acquisition lost" in json.dumps(response.json())


def test_a_stale_worker_cannot_renew_a_lease_it_no_longer_owns(
    resume_client: TestClient, resume_db: Session, monkeypatch
):
    waiting = _waiting(resume_client)
    mission_id = waiting["context"]["mission_id"]
    payload = _payload(waiting)

    import app.main as main_module

    original = main_module._renew_runtime_resume_lease

    def _stale(db, item, lease, *, lease_seconds):
        competitor = db.get(RuntimeMissionV2, item.id)
        competitor.resume_lease_owner = "osa:someone-else"
        db.flush()
        return original(db, item, lease, lease_seconds=lease_seconds)

    monkeypatch.setattr(main_module, "_renew_runtime_resume_lease", _stale)
    response = _resume(resume_client, mission_id, payload)
    assert response.status_code == 409
    assert response.json()["detail"] == "Resume lease renewal rejected"


def test_a_renewal_whose_request_row_vanished_is_refused(resume_client: TestClient, resume_db: Session):
    """Direct drive: the lease still matches the mission row, but the request
    it belongs to is gone."""
    waiting = _waiting(resume_client)
    mission_id = waiting["context"]["mission_id"]
    payload = _payload(waiting)
    assert _resume(resume_client, mission_id, payload).status_code == 200
    item = _mission(resume_db, mission_id)
    lease = RuntimeResumeLease(
        request_id="request-that-does-not-exist",
        lease_id="lease-1",
        owner="osa:worker-a",
        generation=item.resume_lease_generation,
        acquired_at=datetime.now(UTC),
        expires_at=datetime.now(UTC) + timedelta(seconds=30),
    )
    with pytest.raises(StateTransitionError):
        _renew_runtime_resume_lease(resume_db, item, lease, lease_seconds=30)


def test_a_lease_that_does_not_point_at_a_waiting_snapshot_is_refused(
    resume_client: TestClient, resume_db: Session
):
    waiting = _waiting(resume_client)
    mission_id = waiting["context"]["mission_id"]
    payload = _payload(waiting)
    assert _resume(resume_client, mission_id, payload).status_code == 200
    item = _mission(resume_db, mission_id)
    # A request that never acquired anything: the snapshot walk finds no
    # waiting state to resume from.
    orphan = RuntimeResumeRequestV2(
        mission_id=mission_id,
        idempotency_key="orphan-request-0001",
        request_hash="0" * 64,
        expected_mission_version=99,
        expected_execution_id=waiting["context"]["execution_id"],
        kind="USER_RESPONSE",
        actor_id="osa",
        status="IN_PROGRESS",
    )
    resume_db.add(orphan)
    resume_db.commit()
    with pytest.raises(StateTransitionError, match="does not reference a waiting snapshot"):
        _resume_snapshot_and_claim_events(resume_db, item, orphan)


def test_a_resume_whose_persisted_input_evidence_vanished_is_refused(
    resume_client: TestClient, resume_db: Session
):
    waiting = _waiting(resume_client)
    mission_id = waiting["context"]["mission_id"]
    payload = _payload(waiting)
    _crashed_worker(resume_db, waiting, payload)

    stored = _record(resume_db, mission_id)
    evidence = resume_db.get(RuntimeEvidenceV2, stored.input_evidence_id)
    assert evidence is not None
    resume_db.execute(delete(RuntimeEvidenceV2).where(RuntimeEvidenceV2.id == evidence.id))
    resume_db.commit()

    response = _resume(resume_client, mission_id, payload, worker="worker-c")
    assert response.status_code == 409
    assert "input evidence" in json.dumps(response.json())
