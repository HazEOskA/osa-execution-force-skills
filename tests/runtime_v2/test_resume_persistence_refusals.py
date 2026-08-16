"""The last refusals on the resume path: persisted state that no longer holds.

These are the cases where the request itself is well formed but the state it
depends on has moved, been tampered with, or was never there: an approval row
that disagrees with the token signed for it, a waiting state that does not
match the input kind, a persisted event chain whose hashes no longer verify, a
lease whose request row vanished, and a finalize that loses to another worker.
Each must be a refusal, because each alternative is a mission advanced on a
premise nobody verified.
"""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select, update
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

import app.main as main_module
from app.main import (
    Approval,
    ApprovalUse,
    Base,
    RuntimeExecutionEventV2,
    RuntimeMissionV2,
    RuntimeResumeLease,
    RuntimeResumeRequestV2,
    _renew_runtime_resume_lease,
    app,
    consume_approval,
    get_db,
    get_runtime_v2,
    polskie_openapi,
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


def _resume(client: TestClient, mission_id: str, payload: dict, *, worker: str = "worker-a"):
    return client.post(
        f"/api/v2/missions/{mission_id}/resume",
        headers={**HEADERS, "X-OSA-Worker-ID": worker},
        json=payload,
    )


def _user_payload(waiting: dict, *, key: str = "persistence-000001") -> dict:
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


# --- approval binding --------------------------------------------------------


def test_an_approval_row_that_disagrees_with_its_signed_token_is_refused(
    resume_client: TestClient, resume_db: Session
):
    """The token is signed and intact, but the stored record it points at was
    changed underneath it. Trusting either half alone would be the bug."""
    issued = resume_client.post(
        "/api/v1/approvals",
        headers=HEADERS,
        json={
            "action": "skill.execute:git.source-of-truth",
            "environment": "development",
            "commit_sha": "a" * 40,
            "operation_hash": "f" * 64,
            "actor_id": "osa",
        },
    )
    assert issued.status_code == 200, issued.text
    token = issued.json()["token"]

    record = resume_db.scalars(select(Approval)).first()
    assert record is not None
    record.environment = "production"
    resume_db.commit()

    with pytest.raises(ValueError, match="nie zgadza się z podpisanym bindingiem"):
        consume_approval(
            resume_db,
            ApprovalUse(
                token=token,
                action="skill.execute:git.source-of-truth",
                environment="development",
                commit_sha="a" * 40,
                operation_hash="f" * 64,
                actor_id="osa",
            ),
        )


# --- waiting-state / snapshot integrity -------------------------------------


def test_a_host_action_result_cannot_resume_a_mission_waiting_for_a_user(
    resume_client: TestClient,
):
    waiting = _waiting(resume_client)
    payload = {
        "expected_mission_version": waiting["mission_version"],
        "expected_execution_id": waiting["context"]["execution_id"],
        "idempotency_key": "wrong-wait-000001",
        "host_action_result": {
            "action_id": "action-1",
            "status": "SUCCEEDED",
            "changed_files": ["app/main.py"],
            "commands_run": ["pytest -q"],
            "host_identity": "claude-code:test",
            "attempt": 1,
        },
    }
    response = _resume(resume_client, waiting["context"]["mission_id"], payload)
    assert response.status_code == 409
    assert response.json()["detail"] == "Wrong waiting state for host action result"


def test_a_persisted_event_chain_that_no_longer_verifies_is_refused(
    resume_client: TestClient, resume_db: Session
):
    waiting = _waiting(resume_client)
    mission_id = waiting["context"]["mission_id"]
    # Tamper with an event the chain still points at: rewriting only the tail
    # would leave every previous_hash link intact.
    tampered = resume_db.scalars(
        select(RuntimeExecutionEventV2)
        .where(RuntimeExecutionEventV2.mission_id == mission_id)
        .order_by(RuntimeExecutionEventV2.sequence.asc())
    ).first()
    assert tampered is not None
    resume_db.execute(
        update(RuntimeExecutionEventV2)
        .where(RuntimeExecutionEventV2.id == tampered.id)
        .values(event_hash="0" * 64)
        .execution_options(synchronize_session=False)
    )
    resume_db.commit()
    # expire_on_commit is off for this session, so the identity map would keep
    # serving the pre-tamper row to the loader.
    resume_db.expire_all()

    response = _resume(resume_client, mission_id, _user_payload(waiting))
    assert response.status_code == 409
    assert "Persisted snapshot is invalid" in response.json()["detail"]


# --- approval resume against a catalogue that moved --------------------------


def _waiting_for_approval(client: TestClient, tmp_repo) -> dict:
    response = client.post(
        "/api/v2/missions/run",
        headers=HEADERS,
        json={
            "task": "Confirm exact repository branch and HEAD with a read-only source preflight",
            "goal": "Bind execution to the real Git source of truth",
            "context": {
                "requirements": ["record the exact source snapshot"],
                "repository": str(tmp_repo[0]),
                "branch": tmp_repo[1],
                "commit_sha": tmp_repo[2],
            },
        },
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["state"] == "WAITING_FOR_APPROVAL"
    return body


@pytest.fixture
def git_fixture(tmp_path):
    import subprocess

    repository = tmp_path / "approval-fixture"
    repository.mkdir()
    subprocess.run(
        ["git", "init", "--initial-branch", "approval-fixture"],
        cwd=repository,
        check=True,
        capture_output=True,
        text=True,
    )
    (repository / "tracked.txt").write_text("fixture\n", encoding="utf-8")
    subprocess.run(["git", "add", "-A"], cwd=repository, check=True)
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
    return repository, "approval-fixture", commit_sha


def _approval_payload(waiting: dict, token: str, operation_hash: str, key: str) -> dict:
    return {
        "expected_mission_version": waiting["mission_version"],
        "expected_execution_id": waiting["context"]["execution_id"],
        "idempotency_key": key,
        "approval": {
            "token": token,
            "skill_id": "git.source-of-truth",
            "operation_hash": operation_hash,
            "actor_id": "osa",
        },
    }


def _issue(client: TestClient, commit_sha: str) -> tuple[str, str]:
    operation_hash = hashlib.sha256(b"git-source:osa").hexdigest()
    issued = client.post(
        "/api/v1/approvals",
        headers=HEADERS,
        json={
            "action": "skill.execute:git.source-of-truth",
            "environment": "development",
            "commit_sha": commit_sha,
            "operation_hash": operation_hash,
            "actor_id": "osa",
        },
    )
    assert issued.status_code == 200, issued.text
    return issued.json()["token"], operation_hash


def test_an_approval_for_a_skill_the_catalogue_no_longer_declares_is_refused(
    resume_client: TestClient, git_fixture
):
    waiting = _waiting_for_approval(resume_client, git_fixture)
    token, operation_hash = _issue(resume_client, git_fixture[2])
    runtime = get_runtime_v2()
    removed = runtime.catalog.contracts.pop("git.source-of-truth")
    try:
        response = _resume(
            resume_client,
            waiting["context"]["mission_id"],
            _approval_payload(waiting, token, operation_hash, "catalogue-gone-01"),
        )
    finally:
        runtime.catalog.contracts["git.source-of-truth"] = removed
    assert response.status_code == 409
    assert response.json()["detail"] == "Waiting skill is absent from Runtime catalog"


def test_an_approval_resume_without_a_commit_sha_is_refused(
    resume_client: TestClient, resume_db: Session, git_fixture
):
    """An approval is bound to a commit. A mission that cannot state which
    commit it is on cannot consume one."""
    waiting = _waiting_for_approval(resume_client, git_fixture)
    mission_id = waiting["context"]["mission_id"]
    token, operation_hash = _issue(resume_client, git_fixture[2])
    item = resume_db.get(RuntimeMissionV2, mission_id)
    snapshot = dict(item.context)
    snapshot["commit_sha"] = None
    item.context = snapshot
    resume_db.commit()

    response = _resume(
        resume_client,
        mission_id,
        _approval_payload(waiting, token, operation_hash, "no-commit-sha-01"),
    )
    assert response.status_code == 400
    assert response.json()["detail"] == "Runtime approval wymaga commit_sha"


# --- lease renewal without a request row -------------------------------------


def test_a_renewal_whose_request_row_vanished_is_refused(resume_client: TestClient, resume_db: Session):
    waiting = _waiting(resume_client)
    mission_id = waiting["context"]["mission_id"]
    assert _resume(resume_client, mission_id, _user_payload(waiting)).status_code == 200

    now = datetime.now(UTC)
    resume_db.execute(
        update(RuntimeMissionV2)
        .where(RuntimeMissionV2.id == mission_id)
        .values(
            state="RESUMING",
            active_resume_request_id="request-that-does-not-exist",
            resume_lease_id="lease-x",
            resume_lease_owner="osa:worker-a",
            resume_lease_generation=9,
            resume_lease_expires_at=now + timedelta(seconds=60),
        )
        .execution_options(synchronize_session=False)
    )
    resume_db.commit()
    resume_db.expire_all()
    item = resume_db.get(RuntimeMissionV2, mission_id)
    lease = RuntimeResumeLease(
        request_id="request-that-does-not-exist",
        lease_id="lease-x",
        owner="osa:worker-a",
        generation=9,
        acquired_at=now,
        expires_at=now + timedelta(seconds=60),
    )
    with pytest.raises(StateTransitionError, match="request disappeared during renewal"):
        _renew_runtime_resume_lease(resume_db, item, lease, lease_seconds=30)


# --- concurrent idempotency claim -------------------------------------------


def test_a_lost_idempotency_insert_is_reported_as_a_conflict(
    resume_client: TestClient, resume_db: Session, monkeypatch
):
    """Two workers submit the same idempotency key at once; the loser must get
    a 409 rather than a second execution."""
    from sqlalchemy.exc import IntegrityError

    waiting = _waiting(resume_client)
    mission_id = waiting["context"]["mission_id"]
    original = main_module._acquire_runtime_resume_lease

    def _integrity(db, item, resume_record, prepared, owner, *, lease_seconds):
        raise IntegrityError("duplicate idempotency key", None, Exception("unique constraint"))

    monkeypatch.setattr(main_module, "_acquire_runtime_resume_lease", _integrity)
    response = _resume(resume_client, mission_id, _user_payload(waiting))
    assert response.status_code == 409
    assert response.json()["detail"] == "Concurrent idempotency claim lost"
    monkeypatch.setattr(main_module, "_acquire_runtime_resume_lease", original)


def test_a_finalize_that_loses_to_another_worker_is_rejected_as_stale(
    resume_client: TestClient, resume_db: Session, monkeypatch
):
    from sqlalchemy.exc import IntegrityError

    waiting = _waiting(resume_client)
    mission_id = waiting["context"]["mission_id"]

    def _lose(*args, **kwargs):
        raise IntegrityError("stale finalize", None, Exception("lost the row"))

    monkeypatch.setattr(main_module, "_persist_runtime_resume_result", _lose)
    response = _resume(resume_client, mission_id, _user_payload(waiting))
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "STALE_RESUME_WORKER_REJECTED"


# --- OpenAPI translation -----------------------------------------------------


def test_a_path_item_entry_that_is_not_an_operation_is_skipped(monkeypatch):
    """OpenAPI path items may carry non-operation members (a shared
    `parameters` list, a `summary`). Translating responses must step over
    them instead of crashing the schema endpoint."""
    schema = {
        "openapi": "3.1.0",
        "paths": {
            "/api/v1/example": {
                "summary": "not an operation",
                "parameters": [{"name": "x", "in": "query"}],
                "get": {"responses": {"200": {"description": "Successful Response"}}},
            }
        },
    }
    monkeypatch.setattr(main_module, "get_openapi", lambda **kwargs: schema)
    app.openapi_schema = None
    try:
        translated = polskie_openapi()
    finally:
        app.openapi_schema = None
    operation = translated["paths"]["/api/v1/example"]["get"]
    assert operation["responses"]["200"]["description"] == "Odpowiedź poprawna"
    assert translated["paths"]["/api/v1/example"]["summary"] == "not an operation"
    assert json.dumps(translated)


def test_a_recovered_approval_whose_persisted_record_changed_is_refused(
    resume_client: TestClient, resume_db: Session, git_fixture
):
    """Recovery re-derives the approval grant from the persisted record rather
    than from the request that is being retried. If that record no longer
    matches the binding the caller presents, the retry must be refused -- a
    crashed worker must not be a way to launder an approval."""
    from app.main import (
        ResumeMissionV2In,
        _acquire_runtime_resume_lease,
        _load_runtime_snapshot,
    )
    from app.runtime_v2.contracts import (
        ApprovalGrant,
        MissionResumeCommand,
        Permission,
        ResumeInputKind,
    )

    waiting = _waiting_for_approval(resume_client, git_fixture)
    mission_id = waiting["context"]["mission_id"]
    token, operation_hash = _issue(resume_client, git_fixture[2])
    payload = _approval_payload(waiting, token, operation_hash, "recovered-approval-01")

    consumed = consume_approval(
        resume_db,
        ApprovalUse(
            token=token,
            action="skill.execute:git.source-of-truth",
            environment="development",
            commit_sha=git_fixture[2],
            operation_hash=operation_hash,
            actor_id="osa",
        ),
        commit=False,
    )
    resume_db.flush()

    item = resume_db.get(RuntimeMissionV2, mission_id)
    snapshot = _load_runtime_snapshot(resume_db, item)
    runtime = get_runtime_v2()
    command = MissionResumeCommand(
        kind=ResumeInputKind.APPROVAL,
        expected_mission_version=payload["expected_mission_version"],
        expected_execution_id=payload["expected_execution_id"],
        idempotency_key=payload["idempotency_key"],
        approval=ApprovalGrant(
            approval_id=consumed.id,
            skill_id="git.source-of-truth",
            permission=Permission.YELLOW,
            operation_hash=operation_hash,
            verified_by_engine=True,
            actor_id="osa",
        ),
    )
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
        kind="APPROVAL",
        actor_id="osa",
        status="IN_PROGRESS",
        approval_id=consumed.id,
    )
    resume_db.add(record)
    resume_db.flush()
    _acquire_runtime_resume_lease(resume_db, item, record, prepared, "osa:worker-a", lease_seconds=30)
    item.resume_lease_expires_at = datetime.now(UTC) - timedelta(seconds=120)
    resume_db.commit()

    # Someone rewrites the stored approval between the crash and the retry.
    stored = resume_db.get(Approval, consumed.id)
    stored.operation_hash = "b" * 64
    resume_db.commit()
    resume_db.expire_all()

    response = _resume(resume_client, mission_id, payload, worker="worker-b")
    assert response.status_code == 403
    assert response.json()["detail"] == "Persisted approval binding is invalid"
