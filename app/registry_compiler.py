from __future__ import annotations

import hashlib
import hmac
import io
import json
import re
import zipfile
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path, PurePosixPath
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

Permission = Literal["GREEN", "YELLOW", "RED", "BLACK"]
StatusSkilla = Literal["aktywny", "wycofywany", "roboczy"]
Runtime = Literal["codex", "claude-code", "cursor", "osa-runtime", "cli"]
SystemOperacyjny = Literal["windows", "linux", "macos"]
TypDanych = Literal["sciezka", "tekst", "markdown", "json", "liczba", "bool"]

DOZWOLONE_PLIKI_GLOWNE = {"SKILL.md", "manifest.yaml", "contract.v2.yaml"}
DOZWOLONE_KATALOGI = {"prompts", "procedures", "templates", "scripts", "examples", "tests"}
WZOR_ID = re.compile(r"^[a-z0-9]+(?:[.-][a-z0-9]+)*$")
WZOR_WERSJI = re.compile(r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)(?:-[0-9A-Za-z.-]+)?$")
WZOR_SHA256 = re.compile(r"^[0-9a-f]{64}$")
ZEROWY_SHA256 = "0" * 64


class RegistryError(ValueError):
    """Błąd kontraktu registry lub pakietu skilla."""


class ZmiennaSrodowiskowa(BaseModel):
    model_config = ConfigDict(extra="forbid")

    nazwa: str = Field(pattern=r"^[A-Z][A-Z0-9_]*$")
    wymagane: bool = True
    sekret: bool = False
    opis: str = Field(min_length=3)


class PoleDanych(BaseModel):
    model_config = ConfigDict(extra="forbid")

    nazwa: str = Field(pattern=r"^[a-z][a-z0-9_]*$")
    typ: TypDanych
    wymagane: bool = True
    opis: str = Field(min_length=3)


class ManifestSkilla(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: Literal["1.0"]
    id: str
    nazwa: str = Field(min_length=3, max_length=120)
    opis: str = Field(min_length=12, max_length=500)
    wersja: str
    kategoria: str = Field(min_length=3, max_length=80)
    wlasciciel: str = Field(min_length=2, max_length=120)
    status: StatusSkilla
    jezyk: Literal["pl-PL"]
    runtime: list[Runtime] = Field(min_length=1)
    narzedzia: list[str]
    uprawnienie: Permission
    systemy_operacyjne: list[SystemOperacyjny] = Field(min_length=1)
    zmienne_srodowiskowe: list[ZmiennaSrodowiskowa]
    wejscia: list[PoleDanych] = Field(min_length=1)
    wyjscia: list[PoleDanych] = Field(min_length=1)
    warunki_wstepne: list[str] = Field(min_length=1)
    kryteria_zakonczenia: list[str] = Field(min_length=1)
    dowody: list[str] = Field(min_length=1)
    zabronione: list[str]
    rollback: list[str] = Field(min_length=1)
    zaleznosci: list[str]
    testy_kontraktowe: list[str] = Field(min_length=1)
    przyklady: list[str] = Field(min_length=1)
    checksum_pakietu: str
    data_aktualizacji: date

    @field_validator("id")
    @classmethod
    def poprawny_id(cls, value: str) -> str:
        if not WZOR_ID.fullmatch(value):
            raise ValueError("identyfikator skilla ma niepoprawny format")
        return value

    @field_validator("wersja")
    @classmethod
    def poprawna_wersja(cls, value: str) -> str:
        if not WZOR_WERSJI.fullmatch(value):
            raise ValueError("wersja skilla nie jest poprawnym SemVer")
        return value

    @field_validator("checksum_pakietu")
    @classmethod
    def poprawny_checksum(cls, value: str) -> str:
        if not WZOR_SHA256.fullmatch(value):
            raise ValueError("checksum pakietu nie jest poprawnym SHA-256")
        return value

    @field_validator(
        "runtime",
        "narzedzia",
        "systemy_operacyjne",
        "warunki_wstepne",
        "kryteria_zakonczenia",
        "dowody",
        "zabronione",
        "rollback",
        "zaleznosci",
        "testy_kontraktowe",
        "przyklady",
    )
    @classmethod
    def bez_duplikatow(cls, value: list[Any]) -> list[Any]:
        serializowane = [json.dumps(item, sort_keys=True, ensure_ascii=False) for item in value]
        if len(serializowane) != len(set(serializowane)):
            raise ValueError("lista nie może zawierać duplikatów")
        return value

    @model_validator(mode="after")
    def brak_konfliktu_rollback(self) -> ManifestSkilla:
        konflikt = sorted(set(self.zabronione) & set(self.rollback))
        if konflikt:
            raise ValueError(f"operacje zabronione kolidują z rollbackiem: {konflikt}")
        return self


@dataclass(frozen=True)
class PakietSkilla:
    katalog: Path
    manifest: ManifestSkilla
    checksum: str


@dataclass(frozen=True)
class Registry:
    skills: dict[str, dict[str, Any]]
    tools: dict[str, dict[str, Any]]
    pakiety: dict[str, PakietSkilla]
    checksum: str
    wersja: str
    wygenerowano: datetime

    def raport(self) -> dict[str, Any]:
        aktywne = sum(p.manifest.status == "aktywny" for p in self.pakiety.values())
        wycofywane = sum(p.manifest.status == "wycofywany" for p in self.pakiety.values())
        return {
            "poprawny": True,
            "liczba_skillsow": len(self.skills),
            "liczba_narzedzi": len(self.tools),
            "aktywne_skillsy": aktywne,
            "wycofywane_skillsy": wycofywane,
            "nieznane_referencje": [],
            "konflikty": [],
            "ostrzezenia": [],
            "checksum_registry": self.checksum,
            "wersja_registry": self.wersja,
            "czas_wygenerowania": self.wygenerowano.isoformat(),
        }


def _yaml(path: Path) -> dict[str, Any]:
    if not path.is_file():
        raise RegistryError(f"Brak wymaganego pliku: {path}")
    try:
        value = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, yaml.YAMLError) as exc:
        raise RegistryError(f"Nie można odczytać YAML {path}: {exc}") from exc
    if not isinstance(value, dict):
        raise RegistryError(f"Korzeń YAML musi być obiektem: {path}")
    return value


def _index(records: Any, kind: str) -> dict[str, dict[str, Any]]:
    if not isinstance(records, list) or not records:
        raise RegistryError(f"Lista {kind} nie może być pusta")
    result: dict[str, dict[str, Any]] = {}
    duplicates: set[str] = set()
    for item in records:
        if not isinstance(item, dict) or not isinstance(item.get("id"), str):
            raise RegistryError(f"Niepoprawny wpis: {kind}")
        if item["id"] in result:
            duplicates.add(item["id"])
        if item.get("permission") not in {"GREEN", "YELLOW", "RED", "BLACK"}:
            raise RegistryError(f"Niepoprawne uprawnienie: {item['id']}")
        result[item["id"]] = item
    if duplicates:
        raise RegistryError(f"Zduplikowane ID {kind}: {sorted(duplicates)}")
    return result


def _pliki_pakietu(katalog: Path) -> list[Path]:
    pliki = sorted(
        (path for path in katalog.rglob("*") if path.is_file()),
        key=lambda path: path.relative_to(katalog).as_posix(),
    )
    for path in pliki:
        relative = path.relative_to(katalog)
        if len(relative.parts) == 1:
            if relative.name not in DOZWOLONE_PLIKI_GLOWNE:
                raise RegistryError(f"Niedozwolony plik w katalogu skilla: {relative}")
        elif relative.parts[0] not in DOZWOLONE_KATALOGI:
            raise RegistryError(f"Niedozwolony katalog w pakiecie skilla: {relative.parts[0]}")
        if path.is_symlink():
            raise RegistryError(f"Dowiązania symboliczne są zabronione w pakiecie: {relative}")
    return pliki


def _kanoniczna_tresc(path: Path, relative: PurePosixPath) -> bytes:
    data = path.read_bytes()
    if relative.as_posix() == "manifest.yaml":
        text = data.decode("utf-8")
        text, replacements = re.subn(
            r'(?m)^(checksum_pakietu:\s*)["\']?[0-9a-f]{64}["\']?\s*$',
            rf'\g<1>"{ZEROWY_SHA256}"',
            text,
        )
        if replacements != 1:
            raise RegistryError("Manifest musi zawierać dokładnie jedno pole checksum_pakietu")
        data = text.encode("utf-8")
    return data


def oblicz_checksum_pakietu(katalog: Path) -> str:
    digest = hashlib.sha256()
    for path in _pliki_pakietu(katalog):
        relative = PurePosixPath(path.relative_to(katalog).as_posix())
        digest.update(relative.as_posix().encode("utf-8"))
        digest.update(b"\0")
        digest.update(_kanoniczna_tresc(path, relative))
        digest.update(b"\0")
    return digest.hexdigest()


def wczytaj_manifest(katalog: Path) -> ManifestSkilla:
    manifest_path = katalog / "manifest.yaml"
    skill_path = katalog / "SKILL.md"
    if not skill_path.is_file() or not skill_path.read_text(encoding="utf-8").strip():
        raise RegistryError(f"Brak niepustego SKILL.md: {katalog.name}")
    _pliki_pakietu(katalog)
    try:
        return ManifestSkilla.model_validate(_yaml(manifest_path))
    except ValidationError as exc:
        raise RegistryError(f"Niepoprawny manifest {katalog.name}: {exc}") from exc


def _sprawdz_zaleznosci(manifesty: dict[str, ManifestSkilla]) -> None:
    for skill_id, manifest in manifesty.items():
        unknown = sorted(set(manifest.zaleznosci) - set(manifesty))
        if unknown:
            raise RegistryError(f"Nieznane zależności skilla {skill_id}: {unknown}")

    odwiedzone: set[str] = set()
    stos: list[str] = []

    def visit(skill_id: str) -> None:
        if skill_id in stos:
            start = stos.index(skill_id)
            cykl = stos[start:] + [skill_id]
            raise RegistryError(f"Cykliczna zależność skillsów: {' -> '.join(cykl)}")
        if skill_id in odwiedzone:
            return
        stos.append(skill_id)
        for dependency in sorted(manifesty[skill_id].zaleznosci):
            visit(dependency)
        stos.pop()
        odwiedzone.add(skill_id)

    for skill_id in sorted(manifesty):
        visit(skill_id)


def _checksum_registry(
    version: str,
    skills: dict[str, dict[str, Any]],
    tools: dict[str, dict[str, Any]],
    pakiety: dict[str, PakietSkilla],
) -> str:
    source = {
        "wersja": version,
        "skills": [skills[key] for key in sorted(skills)],
        "tools": [tools[key] for key in sorted(tools)],
        "manifesty": [pakiety[key].manifest.model_dump(mode="json") for key in sorted(pakiety)],
    }
    encoded = json.dumps(source, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def compile_registry(
    directory: Path | None = None,
    skills_directory: Path | None = None,
    *,
    require_packages: bool | None = None,
) -> Registry:
    uzywa_domyslnego_registry = directory is None
    directory = directory or Path("registry")
    skills_directory = skills_directory or Path("skills")
    require_packages = uzywa_domyslnego_registry if require_packages is None else require_packages

    skills_source = _yaml(directory / "skills.registry.yaml")
    tools_source = _yaml(directory / "tools.registry.yaml")
    skills = _index(skills_source.get("skills"), "skillsów")
    tools = _index(tools_source.get("tools"), "narzędzi")
    unknown_tools = sorted(
        {tool for skill in skills.values() for tool in skill.get("tools", []) if tool not in tools}
    )
    if unknown_tools:
        raise RegistryError(f"Nieznane ID narzędzi: {unknown_tools}")
    for skill_id, skill in skills.items():
        conflict = sorted(set(skill.get("forbidden", [])) & set(skill.get("rollback", [])))
        if conflict:
            raise RegistryError(f"Konflikt forbidden/rollback w {skill_id}: {conflict}")

    pakiety: dict[str, PakietSkilla] = {}
    if require_packages:
        if not skills_directory.is_dir():
            raise RegistryError(f"Brak katalogu pakietów skillsów: {skills_directory}")
        katalogi = sorted(path for path in skills_directory.iterdir() if path.is_dir())
        manifesty: dict[str, ManifestSkilla] = {}
        for katalog in katalogi:
            manifest = wczytaj_manifest(katalog)
            # Duplicate identity is checked before the directory-name check on
            # purpose: two packages claiming the same skill id is a conflict
            # regardless of what they are called on disk, and checking the name
            # first would make this guard unreachable rather than redundant.
            if manifest.id in manifesty:
                raise RegistryError(f"Zduplikowany manifest skilla: {manifest.id}")
            if manifest.id != katalog.name:
                raise RegistryError(f"ID manifestu {manifest.id} nie zgadza się z katalogiem {katalog.name}")
            manifesty[manifest.id] = manifest

        missing = sorted(set(skills) - set(manifesty))
        extra = sorted(set(manifesty) - set(skills))
        if missing:
            raise RegistryError(f"Brak manifestów skillsów: {missing}")
        if extra:
            raise RegistryError(f"Manifesty bez wpisu w registry: {extra}")
        _sprawdz_zaleznosci(manifesty)

        for skill_id, manifest in manifesty.items():
            registry_skill = skills[skill_id]
            # The manifest is validated against the tool catalogue on its own
            # terms first. Comparing it to the registry entry beforehand would
            # mean a manifest naming an undeclared tool could only ever be
            # reported as a registry mismatch, hiding the real problem.
            unknown = sorted(set(manifest.narzedzia) - set(tools))
            if unknown:
                raise RegistryError(f"Nieznane narzędzia manifestu {skill_id}: {unknown}")
            if set(manifest.narzedzia) != set(registry_skill.get("tools", [])):
                raise RegistryError(f"Narzędzia manifestu nie zgadzają się z registry: {skill_id}")
            if manifest.uprawnienie != registry_skill.get("permission"):
                raise RegistryError(f"Uprawnienie manifestu nie zgadza się z registry: {skill_id}")
            checksum = oblicz_checksum_pakietu(skills_directory / skill_id)
            if not hmac_compare(manifest.checksum_pakietu, checksum):
                raise RegistryError(f"Błędny checksum pakietu {skill_id}: oczekiwano {checksum}")
            pakiety[skill_id] = PakietSkilla(
                katalog=skills_directory / skill_id,
                manifest=manifest,
                checksum=checksum,
            )

    version = str(skills_source.get("version", "1"))
    checksum = _checksum_registry(version, skills, tools, pakiety)
    return Registry(
        skills=skills,
        tools=tools,
        pakiety=pakiety,
        checksum=checksum,
        wersja=version,
        wygenerowano=datetime.now(UTC),
    )


def hmac_compare(left: str, right: str) -> bool:
    return hmac.compare_digest(left, right)


def zbuduj_pakiet(skill_id: str, skills_directory: Path | None = None) -> tuple[bytes, str]:
    skills_directory = skills_directory or Path("skills")
    katalog = skills_directory / skill_id
    manifest = wczytaj_manifest(katalog)
    checksum = oblicz_checksum_pakietu(katalog)
    if manifest.checksum_pakietu != checksum:
        raise RegistryError(f"Nie można pakować skilla z błędnym checksumem: {skill_id}")

    output = io.BytesIO()
    with zipfile.ZipFile(output, mode="w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        for path in _pliki_pakietu(katalog):
            relative = path.relative_to(katalog).as_posix()
            info = zipfile.ZipInfo(relative, date_time=(1980, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o100644 << 16
            info.create_system = 3
            archive.writestr(info, path.read_bytes())
    package = output.getvalue()
    return package, hashlib.sha256(package).hexdigest()
