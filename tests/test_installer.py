from __future__ import annotations

import hashlib
import io
import re
import shutil
import zipfile
from pathlib import Path

import pytest
import yaml

from app.adapters import (
    BladAdaptera,
    ClaudeCodeAdapter,
    CodexAdapter,
    CursorAdapter,
    GenericFilesystemAdapter,
    OsaRuntimeAdapter,
    utworz_adapter,
    wykryj_runtime,
)
from app.installer import BladInstalatora, CachePakietow, Instalator, main, parser_cli
from app.registry_compiler import compile_registry, oblicz_checksum_pakietu, zbuduj_pakiet


class FakeRepository:
    zrodlo = "https://skills.test"

    def __init__(self, packages: dict[str, tuple[dict, bytes, str]], operations: list[dict] | None = None):
        self.packages = packages
        self.operations = operations

    def lista(self):
        return [package[0] for package in self.packages.values()]

    def pokaz(self, skill_id):
        return self.packages[skill_id][0]

    def manifest(self, skill_id):
        return self.packages[skill_id][0]

    def plan(self, skill_id, runtime, wersja):
        if self.operations is not None:
            return {"operacje": self.operations}
        manifest = self.manifest(skill_id)
        return {
            "operacje": [
                {
                    "skill_id": skill_id,
                    "wersja": manifest["wersja"],
                    "checksum_pakietu": manifest["checksum_pakietu"],
                }
            ]
        }

    def download(self, skill_id):
        _, archive, archive_sha = self.packages[skill_id]
        return archive, archive_sha


def pakiet_z_repo(skill_id: str = "backend.platform-engineering") -> tuple[dict, bytes, str]:
    registry = compile_registry()
    manifest = registry.pakiety[skill_id].manifest.model_dump(mode="json")
    archive, archive_sha = zbuduj_pakiet(skill_id)
    return manifest, archive, archive_sha


def pakiet_w_wersji(tmp_path: Path, skill_id: str, version: str) -> tuple[dict, bytes, str]:
    source = Path("skills") / skill_id
    package_root = tmp_path / f"packages-{version}"
    package = package_root / skill_id
    shutil.copytree(source, package)
    manifest_path = package / "manifest.yaml"
    text = manifest_path.read_text(encoding="utf-8")
    text = re.sub(r"(?m)^wersja:.*$", f'wersja: "{version}"', text)
    text = re.sub(
        r"(?m)^checksum_pakietu:.*$",
        f'checksum_pakietu: "{"0" * 64}"',
        text,
    )
    manifest_path.write_text(text, encoding="utf-8")
    checksum = oblicz_checksum_pakietu(package)
    manifest_path.write_text(
        text.replace(f'checksum_pakietu: "{"0" * 64}"', f'checksum_pakietu: "{checksum}"'),
        encoding="utf-8",
    )
    archive, archive_sha = zbuduj_pakiet(skill_id, package_root)
    return yaml.safe_load(manifest_path.read_text(encoding="utf-8")), archive, archive_sha


def instalator(tmp_path: Path, repository: FakeRepository | None = None, root_name: str = "runtime"):
    adapter = GenericFilesystemAdapter(tmp_path / root_name / "skills")
    cache = CachePakietow(tmp_path / "cache")
    return Instalator(repository, adapter, cache), adapter, cache


@pytest.mark.parametrize(
    ("runtime", "adapter_class"),
    [
        ("codex", CodexAdapter),
        ("claude-code", ClaudeCodeAdapter),
        ("cursor", CursorAdapter),
        ("osa-runtime", OsaRuntimeAdapter),
        ("cli", GenericFilesystemAdapter),
    ],
)
def test_fabryka_adapterow(runtime, adapter_class, tmp_path):
    adapter = utworz_adapter(runtime, tmp_path / runtime)
    assert isinstance(adapter, adapter_class)
    assert adapter.runtime_id == runtime


def test_wykrywanie_runtimeow(tmp_path):
    (tmp_path / ".codex" / "skills").mkdir(parents=True)
    (tmp_path / ".cursor" / "skills").mkdir(parents=True)
    assert wykryj_runtime(home=tmp_path) == ["codex", "cursor"]


def test_adapter_odrzuca_wyjscie_poza_katalog(tmp_path):
    adapter = GenericFilesystemAdapter(tmp_path / "skills")
    with pytest.raises(BladAdaptera, match="identyfikator"):
        adapter.sciezka_skilla("../sekret")


def test_swieza_instalacja_i_lockfile(tmp_path):
    package = pakiet_z_repo()
    service, adapter, _ = instalator(tmp_path, FakeRepository({package[0]["id"]: package}))
    result = service.zainstaluj(package[0]["id"])
    assert result["wynik"] == "PASS"
    assert adapter.sprawdz(package[0]["id"], package[0]["checksum_pakietu"]).wynik == "PASS"
    lock = service.lockfile.wczytaj()[package[0]["id"]]
    assert lock.runtime == "cli"
    assert lock.wynik_walidacji == "PASS"
    # backend.platform-engineering is native as of this migration, so its
    # package now also carries contract.v2.yaml alongside SKILL.md/manifest.
    assert lock.pliki == ["SKILL.md", "contract.v2.yaml", "manifest.yaml"]


def test_reinstalacja_tego_samego_pakietu_nie_nadpisuje(tmp_path):
    package = pakiet_z_repo()
    service, _, _ = instalator(tmp_path, FakeRepository({package[0]["id"]: package}))
    service.zainstaluj(package[0]["id"])
    result = service.zainstaluj(package[0]["id"])
    assert result["raporty"] == [{"skill_id": package[0]["id"], "wynik": "BRAK_ZMIAN"}]


def test_aktualizacja_tworzaca_backup(tmp_path):
    current = pakiet_z_repo()
    updated = pakiet_w_wersji(tmp_path, current[0]["id"], "1.1.0")
    service, _, _ = instalator(tmp_path, FakeRepository({current[0]["id"]: current}))
    service.zainstaluj(current[0]["id"])
    service.repository = FakeRepository({updated[0]["id"]: updated})
    result = service.zainstaluj(updated[0]["id"])
    assert result["raporty"][0]["backup"] is not None
    assert service.lockfile.wczytaj()[updated[0]["id"]].wersja == "1.1.0"
    assert Path(result["raporty"][0]["backup"]).is_dir()


def test_reczne_zmiany_wymagaja_jawnej_zgody(tmp_path):
    package = pakiet_z_repo()
    service, adapter, _ = instalator(tmp_path, FakeRepository({package[0]["id"]: package}))
    service.zainstaluj(package[0]["id"])
    skill_file = adapter.sciezka_skilla(package[0]["id"]) / "SKILL.md"
    skill_file.write_text(skill_file.read_text(encoding="utf-8") + "\nRęczna zmiana\n", encoding="utf-8")
    with pytest.raises(BladInstalatora, match="jawna zgoda"):
        service.zainstaluj(package[0]["id"])
    result = service.zainstaluj(package[0]["id"], zgoda_na_nadpisanie=True)
    assert result["wynik"] == "PASS"


def test_dry_run_nie_zapisuje_instalacji(tmp_path):
    package = pakiet_z_repo()
    service, adapter, _ = instalator(tmp_path, FakeRepository({package[0]["id"]: package}))
    result = service.zainstaluj(package[0]["id"], dry_run=True)
    assert result["wynik"] == "DRY_RUN"
    assert not adapter.sciezka_skilla(package[0]["id"]).exists()
    assert not service.lockfile.path.exists()


def test_instalacja_offline_z_cache(tmp_path):
    package = pakiet_z_repo()
    online, _, cache = instalator(tmp_path, FakeRepository({package[0]["id"]: package}), "online")
    online.zainstaluj(package[0]["id"])
    offline_adapter = GenericFilesystemAdapter(tmp_path / "offline" / "skills")
    offline = Instalator(None, offline_adapter, cache)
    result = offline.zainstaluj(package[0]["id"], offline=True)
    assert result["wynik"] == "PASS"
    assert offline.sprawdz(package[0]["id"])["wynik"] == "PASS"


def test_bledny_checksum_archiwum_jest_odrzucany(tmp_path):
    manifest, archive, _ = pakiet_z_repo()
    broken = (manifest, archive, "f" * 64)
    service, adapter, _ = instalator(tmp_path, FakeRepository({manifest["id"]: broken}))
    with pytest.raises(BladInstalatora, match="SHA-256"):
        service.zainstaluj(manifest["id"])
    assert not adapter.sciezka_skilla(manifest["id"]).exists()


def test_zip_slip_jest_odrzucany(tmp_path):
    manifest, _, _ = pakiet_z_repo()
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w") as archive:
        archive.writestr("../sekret.txt", "atak")
    malicious = output.getvalue()
    repository = FakeRepository(
        {manifest["id"]: (manifest, malicious, hashlib.sha256(malicious).hexdigest())}
    )
    service, _, _ = instalator(tmp_path, repository)
    with pytest.raises(BladInstalatora, match="Niebezpieczna ścieżka"):
        service.zainstaluj(manifest["id"])
    assert not (tmp_path / "sekret.txt").exists()


def test_blad_drugiego_pakietu_cofa_pierwsza_instalacje(tmp_path):
    dependency = pakiet_z_repo("testing.strategy")
    target = pakiet_z_repo("backend.platform-engineering")
    broken_target = (target[0], target[1], "f" * 64)
    operations = [
        {
            "skill_id": dependency[0]["id"],
            "wersja": dependency[0]["wersja"],
            "checksum_pakietu": dependency[0]["checksum_pakietu"],
        },
        {
            "skill_id": target[0]["id"],
            "wersja": target[0]["wersja"],
            "checksum_pakietu": target[0]["checksum_pakietu"],
        },
    ]
    repository = FakeRepository({dependency[0]["id"]: dependency, target[0]["id"]: broken_target}, operations)
    service, adapter, _ = instalator(tmp_path, repository)
    with pytest.raises(BladInstalatora, match="SHA-256"):
        service.zainstaluj(target[0]["id"])
    assert not adapter.sciezka_skilla(dependency[0]["id"]).exists()
    assert service.lockfile.wczytaj() == {}


def test_usuniecie_jest_odzyskiwalne(tmp_path):
    package = pakiet_z_repo()
    service, adapter, _ = instalator(tmp_path, FakeRepository({package[0]["id"]: package}))
    service.zainstaluj(package[0]["id"])
    result = service.usun(package[0]["id"])
    assert result["odzyskiwalny"] is True
    assert result["integration_level"] == "FILESYSTEM_PACKAGE_INSTALLATION"
    assert result["behavioral_integration_verified"] is False
    assert Path(result["backup"]).is_dir()
    assert not adapter.sciezka_skilla(package[0]["id"]).exists()
    assert package[0]["id"] not in service.lockfile.wczytaj()


def test_synchronizacja_wykrywa_uszkodzenie(tmp_path):
    package = pakiet_z_repo()
    service, adapter, _ = instalator(tmp_path, FakeRepository({package[0]["id"]: package}))
    service.zainstaluj(package[0]["id"])
    assert service.synchronizuj()["wynik"] == "PASS"
    (adapter.sciezka_skilla(package[0]["id"]) / "SKILL.md").unlink()
    assert service.synchronizuj()["wynik"] == "FAIL"


def test_cli_wersja_i_pomoc_sa_po_polsku(capsys):
    assert main(["wersja"]) == 0
    assert '"osa-skills": "1.0.0"' in capsys.readouterr().out
    help_text = parser_cli().format_help()
    assert "użycie:" in help_text
    assert "argumenty pozycyjne:" in help_text
    assert "opcje:" in help_text
    assert "positional arguments" not in help_text
