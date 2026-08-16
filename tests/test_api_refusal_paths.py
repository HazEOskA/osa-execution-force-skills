"""HTTP refusals the API must answer instead of acting.

These are the surfaces an outside caller can reach directly: a resume with a
worker identity that does not parse, a mission or rollback that does not
exist, an approval token whose stored record disagrees with the binding it
was signed for. Each must be a 4xx with the mission untouched, never a
best-effort partial action.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.main import Base, app, get_db

HEADERS = {"Authorization": "Bearer development-only-actions-key-change-me"}


@pytest.fixture
def db() -> Session:
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine, expire_on_commit=False)()
    yield session
    session.close()
    Base.metadata.drop_all(engine)


@pytest.fixture
def client(db: Session):
    def override_db():
        yield db

    app.dependency_overrides[get_db] = override_db
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()


def _resume_payload() -> dict:
    return {
        "kind": "USER_RESPONSE",
        "expected_mission_version": 1,
        "expected_execution_id": "execution-1234",
        "idempotency_key": "idempotency-1234",
        "user_response": {"actor_id": "operator-1", "answers": {"q": "v"}},
    }


@pytest.mark.parametrize("worker_id", ["not a worker id", "-leading-dash", "x" * 200, "worker#hash"])
def test_a_worker_identity_that_does_not_parse_is_rejected(client: TestClient, worker_id: str):
    response = client.post(
        "/api/v2/missions/any-mission/resume",
        headers={**HEADERS, "X-OSA-Worker-ID": worker_id},
        json=_resume_payload(),
    )
    assert response.status_code == 400
    assert response.json()["detail"] == "Invalid X-OSA-Worker-ID"


def test_resuming_a_mission_that_does_not_exist_is_a_404(client: TestClient):
    response = client.post(
        "/api/v2/missions/definitely-missing/resume",
        headers={**HEADERS, "X-OSA-Worker-ID": "worker-1"},
        json=_resume_payload(),
    )
    assert response.status_code == 404


def test_authorizing_a_rollback_that_does_not_exist_is_a_404(client: TestClient):
    response = client.post(
        "/api/v1/rollbacks/authorize",
        headers=HEADERS,
        json={
            "rollback_id": "missing-rollback",
            "approval_token": "irrelevant",
            "operation_hash": "f" * 64,
            "actor_id": "operator-1",
        },
    )
    assert response.status_code == 404


def test_authorizing_a_rollback_with_an_unusable_approval_is_a_403(client: TestClient):
    mission = client.post(
        "/api/v1/missions",
        headers=HEADERS,
        json={
            "title": "Rollback odmowy",
            "goal": "Potwierdź odmowę autoryzacji rollbacku bez ważnego approval.",
            "skill_ids": ["backend.platform-engineering"],
            "difficulty": 3,
            "done_criteria": ["Autoryzacja jest odrzucona"],
            "evidence_required": ["command"],
        },
    )
    assert mission.status_code in (200, 201), mission.text
    planned = client.post(
        "/api/v1/rollbacks/plan",
        headers=HEADERS,
        json={
            "mission_id": mission.json()["id"],
            "rollback_type": "APPLICATION",
            "target": "osa-api",
            "environment": "development",
            "commit_sha": "a" * 40,
            "idempotency_key": "rollback-idempotency-1",
        },
    )
    assert planned.status_code in (200, 201), planned.text
    response = client.post(
        "/api/v1/rollbacks/authorize",
        headers=HEADERS,
        json={
            "rollback_id": planned.json()["id"],
            "approval_token": "not-a-valid-token",
            "operation_hash": "f" * 64,
            "actor_id": "operator-1",
        },
    )
    assert response.status_code == 403


def test_the_openapi_schema_is_translated_and_cached(client: TestClient):
    app.openapi_schema = None
    schema = app.openapi()
    descriptions = {
        response.get("description")
        for path in schema["paths"].values()
        for operation in path.values()
        if isinstance(operation, dict)
        for response in operation.get("responses", {}).values()
    }
    assert "Odpowiedź poprawna" in descriptions
    assert "Successful Response" not in descriptions
    assert app.openapi() is schema
