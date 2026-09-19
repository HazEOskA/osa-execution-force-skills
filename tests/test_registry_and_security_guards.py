"""Refusals in the registry compiler, the security middleware, and the
contract/eval validators.

Every case here is a shape the system must decline: a malformed manifest, a
symlink smuggled into a skill package, a request that lies about its size, an
eval corpus that contradicts itself. Passing any of them would let unverified
material into the catalogue or an unbounded request into the API.
"""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
import yaml
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.registry_compiler import (
    DOZWOLONE_KATALOGI,
    ManifestSkilla,
    RegistryError,
    compile_registry,
    oblicz_checksum_pakietu,
)
from app.runtime_v2.contracts import PrecedenceRule
from app.security import OgranicznikRuchu, SecurityMiddleware

# --- registry entry validation ----------------------------------------------


def _manifest_payload(**overrides) -> dict:
    payload = yaml.safe_load(Path("skills/testing.strategy/manifest.yaml").read_text(encoding="utf-8"))
    payload.update(overrides)
    return payload


@pytest.mark.parametrize("skill_id", ["Bad Id", "trailing.", "-leading", "UPPER"])
def test_manifest_refuses_malformed_skill_ids(skill_id):
    with pytest.raises(ValidationError, match="niepoprawny format"):
        ManifestSkilla(**_manifest_payload(id=skill_id))


def test_manifest_refuses_a_checksum_that_is_not_sha256():
    with pytest.raises(ValidationError, match="SHA-256"):
        ManifestSkilla(**_manifest_payload(checksum_pakietu="not-a-sha"))


def test_manifest_accepts_a_real_sha256_checksum():
    manifest = ManifestSkilla(**_manifest_payload(checksum_pakietu="a" * 64))
    assert manifest.checksum_pakietu == "a" * 64


def test_manifest_refuses_duplicate_entries_in_a_list():
    with pytest.raises(ValidationError, match="duplikat"):
        ManifestSkilla(**_manifest_payload(narzedzia=["evidence.append", "evidence.append"]))


# --- registry compilation ----------------------------------------------------


@pytest.fixture
def workspace(tmp_path: Path) -> Path:
    """A copy of the real registry and skills tree that tests may corrupt."""
    root = tmp_path / "workspace"
    (root / "registry").mkdir(parents=True)
    for name in ("skills.registry.yaml", "tools.registry.yaml"):
        shutil.copy(Path("registry") / name, root / "registry" / name)
    shutil.copytree(Path("skills"), root / "skills")
    return root


def _compile(workspace: Path):
    return compile_registry(
        directory=workspace / "registry",
        skills_directory=workspace / "skills",
        require_packages=True,
    )


def test_the_reference_workspace_compiles(workspace: Path):
    registry = _compile(workspace)
    assert len(registry.skills) == 27


def test_a_missing_registry_file_is_refused(workspace: Path):
    (workspace / "registry" / "tools.registry.yaml").unlink()
    with pytest.raises(RegistryError, match="Brak wymaganego pliku"):
        _compile(workspace)


def test_unreadable_yaml_is_refused(workspace: Path):
    (workspace / "registry" / "tools.registry.yaml").write_text("tools: [unterminated\n", encoding="utf-8")
    with pytest.raises(RegistryError, match="Nie można odczytać YAML"):
        _compile(workspace)


def test_a_yaml_root_that_is_not_a_mapping_is_refused(workspace: Path):
    (workspace / "registry" / "tools.registry.yaml").write_text("- a\n- b\n", encoding="utf-8")
    with pytest.raises(RegistryError, match="Korzeń YAML musi być obiektem"):
        _compile(workspace)


def test_an_empty_entry_list_is_refused(workspace: Path):
    (workspace / "registry" / "tools.registry.yaml").write_text("tools: []\n", encoding="utf-8")
    with pytest.raises(RegistryError, match="nie może być pusta"):
        _compile(workspace)


def test_an_entry_that_is_not_a_mapping_is_refused(workspace: Path):
    (workspace / "registry" / "tools.registry.yaml").write_text(
        "tools:\n  - just-a-string\n", encoding="utf-8"
    )
    with pytest.raises(RegistryError, match="Niepoprawny wpis"):
        _compile(workspace)


def test_an_unknown_permission_tier_is_refused(workspace: Path):
    path = workspace / "registry" / "tools.registry.yaml"
    source = yaml.safe_load(path.read_text(encoding="utf-8"))
    source["tools"][0]["permission"] = "PURPLE"
    path.write_text(yaml.safe_dump(source, allow_unicode=True), encoding="utf-8")
    with pytest.raises(RegistryError, match="Niepoprawne uprawnienie"):
        _compile(workspace)


def _first_package(workspace: Path) -> Path:
    return sorted(item for item in (workspace / "skills").iterdir() if item.is_dir())[0]


def test_an_unexpected_directory_inside_a_skill_package_is_refused(workspace: Path):
    package = _first_package(workspace)
    intruder = package / "definitely-not-allowed"
    intruder.mkdir()
    (intruder / "payload.txt").write_text("x", encoding="utf-8")
    assert "definitely-not-allowed" not in DOZWOLONE_KATALOGI
    with pytest.raises(RegistryError, match="Niedozwolony katalog"):
        _compile(workspace)


def test_a_symlink_inside_a_skill_package_is_refused(workspace: Path, tmp_path: Path):
    package = _first_package(workspace)
    outside = tmp_path / "outside.txt"
    outside.write_text("secret\n", encoding="utf-8")
    (package / "prompts").mkdir(exist_ok=True)
    (package / "prompts" / "linked.md").symlink_to(outside)
    with pytest.raises(RegistryError, match="Dowiązania symboliczne"):
        _compile(workspace)


def test_an_empty_skill_document_is_refused(workspace: Path):
    package = _first_package(workspace)
    (package / "SKILL.md").write_text("   \n", encoding="utf-8")
    with pytest.raises(RegistryError, match="Brak niepustego SKILL.md"):
        _compile(workspace)


def test_a_manifest_whose_id_disagrees_with_its_directory_is_refused(workspace: Path):
    package = _first_package(workspace)
    manifest_path = package / "manifest.yaml"
    manifest = yaml.safe_load(manifest_path.read_text(encoding="utf-8"))
    manifest["id"] = "renamed.skill"
    manifest_path.write_text(yaml.safe_dump(manifest, allow_unicode=True), encoding="utf-8")
    with pytest.raises(RegistryError, match="nie zgadza się z katalogiem"):
        _compile(workspace)


def test_a_manifest_missing_from_the_registry_is_refused(workspace: Path):
    package = _first_package(workspace)
    path = workspace / "registry" / "skills.registry.yaml"
    source = yaml.safe_load(path.read_text(encoding="utf-8"))
    source["skills"] = [item for item in source["skills"] if item["id"] != package.name]
    path.write_text(yaml.safe_dump(source, allow_unicode=True), encoding="utf-8")
    with pytest.raises(RegistryError, match="Manifesty bez wpisu w registry"):
        _compile(workspace)


def test_a_manifest_whose_tools_disagree_with_the_registry_is_refused(workspace: Path):
    package = _first_package(workspace)
    manifest_path = package / "manifest.yaml"
    manifest = yaml.safe_load(manifest_path.read_text(encoding="utf-8"))
    manifest["narzedzia"] = []
    manifest_path.write_text(yaml.safe_dump(manifest, allow_unicode=True), encoding="utf-8")
    with pytest.raises(RegistryError, match="Narzędzia manifestu nie zgadzają się"):
        _compile(workspace)


def test_a_manifest_whose_permission_disagrees_with_the_registry_is_refused(workspace: Path):
    package = _first_package(workspace)
    manifest_path = package / "manifest.yaml"
    manifest = yaml.safe_load(manifest_path.read_text(encoding="utf-8"))
    registry_path = workspace / "registry" / "skills.registry.yaml"
    registry = yaml.safe_load(registry_path.read_text(encoding="utf-8"))
    entry = next(item for item in registry["skills"] if item["id"] == package.name)
    manifest["uprawnienie"] = "RED" if entry["permission"] != "RED" else "GREEN"
    manifest_path.write_text(yaml.safe_dump(manifest, allow_unicode=True), encoding="utf-8")
    with pytest.raises(RegistryError, match="Uprawnienie manifestu nie zgadza się"):
        _compile(workspace)


def test_a_missing_skills_directory_is_refused(workspace: Path):
    shutil.rmtree(workspace / "skills")
    with pytest.raises(RegistryError, match="Brak katalogu pakietów skillsów"):
        _compile(workspace)


def test_checksum_changes_when_the_package_changes(workspace: Path):
    package = _first_package(workspace)
    before = oblicz_checksum_pakietu(package)
    (package / "SKILL.md").write_text("# changed\n\nnew body\n", encoding="utf-8")
    assert oblicz_checksum_pakietu(package) != before


# --- contract validation -----------------------------------------------------


def test_precedence_refuses_a_malformed_target_skill():
    with pytest.raises(ValidationError, match="niepoprawne ID celu precedence"):
        PrecedenceRule(relation="before", target_skill="Not A Skill")


# --- security middleware -----------------------------------------------------


def _app(**kwargs) -> TestClient:
    application = FastAPI()
    application.add_middleware(SecurityMiddleware, **kwargs)

    @application.get("/api/echo")
    def echo() -> dict:
        return {"ok": True}

    @application.get("/health")
    def health() -> dict:
        return {"ok": True}

    return TestClient(application)


def test_a_content_length_that_is_not_a_number_is_treated_as_too_large():
    client = _app(limit_na_minute=1000, maksymalny_request=1024, produkcja=False)
    response = client.get("/api/echo", headers={"content-length": "not-a-number"})
    assert response.status_code == 413
    assert response.headers["X-Correlation-ID"]


def test_a_request_over_the_size_limit_is_refused():
    client = _app(limit_na_minute=1000, maksymalny_request=8, produkcja=False)
    response = client.get("/api/echo", headers={"content-length": "9999"})
    assert response.status_code == 413


def test_the_api_rate_limit_returns_429_with_retry_after():
    client = _app(limit_na_minute=1, maksymalny_request=1024, produkcja=False)
    assert client.get("/api/echo").status_code == 200
    limited = client.get("/api/echo")
    assert limited.status_code == 429
    assert limited.headers["Retry-After"] == "60"


def test_non_api_paths_are_not_rate_limited():
    client = _app(limit_na_minute=1, maksymalny_request=1024, produkcja=False)
    assert client.get("/health").status_code == 200
    assert client.get("/health").status_code == 200


def test_production_mode_adds_strict_transport_security():
    client = _app(limit_na_minute=1000, maksymalny_request=1024, produkcja=True)
    response = client.get("/health")
    assert response.headers["Strict-Transport-Security"].startswith("max-age=31536000")
    development = _app(limit_na_minute=1000, maksymalny_request=1024, produkcja=False).get("/health")
    assert "Strict-Transport-Security" not in development.headers


def test_a_cleared_limiter_reopens_the_window_without_waiting():
    limiter = OgranicznikRuchu(limit=2, okno_sekund=60)
    assert limiter.zezwol("klient", teraz=100.0)
    assert limiter.zezwol("klient", teraz=100.1)
    assert not limiter.zezwol("klient", teraz=100.2)

    limiter.wyczysc()

    # Ten sam moment w czasie: gdyby wyczysc() tylko przesuwało okno, nadal byłby odmowa.
    assert limiter.zezwol("klient", teraz=100.2)


def test_clearing_one_limiter_drops_every_client_key():
    limiter = OgranicznikRuchu(limit=1, okno_sekund=60)
    assert limiter.zezwol("pierwszy", teraz=10.0)
    assert limiter.zezwol("drugi", teraz=10.0)
    assert not limiter.zezwol("pierwszy", teraz=10.1)
    assert not limiter.zezwol("drugi", teraz=10.1)

    limiter.wyczysc()

    assert limiter.zezwol("pierwszy", teraz=10.1)
    assert limiter.zezwol("drugi", teraz=10.1)
