from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from app.registry_compiler import WZOR_ID, oblicz_checksum_pakietu


class BladAdaptera(ValueError):
    """Błąd bezpiecznej operacji adaptera runtime’u."""


@dataclass(frozen=True)
class RaportAdaptera:
    wynik: str
    runtime: str
    skill_id: str
    sciezka: str
    checksum: str | None = None
    backup: str | None = None
    odzyskiwalny: bool = True
    integration_level: str = "FILESYSTEM_PACKAGE_INSTALLATION"
    behavioral_integration_verified: bool = False

    def jako_dict(self) -> dict[str, str | bool | None]:
        return {
            "wynik": self.wynik,
            "runtime": self.runtime,
            "skill_id": self.skill_id,
            "sciezka": self.sciezka,
            "checksum": self.checksum,
            "backup": self.backup,
            "odzyskiwalny": self.odzyskiwalny,
            "integration_level": self.integration_level,
            "behavioral_integration_verified": self.behavioral_integration_verified,
        }


class RuntimeAdapter:
    runtime_id = "generic-filesystem"

    def __init__(self, katalog_skillsow: Path) -> None:
        self.katalog_skillsow = katalog_skillsow.expanduser().resolve()

    def wykryj(self) -> bool:
        return self.katalog_skillsow.is_dir()

    def _skill_id(self, skill_id: str) -> str:
        if not WZOR_ID.fullmatch(skill_id):
            raise BladAdaptera("Niepoprawny identyfikator skilla")
        return skill_id

    def sciezka_skilla(self, skill_id: str) -> Path:
        skill_id = self._skill_id(skill_id)
        target = (self.katalog_skillsow / skill_id).resolve()
        if target.parent != self.katalog_skillsow:
            raise BladAdaptera("Docelowa ścieżka wychodzi poza katalog runtime’u")
        return target

    def sprawdz(self, skill_id: str, oczekiwany_checksum: str | None = None) -> RaportAdaptera:
        target = self.sciezka_skilla(skill_id)
        if not target.is_dir():
            raise BladAdaptera(f"Skill nie jest zainstalowany: {skill_id}")
        if not (target / "SKILL.md").is_file() or not (target / "manifest.yaml").is_file():
            raise BladAdaptera(f"Instalacja skilla jest niekompletna: {skill_id}")
        checksum = oblicz_checksum_pakietu(target)
        if oczekiwany_checksum is not None and checksum != oczekiwany_checksum:
            raise BladAdaptera(f"Checksum zainstalowanego skilla jest niezgodny: {skill_id}")
        return RaportAdaptera(
            wynik="PASS",
            runtime=self.runtime_id,
            skill_id=skill_id,
            sciezka=str(target),
            checksum=checksum,
        )

    def lista_plikow(self, skill_id: str) -> list[str]:
        target = self.sciezka_skilla(skill_id)
        if not target.is_dir():
            return []
        return sorted(path.relative_to(target).as_posix() for path in target.rglob("*") if path.is_file())

    def zainstaluj_z_katalogu(self, source: Path, skill_id: str) -> RaportAdaptera:
        target = self.sciezka_skilla(skill_id)
        if not source.is_dir():
            raise BladAdaptera("Brak przygotowanego katalogu instalacji")
        if not (source / "SKILL.md").is_file() or not (source / "manifest.yaml").is_file():
            raise BladAdaptera("Pakiet nie zawiera SKILL.md i manifest.yaml")

        self.katalog_skillsow.mkdir(parents=True, exist_ok=True)
        backup: Path | None = None
        if target.exists():
            backup_root = self.katalog_skillsow.parent / ".osa-skills-backups"
            backup_root.mkdir(parents=True, exist_ok=True)
            backup = backup_root / f"{skill_id}-{uuid4().hex}"
            target.replace(backup)
        try:
            source.replace(target)
        except OSError as exc:
            if backup is not None and backup.exists() and not target.exists():
                backup.replace(target)
            raise BladAdaptera(f"Instalacja atomowa nie powiodła się: {exc}") from exc

        checksum = oblicz_checksum_pakietu(target)
        return RaportAdaptera(
            wynik="PASS",
            runtime=self.runtime_id,
            skill_id=skill_id,
            sciezka=str(target),
            checksum=checksum,
            backup=str(backup) if backup is not None else None,
        )

    def odinstaluj(self, skill_id: str) -> RaportAdaptera:
        target = self.sciezka_skilla(skill_id)
        if not target.is_dir():
            raise BladAdaptera(f"Skill nie jest zainstalowany: {skill_id}")
        trash_root = self.katalog_skillsow.parent / ".osa-skills-trash"
        trash_root.mkdir(parents=True, exist_ok=True)
        timestamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
        trash = trash_root / f"{skill_id}-{timestamp}-{uuid4().hex}"
        target.replace(trash)
        return RaportAdaptera(
            wynik="PASS",
            runtime=self.runtime_id,
            skill_id=skill_id,
            sciezka=str(target),
            backup=str(trash),
            odzyskiwalny=True,
        )

    def przywroc(self, skill_id: str, backup: Path) -> RaportAdaptera:
        target = self.sciezka_skilla(skill_id)
        backup = backup.expanduser().resolve()
        allowed_roots = {
            (self.katalog_skillsow.parent / ".osa-skills-backups").resolve(),
            (self.katalog_skillsow.parent / ".osa-skills-trash").resolve(),
        }
        if backup.parent not in allowed_roots or not backup.is_dir():
            raise BladAdaptera("Backup nie należy do kontrolowanego katalogu adaptera")
        if target.exists():
            raise BladAdaptera("Nie można przywrócić backupu na istniejącą instalację")
        backup.replace(target)
        return self.sprawdz(skill_id)


class CodexAdapter(RuntimeAdapter):
    runtime_id = "codex"


class ClaudeCodeAdapter(RuntimeAdapter):
    runtime_id = "claude-code"


class CursorAdapter(RuntimeAdapter):
    runtime_id = "cursor"


class OsaRuntimeAdapter(RuntimeAdapter):
    runtime_id = "osa-runtime"


class GenericFilesystemAdapter(RuntimeAdapter):
    runtime_id = "cli"


def domyslny_katalog(runtime: str, home: Path | None = None) -> Path:
    home = (home or Path.home()).expanduser()
    roots = {
        "codex": Path(os.environ.get("CODEX_HOME", home / ".codex")) / "skills",
        "claude-code": Path(os.environ.get("CLAUDE_CONFIG_DIR", home / ".claude")) / "skills",
        "cursor": Path(os.environ.get("CURSOR_HOME", home / ".cursor")) / "skills",
        "osa-runtime": Path(os.environ.get("OSA_RUNTIME_HOME", home / ".osa-runtime")) / "skills",
    }
    if runtime not in roots:
        raise BladAdaptera("Runtime cli wymaga jawnego katalogu docelowego")
    return roots[runtime]


def utworz_adapter(
    runtime: str,
    katalog: Path | None = None,
    *,
    home: Path | None = None,
) -> RuntimeAdapter:
    adaptery = {
        "codex": CodexAdapter,
        "claude-code": ClaudeCodeAdapter,
        "cursor": CursorAdapter,
        "osa-runtime": OsaRuntimeAdapter,
        "cli": GenericFilesystemAdapter,
    }
    adapter_class = adaptery.get(runtime)
    if adapter_class is None:
        raise BladAdaptera(f"Nieznany runtime: {runtime}")
    if katalog is None:
        katalog = domyslny_katalog(runtime, home)
    return adapter_class(katalog)


def wykryj_runtime(home: Path | None = None) -> list[str]:
    wykryte = []
    for runtime in ("codex", "claude-code", "cursor", "osa-runtime"):
        if utworz_adapter(runtime, home=home).wykryj():
            wykryte.append(runtime)
    return wykryte
