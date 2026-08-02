import hashlib
from collections.abc import Generator
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.exc import StatementError
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.main import (
    ApprovalIn,
    ApprovalUse,
    Base,
    Evidence,
    Mission,
    PermissionIn,
    RegistryError,
    RollbackPlan,
    RollbackRun,
    app,
    compile_registry,
    consume_approval,
    get_db,
    issue_approval,
    resolve_permission,
)


@pytest.fixture
def db() -> Generator[Session, None, None]:
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine, expire_on_commit=False)()
    try:
        yield session
    finally:
        session.close()
        Base.metadata.drop_all(engine)


@pytest.fixture
def client(db: Session) -> Generator[TestClient, None, None]:
    def override_db():
        yield db

    app.dependency_overrides[get_db] = override_db
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()


@pytest.fixture
def headers() -> dict[str, str]:
    return {"Authorization": "Bearer development-only-actions-key-change-me"}


def test_health_auth_registry_and_permissions(client, headers, tmp_path):
    assert client.get("/health").status_code == 200
    assert client.get("/api/v1/dashboard").status_code == 401

    registry = compile_registry(Path("registry"))
    assert registry.tools["database.migrate"]["permission"] == "RED"

    decision = resolve_permission(
        PermissionIn(
            skill="GREEN",
            tool="RED",
            environment="GREEN",
            action="GREEN",
            data_sensitivity="GREEN",
        )
    )
    assert decision["effective_permission"] == "RED"
    assert decision["allowed"] is False

    black = resolve_permission(
        PermissionIn(
            skill="GREEN",
            tool="GREEN",
            environment="BLACK",
            action="GREEN",
            data_sensitivity="GREEN",
        )
    )
    assert black["effective_permission"] == "BLACK"
    assert black["allowed"] is False

    (tmp_path / "tools.registry.yaml").write_text(
        "tools:\n  - id: known.tool\n    permission: GREEN\n",
        encoding="utf-8",
    )
    (tmp_path / "skills.registry.yaml").write_text(
        "skills:\n  - id: broken.skill\n    permission: GREEN\n    tools: [missing.tool]\n",
        encoding="utf-8",
    )
    with pytest.raises(RegistryError, match="Nieznane ID narzędzi"):
        compile_registry(tmp_path)

    assert client.get("/api/v1/registry/report", headers=headers).status_code == 200


def test_mission_evidence_scorecard_and_append_only(client, db, headers):
    mission = client.post(
        "/api/v1/missions",
        headers=headers,
        json={
            "title": "Verified backend",
            "goal": "Ship reproducible proof",
            "skill_ids": ["backend.platform-engineering"],
        },
    )
    assert mission.status_code == 201

    body = {
        "mission_id": mission.json()["id"],
        "skill_ids": ["backend.platform-engineering"],
        "evidence_type": "test",
        "source": "pytest",
        "result": "PASS",
        "demonstrated_level": 3,
        "verification_status": "VERIFIED",
        "commit_sha": "abcdef1234567",
        "command": "python -m pytest -q",
        "cwd": "/repo",
        "exit_code": 0,
        "stdout": "all passed",
        "trace_id": str(uuid4()),
        "execution_id": str(uuid4()),
        "actor_id": "osa",
    }
    created = client.post("/api/v1/evidence", headers=headers, json=body)
    assert created.status_code == 201

    card = client.get("/api/v1/scorecard", headers=headers).json()
    backend = next(item for item in card["domains"] if item["id"] == "backend_engineering")
    assert backend["score"] == 3

    evidence = db.get(Evidence, created.json()["id"])
    evidence.stdout = "mutated"
    with pytest.raises((RuntimeError, StatementError)):
        db.commit()
    db.rollback()


def test_approval_replay_and_rollback_idempotency(client, db, headers):
    operation_hash = hashlib.sha256(b"rollback:mission").hexdigest()
    approval = ApprovalIn(
        action="rollback.execute",
        environment="production",
        commit_sha="abcdef1234567",
        operation_hash=operation_hash,
        actor_id="osa",
    )
    token = issue_approval(db, approval)
    use = ApprovalUse(token=token, **approval.model_dump(exclude={"ttl_seconds"}))
    consume_approval(db, use)
    with pytest.raises(ValueError, match="replay"):
        consume_approval(db, use)

    mission = Mission(title="Deploy", goal="Safe release", skill_ids=["release.production"])
    db.add(mission)
    db.commit()

    plan = RollbackPlan(
        mission_id=mission.id,
        rollback_type="TRAFFIC_SWITCH",
        target="previous",
        environment="production",
        commit_sha="abcdef1234567",
        idempotency_key="rollback-0001",
    )
    first = client.post("/api/v1/rollbacks/plan", headers=headers, json=plan.model_dump())
    second = client.post("/api/v1/rollbacks/plan", headers=headers, json=plan.model_dump())
    assert first.status_code == 201
    assert second.json()["duplicate"] is True

    rollback_hash = hashlib.sha256(first.json()["id"].encode()).hexdigest()
    rollback_approval = ApprovalIn(
        action="rollback.execute",
        environment="production",
        commit_sha="abcdef1234567",
        operation_hash=rollback_hash,
        actor_id="osa",
    )
    rollback_token = issue_approval(db, rollback_approval)
    run = RollbackRun(
        rollback_id=first.json()["id"],
        approval_token=rollback_token,
        operation_hash=rollback_hash,
        actor_id="osa",
    )
    completed = client.post("/api/v1/rollbacks/execute", headers=headers, json=run.model_dump())
    repeated = client.post("/api/v1/rollbacks/execute", headers=headers, json=run.model_dump())
    assert completed.status_code == 200
    assert completed.json()["status"] == "COMPLETED"
    assert repeated.json()["duplicate"] is True
