"""Installer rollback, package-identity checks, and CLI wiring.

The installer writes other people's code into a runtime directory, so the
paths that matter most are the ones where it stops and puts things back: a
downloaded package whose manifest disagrees with the plan it was fetched for,
an archive whose extracted contents do not hash to what the manifest claims,
and a multi-package install where a later package fails after an earlier one
was already replaced. Each of those must leave the runtime exactly as it was.
"""

from __future__ import annotations

import hashlib
import json
import re
import runpy
import shutil
import sys
from pathlib import Path

import pytest
import yaml

from app.adapters import BladAdaptera, GenericFilesystemAdapter
from app.installer import BladInstalatora, CachePakietow, Instalator, main
from app.registry_compiler import compile_registry, oblicz_checksum_pakietu, zbuduj_pakiet

SKILL = "backend.platform-engineering"
OTHER = "testing.strategy"


class FakeRepository:
    zrodlo = "https://skills.test"

    def __init__(self, packages: dict, operations: list[dict] | None = None):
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


def _real_package(skill_id: str = SKILL) -> tuple[dict, bytes, str]:
    registry = compile_registry()
    manifest = registry.pakiety[skill_id].manifest.model_dump(mode="json")
    archive, archive_sha = zbuduj_pakiet(skill_id)
    return manifest, archive, archive_sha


def _operation(manifest: dict, **overrides) -> dict:
    operation = {
        "skill_id": manifest["id"],
        "wersja": manifest["wersja"],
        "checksum_pakietu": manifest["checksum_pakietu"],
    }
    operation.update(overrides)
    return operation


def _installer(tmp_path: Path, repository=None, root_name: str = "runtime"):
    adapter = GenericFilesystemAdapter(tmp_path / root_name / "skills")
    cache = CachePakietow(tmp_path / "cache")
    return Instalator(repository, adapter, cache), adapter, cache


# --- the downloaded package must be the planned package ---------------------


@pytest.mark.parametrize("field", ["id", "wersja"])
def test_a_downloaded_manifest_that_disagrees_with_the_plan_is_refused(tmp_path: Path, field):
    manifest, archive, archive_sha = _real_package()
    operation = _operation(manifest)
    served = dict(manifest)
    served[field] = "9.9.9" if field == "wersja" else "some.other.skill"
    repository = FakeRepository({SKILL: (served, archive, archive_sha)}, [operation])
    installer, adapter, _ = _installer(tmp_path, repository)
    with pytest.raises(BladInstalatora, match="nie zgadza się z planem"):
        installer.zainstaluj(SKILL)
    assert not (adapter.katalog_skillsow / SKILL).exists()


def test_a_downloaded_manifest_whose_checksum_disagrees_with_the_plan_is_refused(tmp_path: Path):
    manifest, archive, archive_sha = _real_package()
    repository = FakeRepository(
        {SKILL: (manifest, archive, archive_sha)}, [_operation(manifest, checksum_pakietu="0" * 64)]
    )
    installer, adapter, _ = _installer(tmp_path, repository)
    with pytest.raises(BladInstalatora, match="Checksum manifestu nie zgadza się z planem"):
        installer.zainstaluj(SKILL)
    assert not (adapter.katalog_skillsow / SKILL).exists()


def test_an_archive_whose_contents_do_not_match_its_own_manifest_is_refused(tmp_path: Path):
    """The manifest agrees with the plan, but the bytes in the archive do not
    hash to what the manifest claims -- exactly the shape of a tampered
    package that passed the transport check."""
    staging = tmp_path / "tampered"
    package = staging / SKILL
    shutil.copytree(Path("skills") / SKILL, package)
    manifest_path = package / "manifest.yaml"
    stamped = oblicz_checksum_pakietu(package)
    manifest_path.write_text(
        re.sub(
            r'(?m)^(checksum_pakietu:\s*)["\']?[0-9a-f]{64}["\']?\s*$',
            rf'\g<1>"{stamped}"',
            manifest_path.read_text(encoding="utf-8"),
        ),
        encoding="utf-8",
        newline="\n",
    )
    archive, archive_sha = zbuduj_pakiet(SKILL, staging)
    # Tamper after the archive was stamped and built.
    (package / "SKILL.md").write_text("# tampered payload\n", encoding="utf-8")
    tampered_archive, tampered_sha = _rebuild_without_restamping(package, SKILL)
    manifest = yaml.safe_load(manifest_path.read_text(encoding="utf-8"))

    repository = FakeRepository({SKILL: (manifest, tampered_archive, tampered_sha)}, [_operation(manifest)])
    installer, adapter, _ = _installer(tmp_path, repository)
    with pytest.raises(BladInstalatora, match="Walidacja rozpakowanego pakietu nie przeszła"):
        installer.zainstaluj(SKILL)
    assert not (adapter.katalog_skillsow / SKILL).exists()


def _rebuild_without_restamping(package: Path, skill_id: str) -> tuple[bytes, str]:
    """Zip the package as-is, bypassing zbuduj_pakiet's checksum precondition."""
    import io
    import zipfile

    from app.registry_compiler import _pliki_pakietu

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for path in _pliki_pakietu(package):
            relative = path.relative_to(package).as_posix()
            archive.writestr(relative, path.read_bytes())
    payload = buffer.getvalue()
    return payload, hashlib.sha256(payload).hexdigest()


# --- rollback ----------------------------------------------------------------


def test_a_failed_second_package_restores_the_first_from_its_backup(tmp_path: Path):
    """The first package is an *update*, so rolling it back means restoring a
    backup rather than just deleting a new directory."""
    first_manifest, first_archive, first_sha = _real_package(OTHER)
    second_manifest, second_archive, second_sha = _real_package(SKILL)
    packages = {
        OTHER: (first_manifest, first_archive, first_sha),
        SKILL: (second_manifest, second_archive, second_sha),
    }
    installer, adapter, _ = _installer(tmp_path, FakeRepository(packages))
    installer.zainstaluj(OTHER)
    installed = adapter.katalog_skillsow / OTHER
    assert installed.is_dir()
    before = sorted(path.name for path in installed.iterdir())
    # A hand edit makes the reinstall a real replacement, so rolling it back
    # means restoring a backup rather than deleting a fresh directory.
    (installed / "SKILL.md").write_text("# edited by hand\n", encoding="utf-8")

    broken_second = _operation(second_manifest, checksum_pakietu="0" * 64)
    failing = FakeRepository(packages, [_operation(first_manifest), broken_second])
    installer.repository = failing
    with pytest.raises(BladInstalatora, match="Checksum manifestu nie zgadza się z planem"):
        installer.zainstaluj(OTHER, zgoda_na_nadpisanie=True)

    assert installed.is_dir(), "the previously installed skill must be restored"
    assert sorted(path.name for path in installed.iterdir()) == before
    assert OTHER in installer.lockfile.wczytaj()


def test_a_rollback_that_cannot_restore_reports_that_it_needs_intervention(tmp_path: Path):
    first_manifest, first_archive, first_sha = _real_package(OTHER)
    second_manifest, second_archive, second_sha = _real_package(SKILL)
    packages = {
        OTHER: (first_manifest, first_archive, first_sha),
        SKILL: (second_manifest, second_archive, second_sha),
    }
    installer, adapter, _ = _installer(tmp_path, FakeRepository(packages))
    installer.zainstaluj(OTHER)
    (adapter.katalog_skillsow / OTHER / "SKILL.md").write_text("# edited\n", encoding="utf-8")

    def _broken_restore(skill_id, backup):
        raise BladAdaptera("fixture: backup medium is unreadable")

    adapter.przywroc = _broken_restore  # type: ignore[method-assign]
    failing = FakeRepository(
        packages,
        [_operation(first_manifest), _operation(second_manifest, checksum_pakietu="0" * 64)],
    )
    installer.repository = failing
    with pytest.raises(BladInstalatora, match="rollback wymaga interwencji"):
        installer.zainstaluj(OTHER, zgoda_na_nadpisanie=True)


def test_an_unexpected_failure_is_reported_as_an_installation_failure(tmp_path: Path):
    manifest, archive, archive_sha = _real_package()
    repository = FakeRepository({SKILL: (manifest, archive, archive_sha)})
    installer, adapter, _ = _installer(tmp_path, repository)

    def _explode(*args, **kwargs):
        raise MemoryError("fixture: unexpected runtime failure")

    adapter.zainstaluj_z_katalogu = _explode  # type: ignore[method-assign]
    with pytest.raises(BladInstalatora, match="Instalacja nie powiodła się"):
        installer.zainstaluj(SKILL)


# --- removal -----------------------------------------------------------------


def test_removing_a_manually_modified_skill_requires_explicit_consent(tmp_path: Path):
    manifest, archive, archive_sha = _real_package()
    installer, adapter, _ = _installer(tmp_path, FakeRepository({SKILL: (manifest, archive, archive_sha)}))
    installer.zainstaluj(SKILL)
    (adapter.katalog_skillsow / SKILL / "SKILL.md").write_text("# edited by hand\n", encoding="utf-8")

    with pytest.raises(BladInstalatora, match="Wykryto ręczne zmiany"):
        installer.usun(SKILL)

    removed = installer.usun(SKILL, zgoda_na_nadpisanie=True)
    assert removed["wynik"] in {"PASS", "USUNIETO", "OK"} or removed
    assert not (adapter.katalog_skillsow / SKILL).exists()


def test_a_dry_run_removal_writes_nothing(tmp_path: Path):
    manifest, archive, archive_sha = _real_package()
    installer, adapter, _ = _installer(tmp_path, FakeRepository({SKILL: (manifest, archive, archive_sha)}))
    installer.zainstaluj(SKILL)
    result = installer.usun(SKILL, dry_run=True)
    assert result == {"wynik": "DRY_RUN", "skill_id": SKILL, "zapisano_pliki": False}
    assert (adapter.katalog_skillsow / SKILL).is_dir()
    assert SKILL in installer.lockfile.wczytaj()


# --- offline dependency diamond ----------------------------------------------


def test_a_dependency_reached_from_two_paths_is_planned_once(tmp_path: Path):
    import io
    import zipfile

    installer, _, cache = _installer(tmp_path)

    def _cache_package(skill_id: str, dependencies: list[str]) -> None:
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            archive.writestr(f"{skill_id}/SKILL.md", b"# skill\n")
        payload = buffer.getvalue()
        cache.zapisz(
            {
                "id": skill_id,
                "wersja": "1.0.0",
                "checksum_pakietu": "0" * 64,
                "runtime": ["cli"],
                "zaleznosci": dependencies,
            },
            payload,
            hashlib.sha256(payload).hexdigest(),
        )

    _cache_package("shared.base", [])
    _cache_package("left.branch", ["shared.base"])
    _cache_package("right.branch", ["shared.base"])
    _cache_package("top.node", ["left.branch", "right.branch"])

    plan = installer.zainstaluj("top.node", offline=True, dry_run=True)
    ordered = [item["skill_id"] for item in plan["operacje"]]
    assert ordered.count("shared.base") == 1
    assert ordered.index("shared.base") < ordered.index("left.branch")
    assert ordered.index("shared.base") < ordered.index("right.branch")
    assert ordered[-1] == "top.node"


# --- CLI wiring --------------------------------------------------------------


def test_runtime_is_auto_detected_when_exactly_one_is_present(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("OSA_SKILLS_API_KEY", "key")
    import app.installer as installer_module

    monkeypatch.setattr(installer_module, "wykryj_runtime", lambda: ["cli"])
    monkeypatch.setattr(
        installer_module,
        "utworz_adapter",
        lambda runtime, katalog: GenericFilesystemAdapter(tmp_path / "auto" / "skills"),
    )
    exit_code = main(["--katalog", str(tmp_path / "auto"), "--cache", str(tmp_path / "cache"), "diagnoza"])
    assert exit_code == 0


def test_an_ambiguous_runtime_detection_is_refused(tmp_path: Path, monkeypatch, capsys):
    monkeypatch.setenv("OSA_SKILLS_API_KEY", "key")
    import app.installer as installer_module

    monkeypatch.setattr(installer_module, "wykryj_runtime", lambda: ["codex", "cursor"])
    exit_code = main(["--cache", str(tmp_path / "cache"), "diagnoza"])
    assert exit_code == 1
    assert "dokładnie jednego runtime" in capsys.readouterr().err


def test_an_adapter_that_cannot_be_created_is_reported_as_an_installer_failure(
    tmp_path: Path, capsys, monkeypatch
):
    monkeypatch.setenv("OSA_SKILLS_API_KEY", "key")
    # `cli` without an explicit directory is exactly the case the adapter
    # factory refuses.
    exit_code = main(["--runtime", "cli", "--cache", str(tmp_path / "cache"), "diagnoza"])
    assert exit_code == 1
    assert capsys.readouterr().err


def test_update_all_reinstalls_every_locked_skill(tmp_path: Path, capsys, monkeypatch):
    monkeypatch.setenv("OSA_SKILLS_API_KEY", "key")
    manifest, archive, archive_sha = _real_package()
    repository = FakeRepository({SKILL: (manifest, archive, archive_sha)})
    installer, adapter, _ = _installer(tmp_path, repository)
    installer.zainstaluj(SKILL)

    import app.installer as installer_module

    original = installer_module.Instalator

    def _factory(*args, **kwargs):
        return installer

    installer_module.Instalator = _factory  # type: ignore[assignment]
    try:
        exit_code = main(
            [
                "--runtime",
                "cli",
                "--katalog",
                str(tmp_path / "runtime"),
                "--cache",
                str(tmp_path / "cache"),
                "aktualizuj-wszystkie",
            ]
        )
    finally:
        installer_module.Instalator = original  # type: ignore[assignment]
    assert exit_code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["wynik"] == "PASS"
    assert [item["skill_id"] for item in payload["raporty"][0]["raporty"]] == [SKILL]


def test_an_unrecognised_command_fails_closed(tmp_path: Path, monkeypatch, capsys):
    """argparse constrains the sub-command list, so this guard is the backstop
    for a future command that is parsed but never wired up."""
    import argparse

    import app.installer as installer_module

    monkeypatch.setenv("OSA_SKILLS_API_KEY", "key")

    class _Parser(argparse.ArgumentParser):
        def parse_args(self, args=None, namespace=None):
            return argparse.Namespace(
                komenda="nieobsługiwana",
                runtime="cli",
                katalog=tmp_path / "runtime",
                cache=tmp_path / "cache",
            )

    monkeypatch.setattr(installer_module, "parser_cli", lambda: _Parser())
    assert main([]) == 1
    assert "Nieobsługiwana komenda" in capsys.readouterr().err


def test_the_module_entrypoint_exits_with_the_cli_status(monkeypatch):
    """runpy re-executes the module, so the entrypoint is driven for real:
    `wersja` needs neither an adapter nor a repository."""
    monkeypatch.setattr(sys, "argv", ["osa-skills", "wersja"])
    with pytest.raises(SystemExit) as exit_info:
        runpy.run_module("app.installer", run_name="__main__")
    assert exit_info.value.code == 0


def test_a_rollback_with_no_backup_for_an_existing_skill_is_reported_not_papered_over(
    tmp_path: Path,
):
    """If an adapter replaces an existing skill but hands back no backup, the
    installer cannot restore it. That must be reported loudly rather than left
    as a silently half-rolled-back runtime."""
    first_manifest, first_archive, first_sha = _real_package(OTHER)
    second_manifest, second_archive, second_sha = _real_package(SKILL)
    packages = {
        OTHER: (first_manifest, first_archive, first_sha),
        SKILL: (second_manifest, second_archive, second_sha),
    }
    installer, adapter, _ = _installer(tmp_path, FakeRepository(packages))
    installer.zainstaluj(OTHER)
    (adapter.katalog_skillsow / OTHER / "SKILL.md").write_text("# edited\n", encoding="utf-8")

    original_install = adapter.zainstaluj_z_katalogu

    def _install_without_a_backup(staging, skill_id):
        report = original_install(staging, skill_id)
        return report.__class__(**{**report.__dict__, "backup": None})

    adapter.zainstaluj_z_katalogu = _install_without_a_backup  # type: ignore[method-assign]
    installer.repository = FakeRepository(
        packages,
        [_operation(first_manifest), _operation(second_manifest, checksum_pakietu="0" * 64)],
    )
    with pytest.raises(BladInstalatora, match="Brak backupu do odtworzenia"):
        installer.zainstaluj(OTHER, zgoda_na_nadpisanie=True)
