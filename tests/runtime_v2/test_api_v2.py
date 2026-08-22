from __future__ import annotations

import hashlib
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

import app.main as main_module
from app.main import (
    Base,
    RuntimeEvidenceV2,
    RuntimeExecutionEventV2,
    app,
    get_db,
    get_runtime_v2,
)
from app.runtime_v2.engine import RuntimeV2Error


@pytest.fixture
def db_v2() -> Session:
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
def client_v2(db_v2: Session):
    def override_db():
        yield db_v2

    get_runtime_v2.cache_clear()
    app.dependency_overrides[get_db] = override_db
    with TestClient(app) as client:
        yield client
    app.dependency_overrides.clear()
    get_runtime_v2.cache_clear()


@pytest.fixture
def headers_v2() -> dict[str, str]:
    return {"Authorization": "Bearer development-only-actions-key-change-me"}


@pytest.fixture
def runtime_payload() -> dict:
    return {
        "task": "Create a test strategy for the natural language resolver and DAG runtime",
        "goal": "Prove Runtime v2 vertical slice",
        "context": {
            "requirements": [
                "resolver abstains on no-skill intent",
                "runtime executes two ordered skills",
            ],
            "repository": "HazEOskA/osa-execution-force-skills",
            "branch": "feat/skill-runtime-v2",
            "commit_sha": "82b04c44224b7d24c7001527e32677c399add22b",
        },
    }


def test_api_v2_resolve_run_persist_get_and_auth(client_v2, headers_v2, runtime_payload, db_v2):
    assert client_v2.post("/api/v2/skills/resolve", json=runtime_payload).status_code == 401
    resolved = client_v2.post("/api/v2/skills/resolve", headers=headers_v2, json=runtime_payload)
    assert resolved.status_code == 200
    assert resolved.json()["selected_starting_skills"] == ["testing.strategy"]
    run = client_v2.post("/api/v2/missions/run", headers=headers_v2, json=runtime_payload)
    assert run.status_code == 201
    body = run.json()
    assert body["state"] == "COMPLETED"
    assert body["context"]["completed_skills"] == ["testing.strategy", "audit.anti-shortcut"]
    mission_id = body["context"]["mission_id"]
    fetched = client_v2.get(f"/api/v2/missions/{mission_id}", headers=headers_v2)
    assert fetched.status_code == 200
    events = fetched.json()["events"]
    # 4 GOD LAYER boot/control events + 9 lifecycle events + 2 policy audit records.
    assert len(events) == 15
    assert [item["event_type"] for item in events].count("TRANSITION_DECIDED") == 2
    fetched_evidence = fetched.json()["evidence"]
    assert [item["authority"] for item in fetched_evidence] == [
        "MECHANICALLY_VERIFIED",
        "MECHANICALLY_VERIFIED",
        "INDEPENDENTLY_VERIFIED",
    ]
    assert fetched_evidence[-1]["source_evidence_id"] == fetched_evidence[0]["evidence_id"]
    assert fetched_evidence[-1]["executor_identity"] == "osa-native:testing.strategy:v2"
    assert fetched_evidence[-1]["verifier_identity"] == "osa-native:audit.anti-shortcut:v2"
    assert len(db_v2.scalars(select(RuntimeExecutionEventV2)).all()) == 15
    persisted_evidence = db_v2.scalars(select(RuntimeEvidenceV2)).all()
    assert len(persisted_evidence) == 3
    assert persisted_evidence[-1].source_evidence_id == persisted_evidence[0].id
    assert client_v2.get(f"/api/v2/missions/{uuid4()}", headers=headers_v2).status_code == 404


def test_runtime_event_i_evidence_sa_append_only(client_v2, headers_v2, runtime_payload, db_v2):
    client_v2.post("/api/v2/missions/run", headers=headers_v2, json=runtime_payload).raise_for_status()
    event = db_v2.scalars(select(RuntimeExecutionEventV2)).first()
    assert event is not None
    event.state = "FAILED"
    with pytest.raises(RuntimeError, match="append-only"):
        db_v2.commit()
    db_v2.rollback()
    evidence = db_v2.scalars(select(RuntimeEvidenceV2)).first()
    assert evidence is not None
    db_v2.delete(evidence)
    with pytest.raises(RuntimeError, match="append-only"):
        db_v2.commit()
    db_v2.rollback()


def test_api_v2_permission_token_is_engine_verified(client_v2, headers_v2):
    operation_hash = hashlib.sha256(b"security-runtime-v2").hexdigest()
    base = {
        "task": "Run an appsec security review",
        "goal": "Verify security permission gate",
        "context": {
            "requirements": ["Inspect application trust boundaries"],
            "commit_sha": "82b04c44224b7d24c7001527e32677c399add22b",
        },
    }
    waiting = client_v2.post("/api/v2/missions/run", headers=headers_v2, json=base)
    assert waiting.json()["state"] == "WAITING_FOR_APPROVAL"
    binding = {
        "action": "skill.execute:security.application-defense",
        "environment": "development",
        "commit_sha": base["context"]["commit_sha"],
        "operation_hash": operation_hash,
        "actor_id": "osa",
    }
    token = client_v2.post("/api/v1/approvals", headers=headers_v2, json=binding).json()["token"]
    approved = client_v2.post(
        "/api/v2/missions/run",
        headers=headers_v2,
        json=base
        | {
            "approvals": [
                {
                    "token": token,
                    "skill_id": "security.application-defense",
                    "operation_hash": operation_hash,
                    "actor_id": "osa",
                }
            ]
        },
    )
    assert approved.status_code == 201
    # The point of this test is the approval gate, not what lies beyond it.
    # security.application-defense used to be LEGACY_DESCRIPTOR, so passing the
    # gate landed on EXECUTOR_MISSING; it is native now, so the gate hands off
    # to a real executor which asks for the repository it needs to inspect.
    # Either way the assertion that matters is the same: the engine-verified
    # token moved the mission past WAITING_FOR_APPROVAL.
    body = approved.json()
    assert body["state"] != "WAITING_FOR_APPROVAL"
    assert body["state"] == "WAITING_FOR_USER"
    event_types = [item["event_type"] for item in body["events"]]
    assert "PERMISSION_GATE" not in event_types[-1:]
    assert any(item.startswith("SKILL_") for item in event_types)


def test_api_v2_rejects_unknown_missing_commit_and_bad_approval(client_v2, headers_v2):
    base = {
        "task": "Run an appsec security review",
        "context": {"requirements": ["security"]},
        "approvals": [
            {
                "token": "bad.token",
                "skill_id": "missing.skill",
                "operation_hash": "f" * 64,
                "actor_id": "osa",
            }
        ],
    }
    assert client_v2.post("/api/v2/missions/run", headers=headers_v2, json=base).status_code == 400
    base["approvals"][0]["skill_id"] = "security.application-defense"
    assert client_v2.post("/api/v2/missions/run", headers=headers_v2, json=base).status_code == 400
    base["context"]["commit_sha"] = "abcdef1234567"
    assert client_v2.post("/api/v2/missions/run", headers=headers_v2, json=base).status_code == 403


def test_runtime_error_maps_to_500(client_v2, headers_v2, runtime_payload, monkeypatch):
    monkeypatch.setattr(
        main_module,
        "get_runtime_v2",
        lambda: (_ for _ in ()).throw(RuntimeV2Error("controlled")),
    )
    response = client_v2.post("/api/v2/skills/resolve", headers=headers_v2, json=runtime_payload)
    assert response.status_code == 500
    assert "Runtime v2 jest niepoprawny" in response.text


def test_rollback_execute_is_fail_closed_and_authorize_never_claims_execution(client_v2, headers_v2):
    mission = client_v2.post(
        "/api/v1/missions",
        headers=headers_v2,
        json={
            "title": "Rollback truth",
            "goal": "Do not fake execution",
            "skill_ids": ["sre.reliability-engineering"],
        },
    ).json()
    plan = client_v2.post(
        "/api/v1/rollbacks/plan",
        headers=headers_v2,
        json={
            "mission_id": mission["id"],
            "rollback_type": "APPLICATION",
            "target": "previous-release",
            "environment": "preview",
            "commit_sha": "abcdef1234567",
            "idempotency_key": "rollback-truth-v2",
        },
    ).json()
    operation_hash = hashlib.sha256(b"rollback-truth").hexdigest()
    binding = {
        "action": "rollback.execute",
        "environment": "preview",
        "commit_sha": "abcdef1234567",
        "operation_hash": operation_hash,
        "actor_id": "osa",
    }
    token = client_v2.post("/api/v1/approvals", headers=headers_v2, json=binding).json()["token"]
    payload = {
        "rollback_id": plan["id"],
        "approval_token": token,
        "operation_hash": operation_hash,
        "actor_id": "osa",
    }
    rejected = client_v2.post("/api/v1/rollbacks/execute", headers=headers_v2, json=payload)
    assert rejected.status_code == 409
    assert rejected.json()["detail"]["execution_performed"] is False
    authorized = client_v2.post("/api/v1/rollbacks/authorize", headers=headers_v2, json=payload)
    assert authorized.status_code == 200
    assert authorized.json() == {
        "id": plan["id"],
        "status": "AUTHORIZED",
        "duplicate": False,
        "execution_performed": False,
        "verification_status": "NOT_VERIFIED",
    }
    duplicate = client_v2.post("/api/v1/rollbacks/authorize", headers=headers_v2, json=payload)
    assert duplicate.json()["duplicate"] is True
