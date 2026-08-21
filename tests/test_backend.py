import hashlib
import zipfile
from collections.abc import Generator
from io import BytesIO
from pathlib import Path
from uuid import uuid4

import pytest
import yaml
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
    with pytest.raises(ValueError, match="ponowne użycie"):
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
    rejected = client.post("/api/v1/rollbacks/execute", headers=headers, json=run.model_dump())
    assert rejected.status_code == 409
    assert rejected.json()["detail"]["execution_performed"] is False
    completed = client.post("/api/v1/rollbacks/authorize", headers=headers, json=run.model_dump())
    repeated = client.post("/api/v1/rollbacks/authorize", headers=headers, json=run.model_dump())
    assert completed.status_code == 200
    assert completed.json()["status"] == "AUTHORIZED"
    assert completed.json()["execution_performed"] is False
    assert completed.json()["verification_status"] == "NOT_VERIFIED"
    assert repeated.json()["duplicate"] is True


# The exact tool catalogue the API is expected to serve, in the order
# /api/v1/tools returns it (sorted by id). Pinned deliberately: a bare count
# assertion passes whenever one tool is added and another removed, and it says
# nothing about *which* tools exist. Updating this tuple is meant to be a
# conscious act that accompanies a registry change, not a number bumped to
# make CI green.
EXPECTED_TOOL_IDS = (
    "database.migrate",
    "deploy.preview",
    "deploy.production",
    "evidence.append",
    "git.diff",
    "git.status",
    "health.check",
    "metrics.read",
    "repository.clone_public",
    "repository.patch_apply",
    "repository.write",
    "rollback.execute",
    "shell.run",
    "tests.run",
)


def _registry_tools_from_source() -> list[dict[str, str]]:
    """Tool catalogue read straight from the registry source file.

    Deliberately not the compiled registry the API itself serves: comparing the
    endpoint against its own in-memory source would be close to tautological.
    Reading the YAML independently is what makes the comparison a real
    drift check between the declared catalogue and what callers receive.
    """
    payload = yaml.safe_load(Path("registry/tools.registry.yaml").read_text(encoding="utf-8"))
    return sorted(payload["tools"], key=lambda tool: tool["id"])


def test_auth_catalog_manifest_versions_and_tools(client, headers):
    assert client.get("/api/v1/auth/status").status_code == 401
    auth = client.get("/api/v1/auth/status", headers=headers)
    assert auth.status_code == 200
    assert auth.json() == {
        "uwierzytelniony": True,
        "aktor": "osa",
        "metoda": "Bearer API key",
    }

    response = client.get("/api/v1/skills", headers=headers)
    assert response.status_code == 200
    assert len(response.json()) == 27
    assert all("katalog" not in skill for skill in response.json())

    skill_id = "backend.platform-engineering"
    details = client.get(f"/api/v1/skills/{skill_id}", headers=headers)
    manifest = client.get(f"/api/v1/skills/{skill_id}/manifest", headers=headers)
    versions = client.get(f"/api/v1/skills/{skill_id}/versions", headers=headers)
    tools = client.get("/api/v1/tools", headers=headers)
    assert details.status_code == 200
    assert details.json()["id"] == skill_id
    assert manifest.json()["schema_version"] == "1.0"
    assert versions.json()["wersje"][0]["wersja"] == "1.1.0"
    served = tools.json()
    # 1. The catalogue is exactly the expected one -- not merely the right size.
    assert [tool["id"] for tool in served] == list(EXPECTED_TOOL_IDS)
    # 2. No drift between the registry source and what the API hands out:
    #    ids, permission tiers and descriptions must all agree, so a tool whose
    #    tier is widened in the registry cannot reach callers unnoticed.
    declared = _registry_tools_from_source()
    assert [tool["id"] for tool in served] == [tool["id"] for tool in declared]
    assert [tool["permission"] for tool in served] == [tool["permission"] for tool in declared]
    assert [tool["description"] for tool in served] == [tool["description"] for tool in declared]
    assert all(set(tool) == {"id", "permission", "description"} for tool in served)


def test_download_checksum_missing_skill_and_traversal(client, headers):
    skill_id = "backend.platform-engineering"
    response = client.get(f"/api/v1/skills/{skill_id}/download", headers=headers)
    checksum = client.get(f"/api/v1/skills/{skill_id}/checksum", headers=headers)
    assert response.status_code == 200
    assert response.headers["content-type"] == "application/zip"
    assert response.headers["x-package-sha256"] == hashlib.sha256(response.content).hexdigest()
    assert checksum.json()["sha256_archiwum"] == response.headers["x-package-sha256"]
    with zipfile.ZipFile(BytesIO(response.content)) as archive:
        # backend.platform-engineering is native as of this migration, so its
        # package now also carries contract.v2.yaml alongside SKILL.md/manifest.
        assert archive.namelist() == ["SKILL.md", "contract.v2.yaml", "manifest.yaml"]

    assert client.get("/api/v1/skills/brak.skill/download", headers=headers).status_code == 404
    traversal = client.get("/api/v1/skills/%2e%2e%2fsekret/download", headers=headers)
    assert traversal.status_code in {404, 422}
    assert "/workspace/" not in traversal.text


def test_install_plan_verify_and_updates(client, headers):
    skill_id = "backend.platform-engineering"
    details = client.get(f"/api/v1/skills/{skill_id}", headers=headers).json()
    plan = client.post(
        "/api/v1/install/plan",
        headers=headers,
        json={"skill_id": skill_id, "runtime": "codex"},
    )
    assert plan.status_code == 200
    assert plan.json()["wynik"] == "PASS"
    assert plan.json()["wymaga_approval"] is False
    assert plan.json()["operacje"][-1]["skill_id"] == skill_id

    verification = {
        "skill_id": skill_id,
        "runtime": "codex",
        "wersja": details["wersja"],
        "checksum_pakietu": details["checksum_pakietu"],
    }
    valid = client.post("/api/v1/install/verify", headers=headers, json=verification)
    invalid = client.post(
        "/api/v1/install/verify",
        headers=headers,
        json=verification | {"checksum_pakietu": "f" * 64},
    )
    assert valid.json()["zgodna"] is True
    assert invalid.json()["zgodna"] is False
    assert invalid.json()["powody"] == ["checksum_niezgodny"]

    updates = client.get("/api/v1/updates", headers=headers)
    current = client.get(
        "/api/v1/updates",
        headers=headers,
        params={"skill_id": skill_id, "zainstalowana_wersja": "1.1.0", "runtime": "codex"},
    )
    outdated = client.get(
        "/api/v1/updates",
        headers=headers,
        params={"skill_id": skill_id, "zainstalowana_wersja": "0.9.0"},
    )
    assert updates.json()["liczba"] == 27
    assert current.json()["aktualizacja_dostepna"] is False
    assert outdated.json()["aktualizacja_dostepna"] is True


def test_panel_operational_reads_and_weekly_report(client, headers):
    panel = client.get("/panel")
    script = client.get("/assets/panel.js")
    styles = client.get("/assets/panel.css")
    assert panel.status_code == script.status_code == styles.status_code == 200
    assert "Panel operatora" in panel.text
    assert "Przegląd systemu" in script.text
    assert "Raport tygodniowy" in script.text

    approval_hash = hashlib.sha256(b"panel-approval").hexdigest()
    approval = client.post(
        "/api/v1/approvals",
        headers=headers,
        json={
            "action": "release.preview",
            "environment": "preview",
            "commit_sha": "abcdef1234567",
            "operation_hash": approval_hash,
            "actor_id": "osa",
        },
    )
    assert approval.status_code == 200
    approvals = client.get("/api/v1/approvals", headers=headers)
    assert approvals.status_code == 200
    assert approvals.json()[0]["status"] == "AKTYWNY"
    assert "operation_hash" not in approvals.json()[0]

    mission = client.post(
        "/api/v1/missions",
        headers=headers,
        json={
            "title": "Walidacja panelu",
            "goal": "Potwierdź dane operacyjne",
            "skill_ids": ["frontend.system-engineering"],
        },
    )
    plan = client.post(
        "/api/v1/rollbacks/plan",
        headers=headers,
        json={
            "mission_id": mission.json()["id"],
            "rollback_type": "APPLICATION",
            "target": "poprzednia-wersja",
            "environment": "preview",
            "commit_sha": "abcdef1234567",
            "idempotency_key": "panel-rollback-0001",
        },
    )
    assert plan.status_code == 201
    rollbacks = client.get("/api/v1/rollbacks", headers=headers)
    assert rollbacks.status_code == 200
    assert "target" not in rollbacks.json()[0]

    security = client.get("/api/v1/security/status", headers=headers)
    weekly = client.get("/api/v1/weekly-report", headers=headers)
    assert security.status_code == weekly.status_code == 200
    assert all(security.json()["kontrole"].values())
    assert "actions_api_key" not in security.text
    assert weekly.json()["misje"] >= 1
    assert weekly.json()["scorecard"]["max_points"] == 80


def test_the_shared_rate_limit_window_can_be_exhausted(client, headers):
    """Zużywa okno współdzielonego limitera aż do odmowy.

    Limiter `SecurityMiddleware` w `app.main.app` jest procesowy: jedno okno
    obsługuje wszystkie testy uderzające w tę aplikację. Ten test świadomie je
    wyczerpuje, żeby następny mógł udowodnić, że zużycie nie przecieka dalej.
    """
    for _ in range(300):
        if client.get("/api/v1/skills", headers=headers).status_code == 429:
            break
    else:
        pytest.fail("Współdzielony limiter nigdy nie odmówił -- ten test nie bada tego, co deklaruje")


def test_an_exhausted_window_does_not_leak_into_the_next_test(client, headers):
    """Regresja izolacji limitera między testami.

    Poprzedni test zostawia okno wyczerpane. Bez autouse fixture z
    `tests/conftest.py` ten test dostaje 429 zamiast 200 -- dokładnie ten
    objaw wywracał krok acceptance w CI, mimo że krok z coverage przechodził.
    """
    assert client.get("/api/v1/skills", headers=headers).status_code == 200
