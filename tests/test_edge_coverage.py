from __future__ import annotations

import base64
import hashlib
import json
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

import app.main as main_module
from app.adapters import BladAdaptera, GenericFilesystemAdapter, domyslny_katalog, utworz_adapter
from app.distribution import (
    BladDystrybucji,
    PlanInstalacjiIn,
    WeryfikacjaInstalacjiIn,
    plan_instalacji,
    sprawdz_aktualizacje,
    zweryfikuj_instalacje,
)
from app.main import Approval, ApprovalIn, ApprovalUse, Base, app, get_db
from app.registry_compiler import PakietSkilla, Registry, RegistryError, compile_registry


@pytest.fixture
def db() -> Session:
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
def client(db: Session):
    def override_db():
        yield db

    app.dependency_overrides[get_db] = override_db
    # The production limiter is intentionally process-global.  Give every
    # fixture instance its own synthetic client identity so requests from
    # unrelated tests cannot consume this test's rate-limit budget.
    with TestClient(app, client=(f"edge-coverage-{uuid4()}", 50000)) as test_client:
        yield test_client
    app.dependency_overrides.clear()


@pytest.fixture
def headers() -> dict[str, str]:
    return {"Authorization": "Bearer development-only-actions-key-change-me"}


def zmien_pakiet(registry: Registry, skill_id: str, **changes) -> Registry:
    current = registry.pakiety[skill_id]
    package = PakietSkilla(
        katalog=current.katalog,
        manifest=current.manifest.model_copy(update=changes),
        checksum=current.checksum,
    )
    packages = dict(registry.pakiety)
    packages[skill_id] = package
    return replace(registry, pakiety=packages)


def test_modele_dystrybucji_odrzucaja_niepoprawne_dane():
    with pytest.raises(ValidationError, match="identyfikator"):
        PlanInstalacjiIn(skill_id="../atak", runtime="codex")
    with pytest.raises(ValidationError, match="SemVer"):
        PlanInstalacjiIn(skill_id="test.skill", runtime="codex", wersja="nieważna")
    with pytest.raises(ValidationError, match="identyfikator"):
        WeryfikacjaInstalacjiIn(
            skill_id="../atak", runtime="codex", wersja="1.0.0", checksum_pakietu="f" * 64
        )
    with pytest.raises(ValidationError, match="SemVer"):
        WeryfikacjaInstalacjiIn(
            skill_id="test.skill", runtime="codex", wersja="zła", checksum_pakietu="f" * 64
        )
    with pytest.raises(ValidationError, match="SHA-256"):
        WeryfikacjaInstalacjiIn(
            skill_id="test.skill", runtime="codex", wersja="1.0.0", checksum_pakietu="g" * 64
        )


def test_plan_instalacji_obsluguje_wersje_runtime_zaleznosci_i_black():
    registry = compile_registry()
    target_id = "backend.platform-engineering"
    dependency_id = "testing.strategy"

    with pytest.raises(BladDystrybucji, match="nie jest dostępna"):
        plan_instalacji(registry, PlanInstalacjiIn(skill_id=target_id, runtime="codex", wersja="9.0.0"))

    unsupported = zmien_pakiet(registry, target_id, runtime=["cursor"])
    with pytest.raises(BladDystrybucji, match="nie jest wspierany"):
        plan_instalacji(unsupported, PlanInstalacjiIn(skill_id=target_id, runtime="codex"))

    dependency_unsupported = zmien_pakiet(registry, target_id, zaleznosci=[dependency_id])
    dependency_unsupported = zmien_pakiet(dependency_unsupported, dependency_id, runtime=["cursor"])
    with pytest.raises(BladDystrybucji, match="zależność"):
        plan_instalacji(dependency_unsupported, PlanInstalacjiIn(skill_id=target_id, runtime="codex"))

    repeated_dependency = zmien_pakiet(registry, target_id, zaleznosci=[dependency_id, dependency_id])
    plan = plan_instalacji(repeated_dependency, PlanInstalacjiIn(skill_id=target_id, runtime="codex"))
    assert [item["skill_id"] for item in plan["operacje"]] == [dependency_id, target_id]

    black = zmien_pakiet(registry, target_id, uprawnienie="BLACK")
    with pytest.raises(BladDystrybucji, match="twardo zabroniona"):
        plan_instalacji(black, PlanInstalacjiIn(skill_id=target_id, runtime="codex"))


def test_weryfikacja_i_aktualizacje_raportuja_wszystkie_niezgodnosci():
    registry = compile_registry()
    skill_id = "backend.platform-engineering"
    result = zweryfikuj_instalacje(
        registry,
        WeryfikacjaInstalacjiIn(
            skill_id=skill_id,
            runtime="cursor",
            wersja="9.0.0",
            checksum_pakietu="f" * 64,
        ),
    )
    assert result["powody"] == ["wersja_niezgodna", "checksum_niezgodny"]

    unsupported = zmien_pakiet(registry, skill_id, runtime=["codex"])
    result = zweryfikuj_instalacje(
        unsupported,
        WeryfikacjaInstalacjiIn(
            skill_id=skill_id,
            runtime="cursor",
            wersja="9.0.0",
            checksum_pakietu="f" * 64,
        ),
    )
    assert result["powody"] == ["runtime_niewspierany", "wersja_niezgodna", "checksum_niezgodny"]
    with pytest.raises(BladDystrybucji, match="nie jest wspierany"):
        sprawdz_aktualizacje(unsupported, skill_id, "1.0.0", "cursor")
    with pytest.raises(BladDystrybucji, match="SemVer"):
        sprawdz_aktualizacje(registry, skill_id, "nieważna", None)


def test_adapter_bledy_instalacji_usuniecie_i_przywracanie(tmp_path, monkeypatch):
    adapter = GenericFilesystemAdapter(tmp_path / "runtime" / "skills")
    skill_id = "test.skill"
    with pytest.raises(BladAdaptera, match="nie jest zainstalowany"):
        adapter.sprawdz(skill_id)
    assert adapter.lista_plikow(skill_id) == []
    with pytest.raises(BladAdaptera, match="Brak przygotowanego"):
        adapter.zainstaluj_z_katalogu(tmp_path / "brak", skill_id)
    incomplete = tmp_path / "incomplete"
    incomplete.mkdir()
    with pytest.raises(BladAdaptera, match="SKILL.md"):
        adapter.zainstaluj_z_katalogu(incomplete, skill_id)
    with pytest.raises(BladAdaptera, match="nie jest zainstalowany"):
        adapter.odinstaluj(skill_id)

    source = tmp_path / "source"
    source.mkdir()
    (source / "SKILL.md").write_text("# Test\n", encoding="utf-8")
    (source / "manifest.yaml").write_text('checksum_pakietu: "' + "0" * 64 + '"\n', encoding="utf-8")
    adapter.zainstaluj_z_katalogu(source, skill_id)
    valid_backup = tmp_path / "runtime" / ".osa-skills-trash" / "test.skill-kopia"
    valid_backup.mkdir(parents=True)
    with pytest.raises(BladAdaptera, match="istniejącą instalację"):
        adapter.przywroc(skill_id, valid_backup)
    removed = adapter.odinstaluj(skill_id)
    backup = Path(removed.backup)
    with pytest.raises(BladAdaptera, match="kontrolowanego katalogu"):
        adapter.przywroc(skill_id, tmp_path)
    restored = adapter.przywroc(skill_id, backup)
    assert restored.wynik == "PASS"

    replacement = tmp_path / "replacement"
    replacement.mkdir()
    (replacement / "SKILL.md").write_text("# Nowy\n", encoding="utf-8")
    (replacement / "manifest.yaml").write_text('checksum_pakietu: "' + "0" * 64 + '"\n', encoding="utf-8")
    original_replace = Path.replace

    def fail_source_replace(self: Path, target: Path):
        if self == replacement:
            raise OSError("kontrolowana awaria")
        return original_replace(self, target)

    monkeypatch.setattr(Path, "replace", fail_source_replace)
    with pytest.raises(BladAdaptera, match="atomowa"):
        adapter.zainstaluj_z_katalogu(replacement, skill_id)
    assert adapter.sprawdz(skill_id).wynik == "PASS"


def test_fabryka_adapterow_odrzuca_nieznane_runtime(tmp_path):
    with pytest.raises(BladAdaptera, match="jawnego katalogu"):
        domyslny_katalog("cli", tmp_path)
    with pytest.raises(BladAdaptera, match="Nieznany runtime"):
        utworz_adapter("brak", tmp_path)


def test_endpointy_bledow_dystrybucji(client, headers, monkeypatch):
    assert client.get("/api/v1/dashboard", headers={"Authorization": "Bearer zly"}).status_code == 401
    assert client.get("/api/v1/dashboard", headers=headers).json()["missions"] == 0
    permission = client.post(
        "/api/v1/permissions/resolve",
        headers=headers,
        json={
            "skill": "GREEN",
            "tool": "GREEN",
            "environment": "GREEN",
            "action": "GREEN",
            "data_sensitivity": "GREEN",
        },
    )
    assert permission.json()["allowed"] is True
    for suffix in ("", "/manifest", "/versions", "/download", "/checksum"):
        assert client.get(f"/api/v1/skills/brak.skill{suffix}", headers=headers).status_code == 404
    assert (
        client.post(
            "/api/v1/install/plan",
            headers=headers,
            json={"skill_id": "brak.skill", "runtime": "codex"},
        ).status_code
        == 404
    )
    assert (
        client.post(
            "/api/v1/install/verify",
            headers=headers,
            json={
                "skill_id": "brak.skill",
                "runtime": "codex",
                "wersja": "1.0.0",
                "checksum_pakietu": "f" * 64,
            },
        ).status_code
        == 404
    )
    assert client.get("/api/v1/updates?skill_id=brak.skill", headers=headers).status_code == 404
    assert (
        client.get(
            "/api/v1/updates?skill_id=backend.platform-engineering&zainstalowana_wersja=zła",
            headers=headers,
        ).status_code
        == 400
    )

    monkeypatch.setattr(main_module, "zbuduj_pakiet_skilla", lambda _: (_ for _ in ()).throw(OSError("x")))
    assert (
        client.get("/api/v1/skills/backend.platform-engineering/download", headers=headers).status_code == 500
    )
    assert (
        client.get("/api/v1/skills/backend.platform-engineering/checksum", headers=headers).status_code == 500
    )


def test_registry_error_jest_mapowany_na_500(client, headers, monkeypatch):
    monkeypatch.setattr(
        main_module, "compile_registry", lambda: (_ for _ in ()).throw(RegistryError("awaria"))
    )
    response = client.get("/api/v1/skills", headers=headers)
    assert response.status_code == 500
    assert "Registry jest niepoprawne" in response.text


def test_misje_dowody_i_rollbacki_odrzucaja_niepoprawne_operacje(client, headers):
    assert (
        client.post(
            "/api/v1/missions",
            headers=headers,
            json={"title": "Nieznany skill", "goal": "Walidacja", "skill_ids": ["brak.skill"]},
        ).status_code
        == 400
    )
    assert client.patch(f"/api/v1/missions/{uuid4()}", headers=headers, json={}).status_code == 404
    assert client.get("/api/v1/missions", headers=headers).status_code == 200
    assert client.get("/api/v1/evidence", headers=headers).status_code == 200

    base_evidence = {
        "mission_id": str(uuid4()),
        "skill_ids": ["backend.platform-engineering"],
        "evidence_type": "test",
        "source": "pytest",
        "result": "PASS",
        "demonstrated_level": 1,
        "verification_status": "VERIFIED",
        "trace_id": str(uuid4()),
        "execution_id": str(uuid4()),
        "actor_id": "osa",
    }
    assert client.post("/api/v1/evidence", headers=headers, json=base_evidence).status_code == 404

    mission = client.post(
        "/api/v1/missions",
        headers=headers,
        json={
            "title": "Test gałęzi błędów",
            "goal": "Sprawdź niezmienność",
            "skill_ids": ["backend.platform-engineering"],
        },
    ).json()
    updated = client.patch(
        f"/api/v1/missions/{mission['id']}",
        headers=headers,
        json={"status": "ACTIVE", "next_step": "Kontynuuj test"},
    )
    assert updated.json()["status"] == "ACTIVE"
    assert client.get("/api/v1/upgrade-gap", headers=headers).status_code == 200
    payload = base_evidence | {"mission_id": mission["id"]}
    assert client.post("/api/v1/evidence", headers=headers, json=payload).status_code == 400
    payload |= {"command": "pytest"}
    assert client.post("/api/v1/evidence", headers=headers, json=payload).status_code == 400
    payload |= {"cwd": "/repo", "exit_code": 0}
    first = client.post("/api/v1/evidence", headers=headers, json=payload)
    duplicate = client.post("/api/v1/evidence", headers=headers, json=payload)
    assert first.status_code == 201
    assert duplicate.json()["duplicate"] is True

    assert (
        client.post(
            "/api/v1/rollbacks/plan",
            headers=headers,
            json={
                "mission_id": str(uuid4()),
                "rollback_type": "APPLICATION",
                "target": "stara",
                "environment": "preview",
                "commit_sha": "abcdef1",
                "idempotency_key": "rollback-edge",
            },
        ).status_code
        == 404
    )
    assert (
        client.post(
            "/api/v1/rollbacks/execute",
            headers=headers,
            json={
                "rollback_id": str(uuid4()),
                "approval_token": "zły.token",
                "operation_hash": "f" * 64,
                "actor_id": "osa",
            },
        ).status_code
        == 404
    )


def test_approval_odrzuca_format_podpis_binding_wygasniecie_i_brak(db: Session):
    operation_hash = hashlib.sha256(b"edge").hexdigest()
    approval = ApprovalIn(
        action="release.preview",
        environment="preview",
        commit_sha="abcdef1",
        operation_hash=operation_hash,
        actor_id="osa",
    )
    with pytest.raises(ValueError, match="format"):
        main_module.consume_approval(
            db,
            ApprovalUse(token="brak-kropki", **approval.model_dump(exclude={"ttl_seconds"})),
        )

    token = main_module.issue_approval(db, approval)
    bad_signature = token.rsplit(".", 1)[0] + ".zły"
    with pytest.raises(ValueError, match="format"):
        main_module.consume_approval(
            db,
            ApprovalUse(token=bad_signature, **approval.model_dump(exclude={"ttl_seconds"})),
        )
    with pytest.raises(ValueError, match="związanie"):
        main_module.consume_approval(
            db,
            ApprovalUse(
                token=token,
                **(approval.model_dump(exclude={"ttl_seconds"}) | {"actor_id": "intruz"}),
            ),
        )

    original_now = main_module.utcnow()
    main_module.utcnow = lambda: original_now + timedelta(hours=2)
    try:
        with pytest.raises(ValueError, match="wygasł"):
            main_module.consume_approval(
                db,
                ApprovalUse(token=token, **approval.model_dump(exclude={"ttl_seconds"})),
            )
    finally:
        main_module.utcnow = lambda: main_module.datetime.now(main_module.UTC)

    missing_token = main_module.issue_approval(db, approval)
    encoded = missing_token.split(".", 1)[0]
    payload = json.loads(base64.urlsafe_b64decode(encoded + "=" * (-len(encoded) % 4)))
    record = db.get(Approval, payload["approval_id"])
    db.delete(record)
    db.commit()
    with pytest.raises(ValueError, match="Nie znaleziono"):
        main_module.consume_approval(
            db,
            ApprovalUse(token=missing_token, **approval.model_dump(exclude={"ttl_seconds"})),
        )


def test_endpoint_approval_mapuje_blad_na_403(client, headers):
    response = client.post(
        "/api/v1/approvals/consume",
        headers=headers,
        json={
            "token": "zły.token",
            "action": "release.preview",
            "environment": "preview",
            "commit_sha": "abcdef1",
            "operation_hash": "f" * 64,
            "actor_id": "osa",
        },
    )
    assert response.status_code == 403

    operation_hash = hashlib.sha256(b"consume-endpoint").hexdigest()
    binding = {
        "action": "release.preview",
        "environment": "preview",
        "commit_sha": "abcdef1",
        "operation_hash": operation_hash,
        "actor_id": "osa",
    }
    token = client.post("/api/v1/approvals", headers=headers, json=binding).json()["token"]
    consumed = client.post("/api/v1/approvals/consume", headers=headers, json={"token": token} | binding)
    assert consumed.status_code == 200


def test_polityka_append_only_openapi_i_sesja(tmp_path):
    with pytest.raises(HTTPException, match="Nie można odczytać"):
        main_module._yaml_policy(tmp_path / "brak.yaml")
    invalid = tmp_path / "invalid.yaml"
    invalid.write_text("- nie-obiekt\n", encoding="utf-8")
    with pytest.raises(HTTPException, match="niepoprawny format"):
        main_module._yaml_policy(invalid)
    with pytest.raises(RuntimeError, match="DELETE"):
        main_module._deny_evidence_delete()

    app.openapi_schema = None
    assert app.openapi()["openapi"]
    assert app.openapi() is app.openapi_schema

    generator = get_db()
    assert next(generator) is not None
    generator.close()
