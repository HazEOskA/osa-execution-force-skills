from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select, update
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.main import (
    Approval,
    Base,
    ResumeMissionV2In,
    RuntimeEvidenceV2,
    RuntimeExecutionEventV2,
    RuntimeMissionV2,
    RuntimeResumeLease,
    RuntimeResumeRequestV2,
    _acquire_runtime_resume_lease,
    _load_runtime_snapshot,
    _persist_runtime_resume_result,
    _record_stale_resume_worker,
    app,
    get_db,
    get_runtime_v2,
)
from app.runtime_v2.contracts import (
    ApprovalGrant,
    MissionContext,
    MissionResumeCommand,
    MissionState,
    Permission,
    Question,
    ResumeInputKind,
    UserResponseInput,
)
from app.runtime_v2.engine import EvidenceError, RuntimeV2, StateTransitionError

ROOT = Path(__file__).resolve().parents[2]
HEADERS = {"Authorization": "Bearer development-only-actions-key-change-me"}


@pytest.fixture
def resume_db() -> Session:
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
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


@pytest.fixture
def git_fixture(tmp_path: Path) -> tuple[Path, str, str]:
    repository = tmp_path / "source-fixture"
    repository.mkdir()
    subprocess.run(
        ["git", "init", "--initial-branch", "resume-fixture"],
        cwd=repository,
        check=True,
        capture_output=True,
        text=True,
    )
    (repository / "tracked.txt").write_text("immutable fixture\n", encoding="utf-8")
    subprocess.run(["git", "add", "tracked.txt"], cwd=repository, check=True)
    subprocess.run(
        [
            "git",
            "-c",
            "user.name=OSA Tests",
            "-c",
            "user.email=osa-tests@example.invalid",
            "commit",
            "-m",
            "fixture",
        ],
        cwd=repository,
        check=True,
        capture_output=True,
        text=True,
    )
    commit_sha = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=repository, text=True).strip()
    return repository, "resume-fixture", commit_sha


def _wait_for_user(client: TestClient) -> dict:
    response = client.post(
        "/api/v2/missions/run",
        headers=HEADERS,
        json={
            "task": "Create a test strategy for durable mission resume",
            "goal": "Resume after an explicit user answer",
            "context": {"requirements": []},
        },
    )
    assert response.status_code == 201
    body = response.json()
    assert body["state"] == "WAITING_FOR_USER"
    assert body["mission_version"] == 1
    return body


def _user_resume(waiting: dict, *, key: str = "resume-user-valid-0001") -> dict:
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


def _acquire_user_lease_without_execution(
    db: Session,
    waiting: dict,
    payload: dict,
    *,
    owner: str = "osa:worker-a",
    lease_seconds: int = 30,
) -> RuntimeResumeLease:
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
    canonical_payload = ResumeMissionV2In.model_validate(payload).model_dump(mode="json")
    request_hash = hashlib.sha256(
        json.dumps(
            canonical_payload,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode()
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
    return _acquire_runtime_resume_lease(
        db,
        item,
        record,
        prepared,
        owner,
        lease_seconds=lease_seconds,
    )


def _wait_for_git_approval(client: TestClient, git_fixture: tuple[Path, str, str]) -> dict:
    repository, branch, commit_sha = git_fixture
    response = client.post(
        "/api/v2/missions/run",
        headers=HEADERS,
        json={
            "task": "Confirm exact repository branch and HEAD with a read-only source preflight",
            "goal": "Bind execution to the real Git source of truth",
            "context": {
                "requirements": ["record the exact source snapshot"],
                "repository": str(repository),
                "branch": branch,
                "commit_sha": commit_sha,
            },
        },
    )
    assert response.status_code == 201
    body = response.json()
    assert body["state"] == "WAITING_FOR_APPROVAL"
    assert body["resolution"]["selected_starting_skills"] == ["git.source-of-truth"]
    return body


def _issue_git_approval(
    client: TestClient,
    commit_sha: str,
    *,
    actor_id: str = "osa",
) -> tuple[str, str]:
    operation_hash = hashlib.sha256(f"git-source:{actor_id}".encode()).hexdigest()
    response = client.post(
        "/api/v1/approvals",
        headers=HEADERS,
        json={
            "action": "skill.execute:git.source-of-truth",
            "environment": "development",
            "commit_sha": commit_sha,
            "operation_hash": operation_hash,
            "actor_id": actor_id,
        },
    )
    assert response.status_code == 200
    return response.json()["token"], operation_hash


def _approval_resume(
    waiting: dict,
    token: str,
    operation_hash: str,
    *,
    actor_id: str = "osa",
    key: str = "resume-approval-valid-0001",
) -> dict:
    return {
        "expected_mission_version": waiting["mission_version"],
        "expected_execution_id": waiting["context"]["execution_id"],
        "idempotency_key": key,
        "approval": {
            "token": token,
            "skill_id": "git.source-of-truth",
            "operation_hash": operation_hash,
            "actor_id": actor_id,
        },
    }


def test_valid_waiting_for_user_resume_is_durable_idempotent_and_chained(
    resume_client: TestClient,
    resume_db: Session,
):
    waiting = _wait_for_user(resume_client)
    mission_id = waiting["context"]["mission_id"]
    payload = _user_resume(waiting)

    resumed = resume_client.post(f"/api/v2/missions/{mission_id}/resume", headers=HEADERS, json=payload)
    assert resumed.status_code == 200, resumed.text
    body = resumed.json()
    assert body["state"] == "COMPLETED"
    assert body["mission_version"] == 2
    assert body["context"]["requirements"] == payload["user_response"]["answers"]["testing-requirements"]
    assert body["resume"]["guarantee"] == ("AT_MOST_ONE_ACCEPTED_TRANSITION_WITH_IDEMPOTENT_RESPONSE_REPLAY")
    assert [item["event_type"] for item in body["events"]].count("MISSION_RESUME_CLAIMED") == 1
    event_types = [item["event_type"] for item in body["events"]]
    resume_index = event_types.index("MISSION_RESUME_CLAIMED")
    assert event_types[resume_index + 1 :].count("SKILL_STARTED") == 2
    resume_input = next(
        item for item in body["evidence"] if item["check_id"] == "runtime.resume.user-response"
    )
    assert resume_input["authority"] == "ARTIFACT_PRESENT"
    assert all(item["authority"] != "INDEPENDENTLY_VERIFIED" for item in [resume_input])

    event_count = len(resume_db.scalars(select(RuntimeExecutionEventV2)).all())
    evidence_count = len(resume_db.scalars(select(RuntimeEvidenceV2)).all())
    duplicate = resume_client.post(f"/api/v2/missions/{mission_id}/resume", headers=HEADERS, json=payload)
    assert duplicate.status_code == 200
    assert duplicate.json()["resume"]["duplicate"] is True
    assert len(resume_db.scalars(select(RuntimeExecutionEventV2)).all()) == event_count
    assert len(resume_db.scalars(select(RuntimeEvidenceV2)).all()) == evidence_count
    altered_replay = json.loads(json.dumps(payload))
    altered_replay["user_response"]["answers"]["testing-requirements"] = ["different payload"]
    collision = resume_client.post(
        f"/api/v2/missions/{mission_id}/resume", headers=HEADERS, json=altered_replay
    )
    assert collision.status_code == 409
    assert "innym payloadem" in collision.text
    assert len(resume_db.scalars(select(RuntimeExecutionEventV2)).all()) == event_count
    assert len(resume_db.scalars(select(RuntimeEvidenceV2)).all()) == evidence_count

    snapshot = _load_runtime_snapshot(resume_db, resume_db.get(RuntimeMissionV2, mission_id))
    RuntimeV2.verify_snapshot_integrity(snapshot)
    assert snapshot.events[-1].state.value == "COMPLETED"
    requests = resume_db.scalars(select(RuntimeResumeRequestV2)).all()
    assert len(requests) == 1
    assert requests[0].status == "COMPLETED"


def test_resume_rejects_stale_identity_wrong_state_terminal_and_replay(
    resume_client: TestClient,
):
    waiting = _wait_for_user(resume_client)
    mission_id = waiting["context"]["mission_id"]
    payload = _user_resume(waiting)

    stale_execution = json.loads(json.dumps(payload))
    stale_execution["expected_execution_id"] = "stale-execution-id"
    assert (
        resume_client.post(
            f"/api/v2/missions/{mission_id}/resume", headers=HEADERS, json=stale_execution
        ).status_code
        == 409
    )
    stale_version = json.loads(json.dumps(payload))
    stale_version["expected_mission_version"] = 2
    assert (
        resume_client.post(
            f"/api/v2/missions/{mission_id}/resume", headers=HEADERS, json=stale_version
        ).status_code
        == 409
    )
    wrong_kind = {key: value for key, value in payload.items() if key != "user_response"} | {
        "idempotency_key": "resume-wrong-wait-kind",
        "approval": {
            "token": "not.consumed",
            "skill_id": "git.source-of-truth",
            "operation_hash": "f" * 64,
            "actor_id": "osa",
        },
    }
    assert (
        resume_client.post(
            f"/api/v2/missions/{mission_id}/resume", headers=HEADERS, json=wrong_kind
        ).status_code
        == 409
    )
    unauthorized_user = json.loads(json.dumps(payload))
    unauthorized_user["idempotency_key"] = "resume-unauthorized-user"
    unauthorized_user["user_response"]["actor_id"] = "different-actor"
    assert (
        resume_client.post(
            f"/api/v2/missions/{mission_id}/resume", headers=HEADERS, json=unauthorized_user
        ).status_code
        == 403
    )

    assert (
        resume_client.post(f"/api/v2/missions/{mission_id}/resume", headers=HEADERS, json=payload).status_code
        == 200
    )
    replay = json.loads(json.dumps(payload))
    replay["idempotency_key"] = "resume-after-terminal"
    replay["expected_mission_version"] = 2
    terminal = resume_client.post(f"/api/v2/missions/{mission_id}/resume", headers=HEADERS, json=replay)
    assert terminal.status_code == 409
    assert "not resumable" in terminal.text


def test_valid_approval_resume_binds_actor_prevents_reuse_and_runs_git_once(
    resume_client: TestClient,
    resume_db: Session,
    git_fixture: tuple[Path, str, str],
):
    repository, _, commit_sha = git_fixture
    waiting = _wait_for_git_approval(resume_client, git_fixture)
    mission_id = waiting["context"]["mission_id"]

    unauthorized_token, unauthorized_hash = _issue_git_approval(
        resume_client, commit_sha, actor_id="different-actor"
    )
    unauthorized = resume_client.post(
        f"/api/v2/missions/{mission_id}/resume",
        headers=HEADERS,
        json=_approval_resume(
            waiting,
            unauthorized_token,
            unauthorized_hash,
            actor_id="different-actor",
            key="resume-unauthorized-actor",
        ),
    )
    assert unauthorized.status_code == 403
    unauthorized_record = resume_db.scalar(select(Approval).where(Approval.actor_id == "different-actor"))
    assert unauthorized_record is not None and unauthorized_record.consumed_at is None

    token, operation_hash = _issue_git_approval(resume_client, commit_sha)
    payload = _approval_resume(waiting, token, operation_hash)
    resumed = resume_client.post(f"/api/v2/missions/{mission_id}/resume", headers=HEADERS, json=payload)
    assert resumed.status_code == 200
    body = resumed.json()
    assert body["state"] == "COMPLETED"
    assert body["context"]["completed_skills"] == ["git.source-of-truth"]
    assert [item["event_type"] for item in body["events"]].count("SKILL_STARTED") == 1
    snapshot = body["context"]["known_facts"]["git.source-of-truth.snapshot"]
    assert snapshot["top_level"] == str(repository.resolve())
    assert snapshot["head_sha"] == commit_sha
    approval_evidence = next(
        item for item in body["evidence"] if item["check_id"] == "runtime.resume.approval-binding"
    )
    assert approval_evidence["authority"] == "MECHANICALLY_VERIFIED"
    git_evidence = next(
        item for item in body["evidence"] if item["check_id"] == "git.source-of-truth.snapshot-verified"
    )
    assert git_evidence["authority"] == "MECHANICALLY_VERIFIED"

    duplicate = resume_client.post(f"/api/v2/missions/{mission_id}/resume", headers=HEADERS, json=payload)
    assert duplicate.status_code == 200
    assert duplicate.json()["resume"]["duplicate"] is True

    second_wait = _wait_for_git_approval(resume_client, git_fixture)
    replay_payload = _approval_resume(
        second_wait,
        token,
        operation_hash,
        key="resume-replayed-approval",
    )
    rejected = resume_client.post(
        f"/api/v2/missions/{second_wait['context']['mission_id']}/resume",
        headers=HEADERS,
        json=replay_payload,
    )
    assert rejected.status_code == 403
    assert "ponowne użycie" in rejected.text


def test_approval_resume_recovers_after_worker_failure_without_reconsuming_approval(
    resume_client: TestClient,
    resume_db: Session,
    git_fixture: tuple[Path, str, str],
    monkeypatch: pytest.MonkeyPatch,
):
    _, _, commit_sha = git_fixture
    waiting = _wait_for_git_approval(resume_client, git_fixture)
    mission_id = waiting["context"]["mission_id"]
    token, operation_hash = _issue_git_approval(resume_client, commit_sha)
    payload = _approval_resume(
        waiting,
        token,
        operation_hash,
        key="resume-approval-worker-failure-recovery",
    )
    original_resume = RuntimeV2.resume

    def fail_after_atomic_claim(self: RuntimeV2, *args, **kwargs):
        raise StateTransitionError("injected worker failure after durable approval claim")

    monkeypatch.setattr(RuntimeV2, "resume", fail_after_atomic_claim)
    failed = resume_client.post(
        f"/api/v2/missions/{mission_id}/resume",
        headers=HEADERS | {"X-OSA-Worker-ID": "approval-worker-a"},
        json=payload,
    )
    assert failed.status_code == 409, failed.text
    assert failed.json()["detail"]["code"] == "RESUME_FAILED_AFTER_ATOMIC_CLAIM"

    mission = resume_db.get(RuntimeMissionV2, mission_id)
    request = resume_db.scalar(
        select(RuntimeResumeRequestV2).where(RuntimeResumeRequestV2.mission_id == mission_id)
    )
    approval = resume_db.get(Approval, request.approval_id)
    assert mission.state == "RESUMING"
    assert request.status == "RECOVERY_REQUIRED"
    assert approval is not None and approval.consumed_at is not None

    expired_at = datetime.now(UTC) - timedelta(seconds=5)
    mission.resume_lease_expires_at = expired_at
    request.lease_expires_at = expired_at
    resume_db.commit()
    monkeypatch.setattr(RuntimeV2, "resume", original_resume)

    recovered = resume_client.post(
        f"/api/v2/missions/{mission_id}/resume",
        headers=HEADERS | {"X-OSA-Worker-ID": "approval-worker-b"},
        json=payload,
    )
    assert recovered.status_code == 200, recovered.text
    body = recovered.json()
    assert body["state"] == "COMPLETED"
    assert body["resume"]["recovered"] is True
    assert body["resume"]["lease_generation"] == 2
    assert sum(item["event_type"] == "MISSION_RESUME_CLAIMED" for item in body["events"]) == 1
    assert sum(item["check_id"] == "runtime.resume.approval-binding" for item in body["evidence"]) == 1
    assert resume_db.get(Approval, approval.id).consumed_at == approval.consumed_at
    resume_db.expire_all()
    RuntimeV2.verify_snapshot_integrity(
        _load_runtime_snapshot(resume_db, resume_db.get(RuntimeMissionV2, mission_id))
    )


def test_wrong_input_cannot_resume_approval_wait(
    resume_client: TestClient,
    git_fixture: tuple[Path, str, str],
):
    waiting = _wait_for_git_approval(resume_client, git_fixture)
    response = resume_client.post(
        f"/api/v2/missions/{waiting['context']['mission_id']}/resume",
        headers=HEADERS,
        json={
            "expected_mission_version": waiting["mission_version"],
            "expected_execution_id": waiting["context"]["execution_id"],
            "idempotency_key": "resume-wrong-user-input",
            "user_response": {
                "actor_id": "osa",
                "answers": {"testing-requirements": ["not applicable"]},
            },
        },
    )
    assert response.status_code == 409


def test_two_competing_optimistic_claims_have_one_winner(
    resume_client: TestClient,
    resume_db: Session,
):
    waiting = _wait_for_user(resume_client)
    mission_id = waiting["context"]["mission_id"]
    factory = sessionmaker(bind=resume_db.get_bind(), expire_on_commit=False)
    first = factory()
    second = factory()
    try:
        assert first.get(RuntimeMissionV2, mission_id).version == 1
        assert second.get(RuntimeMissionV2, mission_id).version == 1
        first_claim = first.execute(
            update(RuntimeMissionV2)
            .where(
                RuntimeMissionV2.id == mission_id,
                RuntimeMissionV2.version == 1,
                RuntimeMissionV2.execution_id == waiting["context"]["execution_id"],
                RuntimeMissionV2.state == "WAITING_FOR_USER",
            )
            .values(state="RESUMING", version=2)
        )
        first.commit()
        second_claim = second.execute(
            update(RuntimeMissionV2)
            .where(
                RuntimeMissionV2.id == mission_id,
                RuntimeMissionV2.version == 1,
                RuntimeMissionV2.execution_id == waiting["context"]["execution_id"],
                RuntimeMissionV2.state == "WAITING_FOR_USER",
            )
            .values(state="RESUMING", version=2)
        )
        second.commit()
        assert first_claim.rowcount == 1
        assert second_claim.rowcount == 0
    finally:
        first.close()
        second.close()


def test_expired_resuming_lease_is_recovered_and_stale_worker_commit_is_audited(
    resume_client: TestClient,
    resume_db: Session,
):
    waiting = _wait_for_user(resume_client)
    payload = _user_resume(waiting, key="resume-expired-lease-recovery")
    mission_id = waiting["context"]["mission_id"]
    worker_a = _acquire_user_lease_without_execution(resume_db, waiting, payload)

    leased = resume_db.get(RuntimeMissionV2, mission_id)
    request = resume_db.scalar(
        select(RuntimeResumeRequestV2).where(RuntimeResumeRequestV2.mission_id == mission_id)
    )
    assert leased.state == "RESUMING"
    assert leased.resume_lease_owner == "osa:worker-a"
    assert leased.resume_lease_generation == 1
    assert request.input_evidence_id is not None
    before_recovery_events = resume_db.scalars(
        select(RuntimeExecutionEventV2)
        .where(RuntimeExecutionEventV2.mission_id == mission_id)
        .order_by(RuntimeExecutionEventV2.sequence)
    ).all()
    assert before_recovery_events[-1].event_type == "RESUME_LEASE_ACQUIRED"
    active_lease = resume_client.post(
        f"/api/v2/missions/{mission_id}/resume",
        headers=HEADERS | {"X-OSA-Worker-ID": "worker-b-too-early"},
        json=payload,
    )
    assert active_lease.status_code == 409, active_lease.text
    active_detail = active_lease.json()["detail"]
    assert isinstance(active_detail, dict), active_lease.text
    assert active_detail["code"] == "RESUME_LEASE_ACTIVE"

    expired_at = datetime.now(UTC) - timedelta(seconds=5)
    resume_db.execute(
        update(RuntimeMissionV2)
        .where(RuntimeMissionV2.id == mission_id)
        .values(resume_lease_expires_at=expired_at)
    )
    resume_db.execute(
        update(RuntimeResumeRequestV2)
        .where(RuntimeResumeRequestV2.id == request.id)
        .values(lease_expires_at=expired_at)
    )
    resume_db.commit()

    recovered = resume_client.post(
        f"/api/v2/missions/{mission_id}/resume",
        headers=HEADERS | {"X-OSA-Worker-ID": "worker-b"},
        json=payload,
    )
    assert recovered.status_code == 200
    body = recovered.json()
    assert body["state"] == "COMPLETED"
    assert body["resume"]["recovered"] is True
    assert body["resume"]["lease_generation"] == 2
    event_types = [item["event_type"] for item in body["events"]]
    assert event_types.count("RESUME_LEASE_ACQUIRED") == 1
    assert event_types.count("RESUME_LEASE_EXPIRED") == 1
    assert event_types.count("RESUME_RECOVERY_CLAIMED") == 1
    assert event_types.count("RESUME_LEASE_RENEWED") == 1
    assert event_types.count("MISSION_RESUME_CLAIMED") == 1
    assert len({item["event_id"] for item in body["events"]}) == len(body["events"])
    assert len({item["evidence_id"] for item in body["evidence"]}) == len(body["evidence"])
    assert sum(item["check_id"] == "runtime.resume.user-response" for item in body["evidence"]) == 1

    completed_item = resume_db.get(RuntimeMissionV2, mission_id)
    completed_snapshot = _load_runtime_snapshot(resume_db, completed_item)
    with pytest.raises(StateTransitionError, match="stale worker"):
        _persist_runtime_resume_result(
            resume_db,
            completed_item,
            completed_snapshot,
            request,
            body,
            worker_a,
            prior_event_ids={item.event_id for item in completed_snapshot.events},
            prior_evidence_ids={item.evidence_id for item in completed_snapshot.evidence},
        )
    _record_stale_resume_worker(
        resume_db,
        mission_id,
        worker_a,
        "delayed worker A attempted commit after recovery",
    )
    audited = _load_runtime_snapshot(resume_db, resume_db.get(RuntimeMissionV2, mission_id))
    RuntimeV2.verify_snapshot_integrity(audited)
    assert audited.events[-1].event_type == "RESUME_STALE_WORKER_REJECTED"
    assert sum(item.event_type == "MISSION_RESUME_CLAIMED" for item in audited.events) == 1
    assert len({item.evidence_id for item in audited.evidence}) == len(audited.evidence)


def test_pre_lease_resuming_orphan_has_compatibility_recovery_path(
    resume_client: TestClient,
    resume_db: Session,
):
    waiting = _wait_for_user(resume_client)
    payload = _user_resume(waiting, key="resume-legacy-unleased-orphan")
    canonical_payload = ResumeMissionV2In.model_validate(payload).model_dump(mode="json")
    request_hash = hashlib.sha256(
        json.dumps(
            canonical_payload,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode()
    ).hexdigest()
    mission_id = waiting["context"]["mission_id"]
    record = RuntimeResumeRequestV2(
        mission_id=mission_id,
        idempotency_key=payload["idempotency_key"],
        request_hash=request_hash,
        expected_mission_version=waiting["mission_version"],
        expected_execution_id=waiting["context"]["execution_id"],
        kind="USER_RESPONSE",
        actor_id="osa",
        status="FAILED",
        response={"state": "RESUMING", "recovery_required": True},
        completed_at=datetime.now(UTC),
    )
    resume_db.add(record)
    resume_db.execute(
        update(RuntimeMissionV2)
        .where(RuntimeMissionV2.id == mission_id)
        .values(state="RESUMING", version=waiting["mission_version"] + 1)
    )
    resume_db.commit()

    recovered = resume_client.post(
        f"/api/v2/missions/{mission_id}/resume",
        headers=HEADERS | {"X-OSA-Worker-ID": "legacy-recovery-worker"},
        json=payload,
    )
    assert recovered.status_code == 200, recovered.text
    body = recovered.json()
    assert body["state"] == "COMPLETED"
    assert body["resume"]["recovered"] is True
    recovery_event = next(item for item in body["events"] if item["event_type"] == "RESUME_RECOVERY_CLAIMED")
    assert recovery_event["payload"]["legacy_unleased_orphan"] is True
    assert sum(item["event_type"] == "MISSION_RESUME_CLAIMED" for item in body["events"]) == 1
    RuntimeV2.verify_snapshot_integrity(
        _load_runtime_snapshot(resume_db, resume_db.get(RuntimeMissionV2, mission_id))
    )


def test_wait_then_resume_survives_real_python_process_restart(tmp_path: Path):
    database = tmp_path / "restart-resume.sqlite3"
    environment = os.environ.copy()
    environment["OSA_DATABASE_URL"] = f"sqlite:///{database}"
    environment["PYTHONPATH"] = str(ROOT)
    wait_script = r"""
import json
from fastapi.testclient import TestClient
from app.main import app

headers = {"Authorization": "Bearer development-only-actions-key-change-me"}
with TestClient(app) as client:
    response = client.post(
        "/api/v2/missions/run",
        headers=headers,
        json={
            "task": "Create a test strategy for process restart resume",
            "context": {"requirements": []},
        },
    )
    response.raise_for_status()
    print(json.dumps(response.json(), separators=(",", ":")))
"""
    waited = subprocess.run(
        [sys.executable, "-c", wait_script],
        cwd=ROOT,
        env=environment,
        check=True,
        capture_output=True,
        text=True,
    )
    waiting = json.loads(waited.stdout.strip().splitlines()[-1])
    assert waiting["state"] == "WAITING_FOR_USER"
    environment["OSA_RESTART_WAITING_JSON"] = json.dumps(waiting, separators=(",", ":"))
    resume_script = r"""
import json
import os
from fastapi.testclient import TestClient
from app.main import app

waiting = json.loads(os.environ["OSA_RESTART_WAITING_JSON"])
headers = {"Authorization": "Bearer development-only-actions-key-change-me"}
payload = {
    "expected_mission_version": waiting["mission_version"],
    "expected_execution_id": waiting["context"]["execution_id"],
    "idempotency_key": "resume-after-process-restart",
    "user_response": {
        "actor_id": "osa",
        "answers": {"testing-requirements": ["persist and resume after restart"]},
    },
}
with TestClient(app) as client:
    response = client.post(
        f"/api/v2/missions/{waiting['context']['mission_id']}/resume",
        headers=headers,
        json=payload,
    )
    response.raise_for_status()
    print(json.dumps(response.json(), separators=(",", ":")))
"""
    resumed = subprocess.run(
        [sys.executable, "-c", resume_script],
        cwd=ROOT,
        env=environment,
        check=True,
        capture_output=True,
        text=True,
    )
    result = json.loads(resumed.stdout.strip().splitlines()[-1])
    assert result["state"] == "COMPLETED"
    assert result["mission_version"] == 2
    assert [item["event_type"] for item in result["events"]].count("MISSION_RESUME_CLAIMED") == 1


def test_process_crash_after_lease_is_recovered_by_new_process_and_stale_commit_loses(
    tmp_path: Path,
):
    database = tmp_path / "crash-recovery.sqlite3"
    crash_record = tmp_path / "worker-a-lease.json"
    environment = os.environ.copy()
    environment["OSA_DATABASE_URL"] = f"sqlite:///{database}"
    # A generous TTL, deliberately. This env var (Settings.resume_lease_seconds,
    # OSA_ prefix) sets the TTL for *every* lease in these child processes,
    # including the recovering worker B's own lease. It used to be 1 second so
    # that worker A's lease would lapse during a wall-clock sleep -- but that
    # also gave worker B one second to acquire, execute and renew its own
    # lease, which coverage instrumentation routinely overran, producing a 409
    # "Resume lease renewal rejected" that had nothing to do with the
    # behaviour under test. Worker A's lease is now expired explicitly below,
    # so a long TTL is both safe and stronger: 30 seconds cannot lapse on its
    # own within this test, which means recovery can only be attributable to
    # the forced expiry.
    environment["OSA_RESUME_LEASE_SECONDS"] = "30"
    environment["OSA_CRASH_RECORD"] = str(crash_record)
    environment["PYTHONPATH"] = str(ROOT)
    acquire_script = r"""
import hashlib
import json
import os
from pathlib import Path
from fastapi.testclient import TestClient
from app.main import (
    RuntimeMissionV2, RuntimeResumeRequestV2, ResumeMissionV2In, SessionLocal,
    _acquire_runtime_resume_lease, _load_runtime_snapshot, app, get_runtime_v2,
)
from app.runtime_v2.contracts import MissionResumeCommand, ResumeInputKind, UserResponseInput

headers = {"Authorization": "Bearer development-only-actions-key-change-me"}
with TestClient(app) as client:
    response = client.post(
        "/api/v2/missions/run",
        headers=headers,
        json={
            "task": "Create a test strategy for crashed lease recovery",
            "goal": "Recover the accepted mission transition after worker death",
            "context": {"requirements": []},
        },
    )
    response.raise_for_status()
    waiting = response.json()
payload = {
    "expected_mission_version": waiting["mission_version"],
    "expected_execution_id": waiting["context"]["execution_id"],
    "idempotency_key": "resume-process-crash-recovery",
    "user_response": {
        "actor_id": "osa",
        "answers": {"testing-requirements": ["recover after worker process death"]},
    },
}
value = ResumeMissionV2In.model_validate(payload)
canonical = value.model_dump(mode="json")
request_hash = hashlib.sha256(
    json.dumps(canonical, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
).hexdigest()
db = SessionLocal()
item = db.get(RuntimeMissionV2, waiting["context"]["mission_id"])
snapshot = _load_runtime_snapshot(db, item)
command = MissionResumeCommand(
    kind=ResumeInputKind.USER_RESPONSE,
    expected_mission_version=value.expected_mission_version,
    expected_execution_id=value.expected_execution_id,
    idempotency_key=value.idempotency_key,
    user_response=UserResponseInput.model_validate(value.user_response.model_dump()),
)
prepared = get_runtime_v2().prepare_resume(snapshot, command)
record = RuntimeResumeRequestV2(
    mission_id=item.id,
    idempotency_key=value.idempotency_key,
    request_hash=request_hash,
    expected_mission_version=value.expected_mission_version,
    expected_execution_id=value.expected_execution_id,
    kind="USER_RESPONSE",
    actor_id="osa",
    status="IN_PROGRESS",
)
db.add(record)
db.flush()
lease = _acquire_runtime_resume_lease(
    db, item, record, prepared, "osa:worker-a-process", lease_seconds=30
)
Path(os.environ["OSA_CRASH_RECORD"]).write_text(
    json.dumps(
        {
            "mission_id": item.id,
            "payload": payload,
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
    crashed = subprocess.run(
        [sys.executable, "-c", acquire_script],
        cwd=ROOT,
        env=environment,
        check=False,
        capture_output=True,
        text=True,
    )
    assert crashed.returncode == 23
    saved = json.loads(crash_record.read_text(encoding="utf-8"))

    # Expire worker A's lease by writing the timestamp, not by sleeping past a
    # 1-second TTL. The wall-clock version of this step was flaky: the lease's
    # expires_at is stamped inside the crashed child, so the parent's sleep and
    # the child's clock only had ~0.2s of slack, which coverage instrumentation
    # and a loaded machine routinely ate -- worker B then got 409
    # RESUME_LEASE_ACTIVE and the test failed for timing reasons, not behaviour.
    # This mirrors the deterministic expiry already used by
    # test_expired_resuming_lease_is_recovered_and_stale_worker_commit_is_audited
    # and exercises exactly the same recovery path: a lease left behind by a
    # dead process, already past its expiry, taken over by a new worker.
    expired_at = datetime.now(UTC) - timedelta(seconds=5)
    crash_engine = create_engine(f"sqlite:///{database}")
    try:
        with crash_engine.begin() as connection:
            connection.execute(
                update(RuntimeMissionV2)
                .where(RuntimeMissionV2.id == saved["mission_id"])
                .values(resume_lease_expires_at=expired_at)
            )
            connection.execute(
                update(RuntimeResumeRequestV2)
                .where(RuntimeResumeRequestV2.id == saved["request_id"])
                .values(lease_expires_at=expired_at)
            )
    finally:
        crash_engine.dispose()

    environment["OSA_CRASH_PAYLOAD"] = json.dumps(saved, separators=(",", ":"))
    recovery_script = r"""
import json
import os
from fastapi.testclient import TestClient
from app.main import app

saved = json.loads(os.environ["OSA_CRASH_PAYLOAD"])
headers = {
    "Authorization": "Bearer development-only-actions-key-change-me",
    "X-OSA-Worker-ID": "worker-b-process",
}
with TestClient(app) as client:
    response = client.post(
        f"/api/v2/missions/{saved['mission_id']}/resume",
        headers=headers,
        json=saved["payload"],
    )
    response.raise_for_status()
    print(json.dumps(response.json(), separators=(",", ":")))
"""
    recovered = subprocess.run(
        [sys.executable, "-c", recovery_script],
        cwd=ROOT,
        env=environment,
        check=True,
        capture_output=True,
        text=True,
    )
    recovered_body = json.loads(recovered.stdout.strip().splitlines()[-1])
    assert recovered_body["state"] == "COMPLETED"
    assert recovered_body["resume"]["recovered"] is True

    stale_script = r"""
import json
import os
from datetime import datetime
from app.main import (
    RuntimeMissionV2, RuntimeResumeLease, RuntimeResumeRequestV2, SessionLocal,
    _load_runtime_snapshot, _persist_runtime_resume_result, _record_stale_resume_worker,
)
from app.runtime_v2.engine import StateTransitionError

saved = json.loads(os.environ["OSA_CRASH_PAYLOAD"])
db = SessionLocal()
item = db.get(RuntimeMissionV2, saved["mission_id"])
snapshot = _load_runtime_snapshot(db, item)
record = db.get(RuntimeResumeRequestV2, saved["request_id"])
lease = RuntimeResumeLease(
    request_id=saved["request_id"],
    lease_id=saved["lease_id"],
    owner=saved["owner"],
    generation=saved["generation"],
    acquired_at=datetime.fromisoformat(saved["acquired_at"]),
    expires_at=datetime.fromisoformat(saved["expires_at"]),
)
try:
    _persist_runtime_resume_result(
        db,
        item,
        snapshot,
        record,
        {"state": "COMPLETED"},
        lease,
        prior_event_ids={event.event_id for event in snapshot.events},
        prior_evidence_ids={evidence.evidence_id for evidence in snapshot.evidence},
    )
except StateTransitionError as exc:
    _record_stale_resume_worker(db, item.id, lease, str(exc))
    print("STALE_REJECTED")
else:
    raise SystemExit("stale worker commit unexpectedly succeeded")
"""
    stale = subprocess.run(
        [sys.executable, "-c", stale_script],
        cwd=ROOT,
        env=environment,
        check=True,
        capture_output=True,
        text=True,
    )
    assert stale.stdout.strip().splitlines()[-1] == "STALE_REJECTED"

    verification_engine = create_engine(f"sqlite:///{database}")
    verification_session = sessionmaker(bind=verification_engine, expire_on_commit=False)()
    try:
        final_item = verification_session.get(RuntimeMissionV2, saved["mission_id"])
        final = _load_runtime_snapshot(verification_session, final_item)
        RuntimeV2.verify_snapshot_integrity(final)
        event_types = [item.event_type for item in final.events]
        assert event_types.count("RESUME_RECOVERY_CLAIMED") == 1
        assert event_types.count("MISSION_RESUME_CLAIMED") == 1
        assert event_types.count("RESUME_STALE_WORKER_REJECTED") == 1
        assert len({item.evidence_id for item in final.evidence}) == len(final.evidence)
    finally:
        verification_session.close()
        verification_engine.dispose()


def _direct_user_command(waiting, answers, *, key="direct-resume-command"):
    return MissionResumeCommand(
        kind=ResumeInputKind.USER_RESPONSE,
        expected_mission_version=waiting.mission_version,
        expected_execution_id=waiting.context.execution_id,
        idempotency_key=key,
        user_response=UserResponseInput(actor_id="osa", answers=answers),
    )


def test_runtime_resume_rejects_direct_stale_wrong_kind_and_bad_answers(
    git_fixture: tuple[Path, str, str],
):
    runtime = RuntimeV2()
    waiting = runtime.run(
        MissionContext(
            goal="collect testing requirements",
            original_intent="Create a test strategy for direct resume validation",
            requirements=[],
        )
    )
    assert waiting.state == MissionState.WAITING_FOR_USER
    valid = _direct_user_command(waiting, {"testing-requirements": ["exact assertion"]})
    with pytest.raises(StateTransitionError, match="Stale mission version"):
        runtime.resume(waiting, valid.model_copy(update={"expected_mission_version": 2}))
    with pytest.raises(StateTransitionError, match="Stale execution ID"):
        runtime.resume(waiting, valid.model_copy(update={"expected_execution_id": "stale-direct-id"}))
    with pytest.raises(StateTransitionError, match="unknown mission question"):
        runtime.resume(waiting, _direct_user_command(waiting, {"unknown": "answer"}))
    with pytest.raises(StateTransitionError, match="requirements response"):
        runtime.resume(waiting, _direct_user_command(waiting, {"testing-requirements": []}))

    repository, branch, commit_sha = git_fixture
    approval_wait = runtime.run(
        MissionContext(
            goal="bind source",
            original_intent="Confirm exact repository branch and HEAD with a source preflight",
            requirements=["source snapshot"],
            repository=str(repository),
            branch=branch,
            commit_sha=commit_sha,
        )
    )
    assert approval_wait.state == MissionState.WAITING_FOR_APPROVAL
    with pytest.raises(StateTransitionError, match="USER_RESPONSE cannot"):
        runtime.resume(
            approval_wait,
            _direct_user_command(approval_wait, {"testing-requirements": ["wrong state"]}),
        )
    approval = ApprovalGrant(
        approval_id="approval-direct",
        skill_id="git.source-of-truth",
        permission=Permission.YELLOW,
        operation_hash="a" * 64,
        verified_by_engine=True,
        actor_id="osa",
    )
    approval_command = MissionResumeCommand(
        kind=ResumeInputKind.APPROVAL,
        expected_mission_version=waiting.mission_version,
        expected_execution_id=waiting.context.execution_id,
        idempotency_key="direct-approval-wrong-state",
        approval=approval,
    )
    with pytest.raises(StateTransitionError, match="APPROVAL cannot"):
        runtime.resume(waiting, approval_command)

    completed = runtime.run(
        MissionContext(
            goal="complete",
            original_intent="Create a test strategy",
            requirements=["one assertion"],
        )
    )
    with pytest.raises(StateTransitionError, match="not resumable"):
        runtime.resume(completed, _direct_user_command(completed, {"unused": "answer"}))


@pytest.mark.parametrize(
    ("path", "answer"),
    [
        ("constraints", ["do not mutate source"]),
        ("repository", "/tmp/nonexistent-repository-for-resume"),
        (None, "explicit clarification"),
    ],
)
def test_runtime_resume_applies_only_controlled_user_context_paths(path, answer):
    runtime = RuntimeV2()
    waiting = runtime.run(
        MissionContext(
            goal="controlled context patch",
            original_intent="Create a test strategy for controlled context patching",
            requirements=[],
        )
    )
    context = waiting.context.model_copy(deep=True)
    context.open_questions = [
        Question(id="controlled-question", text="Provide controlled context", required_context_path=path)
    ]
    snapshot = waiting.model_copy(update={"context": context})
    result = runtime.resume(
        snapshot,
        _direct_user_command(snapshot, {"controlled-question": answer}, key=f"resume-{path or 'fact'}"),
    )
    if path == "constraints":
        assert "do not mutate source" in result.context.constraints
    elif path == "repository":
        assert result.context.repository == answer
    else:
        assert result.context.known_facts["mission.user-response.controlled-question"] == answer


def test_runtime_resume_rejects_known_fact_conflict_and_unbound_or_replayed_approval(
    git_fixture: tuple[Path, str, str],
):
    runtime = RuntimeV2()
    waiting = runtime.run(
        MissionContext(
            goal="known fact patch",
            original_intent="Create a test strategy for known fact patch",
            requirements=[],
            known_facts={"locked": "before"},
        )
    )
    context = waiting.context.model_copy(deep=True)
    context.open_questions = [
        Question(
            id="known-fact-question",
            text="Provide locked fact",
            required_context_path="known_facts.locked",
        )
    ]
    snapshot = waiting.model_copy(update={"context": context})
    with pytest.raises(StateTransitionError, match="conflicts with known fact"):
        runtime.resume(
            snapshot,
            _direct_user_command(snapshot, {"known-fact-question": "after"}),
        )

    repository, branch, commit_sha = git_fixture
    approval_wait = runtime.run(
        MissionContext(
            goal="approval binding",
            original_intent="Confirm exact repository branch and HEAD with a source preflight",
            requirements=["source snapshot"],
            repository=str(repository),
            branch=branch,
            commit_sha=commit_sha,
        )
    )
    approval = ApprovalGrant(
        approval_id="approval-binding-direct",
        skill_id="git.source-of-truth",
        permission=Permission.YELLOW,
        operation_hash="b" * 64,
        verified_by_engine=True,
        actor_id="osa",
    )
    command = MissionResumeCommand(
        kind=ResumeInputKind.APPROVAL,
        expected_mission_version=1,
        expected_execution_id=approval_wait.context.execution_id,
        idempotency_key="approval-binding-direct-key",
        approval=approval,
    )
    with pytest.raises(StateTransitionError, match="not bound"):
        runtime.resume(
            approval_wait,
            command.model_copy(
                update={"approval": approval.model_copy(update={"skill_id": "testing.strategy"})}
            ),
        )
    replay_context = approval_wait.context.model_copy(deep=True)
    replay_context.approvals.append(approval)
    with pytest.raises(StateTransitionError, match="replay"):
        runtime.resume(approval_wait.model_copy(update={"context": replay_context}), command)

    fallback = approval_wait.model_copy(update={"transitions": []})
    assert runtime._waiting_approval_skill(fallback) == "git.source-of-truth"
    with pytest.raises(StateTransitionError, match="no bound skill"):
        runtime._waiting_approval_skill(fallback.model_copy(update={"events": []}))


def test_snapshot_integrity_falsification_rejects_every_identity_break():
    runtime = RuntimeV2()
    valid = runtime.run(
        MissionContext(
            goal="integrity proof",
            original_intent="Create a test strategy for integrity proof",
            requirements=["verify chain and evidence identity"],
        )
    )
    RuntimeV2.verify_snapshot_integrity(valid)

    duplicate_events = list(valid.events)
    duplicate_events[1] = duplicate_events[1].model_copy(update={"event_id": duplicate_events[0].event_id})
    with pytest.raises(StateTransitionError, match="Duplicate"):
        RuntimeV2.verify_snapshot_integrity(valid.model_copy(update={"events": duplicate_events}))

    wrong_identity = list(valid.events)
    wrong_identity[0] = wrong_identity[0].model_copy(update={"mission_id": "wrong-mission"})
    with pytest.raises(StateTransitionError, match="identity/sequence"):
        RuntimeV2.verify_snapshot_integrity(valid.model_copy(update={"events": wrong_identity}))

    impossible = list(valid.events)
    impossible[0] = impossible[0].model_copy(update={"state": MissionState.READY})
    with pytest.raises(StateTransitionError, match="impossible"):
        RuntimeV2.verify_snapshot_integrity(valid.model_copy(update={"events": impossible}))

    bad_hash = list(valid.events)
    bad_hash[0] = bad_hash[0].model_copy(update={"event_hash": "f" * 64})
    with pytest.raises(StateTransitionError, match="hash mismatch"):
        RuntimeV2.verify_snapshot_integrity(valid.model_copy(update={"events": bad_hash}))

    with pytest.raises(StateTransitionError, match="tail"):
        RuntimeV2.verify_snapshot_integrity(valid.model_copy(update={"state": MissionState.BLOCKED}))

    duplicate_evidence = [*valid.evidence, valid.evidence[0].model_copy(deep=True)]
    with pytest.raises(EvidenceError, match="duplicate evidence"):
        RuntimeV2.verify_snapshot_integrity(valid.model_copy(update={"evidence": duplicate_evidence}))

    wrong_evidence = list(valid.evidence)
    wrong_evidence[0] = wrong_evidence[0].model_copy(update={"mission_id": "wrong-mission"})
    with pytest.raises(EvidenceError, match="identity"):
        RuntimeV2.verify_snapshot_integrity(valid.model_copy(update={"evidence": wrong_evidence}))

    missing_source = list(valid.evidence)
    promoted_index = next(
        index for index, item in enumerate(missing_source) if item.source_evidence_id is not None
    )
    missing_source[promoted_index] = missing_source[promoted_index].model_copy(
        update={"source_evidence_id": "missing-evidence-source"}
    )
    with pytest.raises(EvidenceError, match="source reference"):
        RuntimeV2.verify_snapshot_integrity(valid.model_copy(update={"evidence": missing_source}))

    with pytest.raises(StateTransitionError, match="Niedozwolony resumed state"):
        RuntimeV2._append_chained_event(
            list(valid.events),
            valid.context,
            MissionState.RESOLVING,
            "INVALID_AFTER_COMPLETION",
            {},
        )
