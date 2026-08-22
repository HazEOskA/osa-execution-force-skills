from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import stat
import sys
import tempfile
import zipfile
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from io import BytesIO
from pathlib import Path, PurePosixPath
from typing import Any, Protocol

import httpx

from app.adapters import BladAdaptera, RuntimeAdapter, utworz_adapter, wykryj_runtime
from app.polish_cli import PolskiParserArgumentow
from app.registry_compiler import (
    WZOR_ID,
    WZOR_SHA256,
    WZOR_WERSJI,
    oblicz_checksum_pakietu,
    wczytaj_manifest,
)

WERSJA_INSTALATORA = "1.0.0"
MAKSYMALNY_ROZMIAR_ARCHIWUM = 10 * 1024 * 1024
MAKSYMALNY_ROZMIAR_ROZPAKOWANY = 50 * 1024 * 1024
MAKSYMALNA_LICZBA_PLIKOW = 500


class BladInstalatora(ValueError):
    """Bezpiecznie prezentowany błąd instalatora."""


class RepozytoriumProtokol(Protocol):
    zrodlo: str

    def lista(self) -> list[dict[str, Any]]: ...

    def pokaz(self, skill_id: str) -> dict[str, Any]: ...

    def manifest(self, skill_id: str) -> dict[str, Any]: ...

    def plan(self, skill_id: str, runtime: str, wersja: str | None) -> dict[str, Any]: ...

    def download(self, skill_id: str) -> tuple[bytes, str]: ...


class RepozytoriumHttp:
    def __init__(self, base_url: str, api_key: str, timeout: float = 30.0) -> None:
        self.zrodlo = base_url.rstrip("/")
        self._client = httpx.Client(
            base_url=self.zrodlo,
            headers={"Authorization": f"Bearer {api_key}"},
            timeout=timeout,
        )

    def _json(self, method: str, path: str, **kwargs) -> Any:
        try:
            response = self._client.request(method, path, **kwargs)
            response.raise_for_status()
            return response.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise BladInstalatora(f"Backend odrzucił operację {path}: {exc}") from exc

    def lista(self) -> list[dict[str, Any]]:
        return self._json("GET", "/api/v1/skills")

    def pokaz(self, skill_id: str) -> dict[str, Any]:
        _sprawdz_skill_id(skill_id)
        return self._json("GET", f"/api/v1/skills/{skill_id}")

    def manifest(self, skill_id: str) -> dict[str, Any]:
        _sprawdz_skill_id(skill_id)
        return self._json("GET", f"/api/v1/skills/{skill_id}/manifest")

    def plan(self, skill_id: str, runtime: str, wersja: str | None) -> dict[str, Any]:
        payload = {"skill_id": skill_id, "runtime": runtime}
        if wersja is not None:
            payload["wersja"] = wersja
        return self._json("POST", "/api/v1/install/plan", json=payload)

    def download(self, skill_id: str) -> tuple[bytes, str]:
        _sprawdz_skill_id(skill_id)
        try:
            response = self._client.get(f"/api/v1/skills/{skill_id}/download")
            response.raise_for_status()
        except httpx.HTTPError as exc:
            raise BladInstalatora(f"Nie można pobrać pakietu {skill_id}: {exc}") from exc
        archive_sha = response.headers.get("X-Package-SHA256")
        if archive_sha is None or not WZOR_SHA256.fullmatch(archive_sha):
            raise BladInstalatora("Backend nie zwrócił poprawnego SHA-256 archiwum")
        return response.content, archive_sha


@dataclass(frozen=True)
class WpisLock:
    skill_id: str
    wersja: str
    checksum: str
    czas_instalacji: str
    zrodlo: str
    runtime: str
    sciezka_instalacji: str
    zaleznosci: list[str]
    wynik_walidacji: str
    pliki: list[str]


class Lockfile:
    def __init__(self, path: Path) -> None:
        self.path = path

    def wczytaj(self) -> dict[str, WpisLock]:
        if not self.path.exists():
            return {}
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            if raw.get("schema_version") != "1.0" or not isinstance(raw.get("skills"), dict):
                raise ValueError("niepoprawny schema lockfile")
            return {skill_id: WpisLock(**value) for skill_id, value in raw["skills"].items()}
        except (OSError, TypeError, ValueError, json.JSONDecodeError) as exc:
            raise BladInstalatora(f"Nie można odczytać lockfile: {exc}") from exc

    def zapisz(self, entries: dict[str, WpisLock]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "schema_version": "1.0",
            "skills": {skill_id: asdict(entries[skill_id]) for skill_id in sorted(entries)},
        }
        temporary = self.path.with_suffix(f"{self.path.suffix}.tmp")
        temporary.write_text(
            json.dumps(payload, ensure_ascii=False, sort_keys=True, indent=2) + "\n",
            encoding="utf-8",
        )
        temporary.replace(self.path)


@dataclass(frozen=True)
class WpisCache:
    manifest: dict[str, Any]
    archive: bytes
    archive_sha: str


class CachePakietow:
    def __init__(self, root: Path) -> None:
        self.root = root.expanduser().resolve()

    def _katalog(self, skill_id: str, wersja: str) -> Path:
        _sprawdz_skill_id(skill_id)
        if not WZOR_WERSJI.fullmatch(wersja):
            raise BladInstalatora("Niepoprawna wersja SemVer cache")
        return self.root / skill_id / wersja

    def zapisz(self, manifest: dict[str, Any], archive: bytes, archive_sha: str) -> None:
        if hashlib.sha256(archive).hexdigest() != archive_sha:
            raise BladInstalatora("Nie można zapisać cache z błędnym SHA-256")
        katalog = self._katalog(manifest["id"], manifest["wersja"])
        katalog.mkdir(parents=True, exist_ok=True)
        archive_path = katalog / "pakiet.zip"
        metadata_path = katalog / "meta.json"
        temporary_archive = archive_path.with_suffix(".zip.tmp")
        temporary_metadata = metadata_path.with_suffix(".json.tmp")
        temporary_archive.write_bytes(archive)
        temporary_metadata.write_text(
            json.dumps(
                {"manifest": manifest, "sha256_archiwum": archive_sha},
                ensure_ascii=False,
                sort_keys=True,
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )
        temporary_archive.replace(archive_path)
        temporary_metadata.replace(metadata_path)

    def pobierz(self, skill_id: str, wersja: str | None = None) -> WpisCache:
        _sprawdz_skill_id(skill_id)
        if wersja is None:
            skill_root = self.root / skill_id
            versions = (
                sorted(
                    (path.name for path in skill_root.iterdir() if path.is_dir()),
                    key=_semver_tuple,
                    reverse=True,
                )
                if skill_root.is_dir()
                else []
            )
            if not versions:
                raise BladInstalatora(f"Brak skilla w cache offline: {skill_id}")
            wersja = versions[0]
        katalog = self._katalog(skill_id, wersja)
        try:
            metadata = json.loads((katalog / "meta.json").read_text(encoding="utf-8"))
            archive = (katalog / "pakiet.zip").read_bytes()
            archive_sha = metadata["sha256_archiwum"]
            if hashlib.sha256(archive).hexdigest() != archive_sha:
                raise ValueError("checksum archiwum cache jest niezgodny")
            return WpisCache(metadata["manifest"], archive, archive_sha)
        except (OSError, KeyError, TypeError, ValueError, json.JSONDecodeError) as exc:
            raise BladInstalatora(f"Cache pakietu jest niepoprawny: {exc}") from exc


def _sprawdz_skill_id(skill_id: str) -> None:
    if not WZOR_ID.fullmatch(skill_id):
        raise BladInstalatora("Niepoprawny identyfikator skilla")


def _semver_tuple(value: str) -> tuple[int, int, int, str]:
    if not WZOR_WERSJI.fullmatch(value):
        return (-1, -1, -1, value)
    core, _, suffix = value.partition("-")
    major, minor, patch = (int(part) for part in core.split("."))
    return (major, minor, patch, suffix)


def _bezpiecznie_rozpakuj(archive: bytes, destination: Path) -> None:
    if len(archive) > MAKSYMALNY_ROZMIAR_ARCHIWUM:
        raise BladInstalatora("Pakiet przekracza maksymalny rozmiar archiwum")
    try:
        with zipfile.ZipFile(BytesIO(archive)) as source:
            infos = source.infolist()
            if len(infos) > MAKSYMALNA_LICZBA_PLIKOW:
                raise BladInstalatora("Pakiet zawiera zbyt wiele plików")
            if sum(info.file_size for info in infos) > MAKSYMALNY_ROZMIAR_ROZPAKOWANY:
                raise BladInstalatora("Pakiet przekracza limit po rozpakowaniu")
            for info in infos:
                raw_name = info.orig_filename
                name = info.filename
                path = PurePosixPath(name)
                mode = info.external_attr >> 16
                if (
                    not raw_name
                    or "\\" in raw_name
                    or path.is_absolute()
                    or ".." in path.parts
                    or stat.S_ISLNK(mode)
                ):
                    raise BladInstalatora(f"Niebezpieczna ścieżka w ZIP: {raw_name}")
                if info.is_dir():
                    continue
                target = destination.joinpath(*path.parts)
                target.parent.mkdir(parents=True, exist_ok=True)
                with source.open(info) as input_file, target.open("xb") as output_file:
                    shutil.copyfileobj(input_file, output_file)
    except (OSError, zipfile.BadZipFile) as exc:
        raise BladInstalatora(f"Nie można bezpiecznie rozpakować ZIP: {exc}") from exc


class Instalator:
    def __init__(
        self,
        repository: RepozytoriumProtokol | None,
        adapter: RuntimeAdapter,
        cache: CachePakietow,
    ) -> None:
        self.repository = repository
        self.adapter = adapter
        self.cache = cache
        self.lockfile = Lockfile(adapter.katalog_skillsow / "osa-skills.lock.json")

    def _plan_offline(self, skill_id: str, wersja: str | None) -> tuple[list[dict], dict[str, WpisCache]]:
        packages: dict[str, WpisCache] = {}
        ordered: list[dict] = []
        visiting: set[str] = set()

        def visit(current_id: str, current_version: str | None = None) -> None:
            if current_id in packages:
                return
            if current_id in visiting:
                raise BladInstalatora("Cache offline zawiera cykliczną zależność")
            visiting.add(current_id)
            cached = self.cache.pobierz(current_id, current_version)
            if self.adapter.runtime_id not in cached.manifest["runtime"]:
                raise BladInstalatora(f"Runtime nie jest wspierany przez {current_id}")
            for dependency in sorted(cached.manifest.get("zaleznosci", [])):
                visit(dependency)
            visiting.remove(current_id)
            packages[current_id] = cached
            ordered.append(
                {
                    "skill_id": current_id,
                    "wersja": cached.manifest["wersja"],
                    "checksum_pakietu": cached.manifest["checksum_pakietu"],
                }
            )

        visit(skill_id, wersja)
        return ordered, packages

    def zainstaluj(
        self,
        skill_id: str,
        *,
        wersja: str | None = None,
        dry_run: bool = False,
        offline: bool = False,
        zgoda_na_nadpisanie: bool = False,
    ) -> dict[str, Any]:
        _sprawdz_skill_id(skill_id)
        if offline:
            operations, cached_packages = self._plan_offline(skill_id, wersja)
            source = "cache-offline"
        else:
            if self.repository is None:
                raise BladInstalatora("Brak połączenia z backendem skillsów")
            plan = self.repository.plan(skill_id, self.adapter.runtime_id, wersja)
            operations = plan["operacje"]
            cached_packages = {}
            source = self.repository.zrodlo
        if dry_run:
            return {
                "wynik": "DRY_RUN",
                "runtime": self.adapter.runtime_id,
                "operacje": operations,
                "zapisano_pliki": False,
            }

        original_entries = self.lockfile.wczytaj()
        entries = dict(original_entries)
        completed: list[tuple[str, str | None, bool]] = []
        reports: list[dict[str, Any]] = []
        try:
            for operation in operations:
                current_id = operation["skill_id"]
                expected_checksum = operation["checksum_pakietu"]
                existing = entries.get(current_id)
                manual_changes = False
                if existing is not None:
                    try:
                        self.adapter.sprawdz(current_id, existing.checksum)
                    except BladAdaptera as exc:
                        if not zgoda_na_nadpisanie:
                            raise BladInstalatora(
                                f"Wykryto ręczne zmiany w {current_id}; wymagana jawna zgoda"
                            ) from exc
                        manual_changes = True
                    if (
                        not manual_changes
                        and existing.wersja == operation["wersja"]
                        and existing.checksum == expected_checksum
                    ):
                        reports.append({"skill_id": current_id, "wynik": "BRAK_ZMIAN"})
                        continue

                if offline:
                    cached = cached_packages[current_id]
                    manifest = cached.manifest
                    archive, archive_sha = cached.archive, cached.archive_sha
                else:
                    assert self.repository is not None
                    manifest = self.repository.manifest(current_id)
                    archive, archive_sha = self.repository.download(current_id)
                    if hashlib.sha256(archive).hexdigest() != archive_sha:
                        raise BladInstalatora(f"SHA-256 archiwum {current_id} jest niezgodny")
                    self.cache.zapisz(manifest, archive, archive_sha)

                if manifest["id"] != current_id or manifest["wersja"] != operation["wersja"]:
                    raise BladInstalatora(f"Manifest pobranego pakietu nie zgadza się z planem: {current_id}")
                if manifest["checksum_pakietu"] != expected_checksum:
                    raise BladInstalatora(f"Checksum manifestu nie zgadza się z planem: {current_id}")

                self.adapter.katalog_skillsow.parent.mkdir(parents=True, exist_ok=True)
                staging_root = Path(
                    tempfile.mkdtemp(
                        prefix=".osa-staging-",
                        dir=self.adapter.katalog_skillsow.parent,
                    )
                )
                staging = staging_root / current_id
                staging.mkdir()
                try:
                    _bezpiecznie_rozpakuj(archive, staging)
                    package_manifest = wczytaj_manifest(staging)
                    checksum = oblicz_checksum_pakietu(staging)
                    if package_manifest.id != current_id or checksum != expected_checksum:
                        raise BladInstalatora(f"Walidacja rozpakowanego pakietu nie przeszła: {current_id}")
                    report = self.adapter.zainstaluj_z_katalogu(staging, current_id)
                finally:
                    if staging_root.exists():
                        shutil.rmtree(staging_root)

                completed.append((current_id, report.backup, existing is None))
                entry = WpisLock(
                    skill_id=current_id,
                    wersja=manifest["wersja"],
                    checksum=expected_checksum,
                    czas_instalacji=datetime.now(UTC).isoformat(),
                    zrodlo=source,
                    runtime=self.adapter.runtime_id,
                    sciezka_instalacji=report.sciezka,
                    zaleznosci=manifest.get("zaleznosci", []),
                    wynik_walidacji="PASS",
                    pliki=self.adapter.lista_plikow(current_id),
                )
                entries[current_id] = entry
                reports.append(report.jako_dict())

            self.lockfile.zapisz(entries)
        except Exception as exc:
            for current_id, backup, was_new in reversed(completed):
                try:
                    if self.adapter.sciezka_skilla(current_id).exists():
                        self.adapter.odinstaluj(current_id)
                    if backup is not None:
                        self.adapter.przywroc(current_id, Path(backup))
                    elif not was_new:
                        raise BladInstalatora(f"Brak backupu do odtworzenia {current_id}")
                except BladAdaptera as rollback_exc:
                    raise BladInstalatora(
                        f"Instalacja nie powiodła się, a rollback wymaga interwencji: {rollback_exc}"
                    ) from exc
            self.lockfile.zapisz(original_entries)
            if isinstance(exc, BladInstalatora):
                raise
            raise BladInstalatora(f"Instalacja nie powiodła się: {exc}") from exc
        return {"wynik": "PASS", "runtime": self.adapter.runtime_id, "raporty": reports}

    def usun(
        self,
        skill_id: str,
        *,
        dry_run: bool = False,
        zgoda_na_nadpisanie: bool = False,
    ) -> dict[str, Any]:
        entries = self.lockfile.wczytaj()
        entry = entries.get(skill_id)
        if entry is None:
            raise BladInstalatora(f"Skill nie jest zapisany w lockfile: {skill_id}")
        try:
            self.adapter.sprawdz(skill_id, entry.checksum)
        except BladAdaptera as exc:
            if not zgoda_na_nadpisanie:
                raise BladInstalatora("Wykryto ręczne zmiany; usunięcie wymaga jawnej zgody") from exc
        if dry_run:
            return {"wynik": "DRY_RUN", "skill_id": skill_id, "zapisano_pliki": False}
        report = self.adapter.odinstaluj(skill_id)
        del entries[skill_id]
        self.lockfile.zapisz(entries)
        return report.jako_dict()

    def sprawdz(self, skill_id: str) -> dict[str, Any]:
        entry = self.lockfile.wczytaj().get(skill_id)
        if entry is None:
            raise BladInstalatora(f"Skill nie jest zapisany w lockfile: {skill_id}")
        return self.adapter.sprawdz(skill_id, entry.checksum).jako_dict()

    def synchronizuj(self) -> dict[str, Any]:
        entries = self.lockfile.wczytaj()
        results = []
        for skill_id in sorted(entries):
            try:
                results.append(self.adapter.sprawdz(skill_id, entries[skill_id].checksum).jako_dict())
            except BladAdaptera as exc:
                results.append({"skill_id": skill_id, "wynik": "FAIL", "blad": str(exc)})
        return {
            "wynik": "PASS" if all(item["wynik"] == "PASS" for item in results) else "FAIL",
            "skillsy": results,
        }


def parser_cli() -> argparse.ArgumentParser:
    parser = PolskiParserArgumentow(prog="osa-skills", description="Instalator skillsów OsaTechGPT.")
    parser.add_argument("--runtime", choices=["codex", "claude-code", "cursor", "osa-runtime", "cli"])
    parser.add_argument("--katalog", type=Path, help="Jawny katalog skillsów runtime’u.")
    parser.add_argument("--cache", type=Path, help="Katalog cache offline.")
    commands = parser.add_subparsers(dest="komenda", required=True)
    commands.add_parser("lista", help="Pokaż skillsy dostępne w backendzie.")
    search = commands.add_parser("szukaj", help="Wyszukaj skill.")
    search.add_argument("fraza")
    show = commands.add_parser("pokaz", help="Pokaż szczegóły skilla.")
    show.add_argument("skill_id")
    for name in ("zainstaluj", "aktualizuj"):
        command = commands.add_parser(name, help=f"{name.capitalize()} wskazany skill.")
        command.add_argument("skill_id")
        command.add_argument("--wersja")
        command.add_argument("--dry-run", action="store_true")
        command.add_argument("--offline", action="store_true")
        command.add_argument("--zgoda-na-nadpisanie", action="store_true")
    commands.add_parser("aktualizuj-wszystkie", help="Aktualizuj wszystkie wpisy lockfile.")
    remove = commands.add_parser("usun", help="Przenieś instalację do odzyskiwalnego kosza.")
    remove.add_argument("skill_id")
    remove.add_argument("--dry-run", action="store_true")
    remove.add_argument("--zgoda-na-nadpisanie", action="store_true")
    check = commands.add_parser("sprawdz", help="Zweryfikuj zainstalowany skill.")
    check.add_argument("skill_id")
    commands.add_parser("diagnoza", help="Pokaż stan lokalnego instalatora.")
    commands.add_parser("synchronizuj", help="Zweryfikuj wszystkie wpisy lockfile.")
    commands.add_parser("wersja", help="Pokaż wersję instalatora.")
    return parser


def _adapter_z_argumentow(arguments) -> RuntimeAdapter:
    runtime = arguments.runtime
    if runtime is None:
        detected = wykryj_runtime()
        if len(detected) != 1:
            raise BladInstalatora(
                "Nie wykryto dokładnie jednego runtime’u; użyj --runtime i opcjonalnie --katalog"
            )
        runtime = detected[0]
    try:
        return utworz_adapter(runtime, arguments.katalog)
    except BladAdaptera as exc:
        raise BladInstalatora(str(exc)) from exc


def _repo_z_env(wymagane: bool = True) -> RepozytoriumHttp | None:
    api_key = os.environ.get("OSA_SKILLS_API_KEY")
    if not api_key:
        if wymagane:
            raise BladInstalatora("Brak zmiennej środowiskowej OSA_SKILLS_API_KEY")
        return None
    return RepozytoriumHttp(os.environ.get("OSA_SKILLS_API_URL", "http://127.0.0.1:8643"), api_key)


def main(argv: list[str] | None = None) -> int:
    arguments = parser_cli().parse_args(argv)
    try:
        if arguments.komenda == "wersja":
            result: Any = {"osa-skills": WERSJA_INSTALATORA}
        elif arguments.komenda in {"lista", "szukaj", "pokaz"}:
            repository = _repo_z_env()
            assert repository is not None
            if arguments.komenda == "lista":
                result = repository.lista()
            elif arguments.komenda == "pokaz":
                result = repository.pokaz(arguments.skill_id)
            else:
                phrase = arguments.fraza.casefold()
                result = [
                    skill
                    for skill in repository.lista()
                    if phrase in " ".join([skill["id"], skill["nazwa"], skill["opis"]]).casefold()
                ]
        else:
            adapter = _adapter_z_argumentow(arguments)
            cache = CachePakietow(
                arguments.cache
                or Path(os.environ.get("OSA_SKILLS_CACHE_DIR", Path.home() / ".cache" / "osa-skills"))
            )
            repository = _repo_z_env(
                wymagane=not getattr(arguments, "offline", False)
                and arguments.komenda not in {"usun", "sprawdz", "diagnoza", "synchronizuj"}
            )
            installer = Instalator(repository, adapter, cache)
            if arguments.komenda in {"zainstaluj", "aktualizuj"}:
                result = installer.zainstaluj(
                    arguments.skill_id,
                    wersja=arguments.wersja,
                    dry_run=arguments.dry_run,
                    offline=arguments.offline,
                    zgoda_na_nadpisanie=arguments.zgoda_na_nadpisanie,
                )
            elif arguments.komenda == "usun":
                result = installer.usun(
                    arguments.skill_id,
                    dry_run=arguments.dry_run,
                    zgoda_na_nadpisanie=arguments.zgoda_na_nadpisanie,
                )
            elif arguments.komenda == "sprawdz":
                result = installer.sprawdz(arguments.skill_id)
            elif arguments.komenda == "synchronizuj":
                result = installer.synchronizuj()
            elif arguments.komenda == "diagnoza":
                result = {
                    "wynik": "PASS",
                    "runtime": adapter.runtime_id,
                    "katalog": str(adapter.katalog_skillsow),
                    "runtime_wykryty": adapter.wykryj(),
                    "liczba_instalacji": len(installer.lockfile.wczytaj()),
                }
            elif arguments.komenda == "aktualizuj-wszystkie":
                reports = []
                for skill_id in sorted(installer.lockfile.wczytaj()):
                    reports.append(installer.zainstaluj(skill_id))
                result = {"wynik": "PASS", "raporty": reports}
            else:
                raise BladInstalatora("Nieobsługiwana komenda")
        print(json.dumps(result, ensure_ascii=False, indent=2, default=str))
        return 0
    except (BladAdaptera, BladInstalatora) as exc:
        print(json.dumps({"wynik": "FAIL", "blad": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
