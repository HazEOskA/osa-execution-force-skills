from __future__ import annotations

import hashlib
import json
from pathlib import Path

import httpx
import pytest

import app.cli as registry_cli
import app.installer as installer_module
from app.adapters import GenericFilesystemAdapter
from app.installer import CachePakietow, RepozytoriumHttp
from app.registry_compiler import RegistryError, compile_registry, zbuduj_pakiet


class RepoCli:
    zrodlo = "https://skills.test"

    def __init__(self):
        registry = compile_registry()
        self.skills = [
            {
                "id": package.manifest.id,
                "nazwa": package.manifest.nazwa,
                "opis": package.manifest.opis,
            }
            for package in registry.pakiety.values()
        ]

    def lista(self):
        return self.skills

    def pokaz(self, skill_id):
        return next(skill for skill in self.skills if skill["id"] == skill_id)


def test_registry_cli_walidacja_raport_i_pakowanie(tmp_path, capsys):
    assert registry_cli.main(["validate-registry"]) == 0
    assert '"poprawny": true' in capsys.readouterr().out
    assert registry_cli.main(["raport-registry"]) == 0
    assert '"checksum_registry"' in capsys.readouterr().out
    output = tmp_path / "skill.zip"
    assert registry_cli.main(["pakuj-skill", "backend.platform-engineering", str(output)]) == 0
    assert output.is_file()
    assert '"wynik": "PASS"' in capsys.readouterr().out


def test_registry_cli_bledy(monkeypatch, tmp_path, capsys):
    assert registry_cli.main(["pakuj-skill", "brak.skill", str(tmp_path / "x.zip")]) == 1
    assert "Nieznany skill" in capsys.readouterr().err

    def broken():
        raise RegistryError("kontrolowany błąd")

    monkeypatch.setattr(registry_cli, "compile_registry", broken)
    assert registry_cli.main(["validate-registry"]) == 1
    assert "kontrolowany błąd" in capsys.readouterr().err


def test_installer_cli_lista_szukaj_i_pokaz(monkeypatch, capsys):
    repository = RepoCli()
    monkeypatch.setattr(installer_module, "_repo_z_env", lambda wymagane=True: repository)
    assert installer_module.main(["lista"]) == 0
    assert "backend.platform-engineering" in capsys.readouterr().out
    assert installer_module.main(["szukaj", "backendowej"]) == 0
    assert "Inżynieria platformy backendowej" in capsys.readouterr().out
    assert installer_module.main(["pokaz", "backend.platform-engineering"]) == 0
    assert "backend.platform-engineering" in capsys.readouterr().out


def test_installer_cli_operacje_lokalne(monkeypatch, tmp_path, capsys):
    runtime = tmp_path / "runtime"
    cache = tmp_path / "cache"
    args = ["--runtime", "cli", "--katalog", str(runtime), "--cache", str(cache)]
    assert installer_module.main(args + ["diagnoza"]) == 0
    assert '"liczba_instalacji": 0' in capsys.readouterr().out
    assert installer_module.main(args + ["synchronizuj"]) == 0
    assert '"skillsy": []' in capsys.readouterr().out
    assert installer_module.main(args + ["sprawdz", "brak.skill"]) == 1
    assert "lockfile" in capsys.readouterr().err
    assert installer_module.main(args + ["usun", "brak.skill"]) == 1
    assert "lockfile" in capsys.readouterr().err

    monkeypatch.setattr(installer_module, "_repo_z_env", lambda wymagane=True: RepoCli())
    assert installer_module.main(args + ["aktualizuj-wszystkie"]) == 0
    assert '"raporty": []' in capsys.readouterr().out


def test_installer_cli_offline_bez_cache(tmp_path, capsys):
    result = installer_module.main(
        [
            "--runtime",
            "cli",
            "--katalog",
            str(tmp_path / "runtime"),
            "--cache",
            str(tmp_path / "cache"),
            "zainstaluj",
            "backend.platform-engineering",
            "--offline",
        ]
    )
    assert result == 1
    assert "Brak skilla w cache offline" in capsys.readouterr().err


def test_repozytorium_http_poprawne_odpowiedzi(monkeypatch):
    registry = compile_registry()
    manifest = registry.pakiety["backend.platform-engineering"].manifest.model_dump(mode="json")
    archive, archive_sha = zbuduj_pakiet("backend.platform-engineering")

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/api/v1/skills":
            return httpx.Response(200, json=[manifest])
        if path.endswith("/manifest") or path == "/api/v1/skills/backend.platform-engineering":
            return httpx.Response(200, json=manifest)
        if path == "/api/v1/install/plan":
            return httpx.Response(200, json={"operacje": [{"skill_id": manifest["id"]}]})
        if path.endswith("/download"):
            return httpx.Response(200, content=archive, headers={"X-Package-SHA256": archive_sha})
        return httpx.Response(404, json={"detail": "Brak"})

    original_client = httpx.Client
    transport = httpx.MockTransport(handler)
    monkeypatch.setattr(
        installer_module.httpx,
        "Client",
        lambda **kwargs: original_client(
            transport=transport, base_url=kwargs["base_url"], headers=kwargs["headers"]
        ),
    )
    repository = RepozytoriumHttp("https://skills.test", "sekret")
    assert len(repository.lista()) == 1
    assert repository.pokaz(manifest["id"])["id"] == manifest["id"]
    assert repository.manifest(manifest["id"])["wersja"] == "1.0.0"
    assert repository.plan(manifest["id"], "codex", "1.0.0")["operacje"]
    downloaded, sha = repository.download(manifest["id"])
    assert hashlib.sha256(downloaded).hexdigest() == sha


def test_repozytorium_http_odrzuca_bledy(monkeypatch):
    original_client = httpx.Client

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/download"):
            return httpx.Response(200, content=b"zip", headers={"X-Package-SHA256": "zly"})
        if request.url.path.endswith("/manifest"):
            return httpx.Response(200, text="nie-json")
        return httpx.Response(503, json={"detail": "niedostępny"})

    transport = httpx.MockTransport(handler)
    monkeypatch.setattr(
        installer_module.httpx,
        "Client",
        lambda **kwargs: original_client(
            transport=transport, base_url=kwargs["base_url"], headers=kwargs["headers"]
        ),
    )
    repository = RepozytoriumHttp("https://skills.test", "sekret")
    with pytest.raises(installer_module.BladInstalatora, match="odrzucił"):
        repository.lista()
    with pytest.raises(installer_module.BladInstalatora, match="odrzucił"):
        repository.manifest("backend.platform-engineering")
    with pytest.raises(installer_module.BladInstalatora, match="poprawnego SHA"):
        repository.download("backend.platform-engineering")


def test_cache_odrzuca_bledne_dane(tmp_path):
    cache = CachePakietow(tmp_path / "cache")
    manifest = compile_registry().pakiety["backend.platform-engineering"].manifest.model_dump(mode="json")
    with pytest.raises(installer_module.BladInstalatora, match="błędnym SHA"):
        cache.zapisz(manifest, b"pakiet", "f" * 64)
    with pytest.raises(installer_module.BladInstalatora, match="Brak skilla"):
        cache.pobierz(manifest["id"])


def test_brak_api_key_i_niejednoznaczny_runtime(monkeypatch, tmp_path, capsys):
    monkeypatch.delenv("OSA_SKILLS_API_KEY", raising=False)
    assert installer_module.main(["lista"]) == 1
    assert "OSA_SKILLS_API_KEY" in capsys.readouterr().err
    monkeypatch.setattr(installer_module, "wykryj_runtime", lambda: [])
    with pytest.raises(installer_module.BladInstalatora, match="dokładnie jednego"):
        installer_module._adapter_z_argumentow(
            type("Args", (), {"runtime": None, "katalog": Path(tmp_path)})()
        )


def test_lockfile_odrzuca_niepoprawny_json(tmp_path):
    adapter = GenericFilesystemAdapter(tmp_path / "skills")
    lockfile = installer_module.Lockfile(adapter.katalog_skillsow / "osa-skills.lock.json")
    lockfile.path.parent.mkdir(parents=True)
    lockfile.path.write_text(json.dumps({"schema_version": "0", "skills": []}), encoding="utf-8")
    with pytest.raises(installer_module.BladInstalatora, match="lockfile"):
        lockfile.wczytaj()
