from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator

from app.registry_compiler import WZOR_ID, WZOR_SHA256, WZOR_WERSJI, Registry

Runtime = Literal["codex", "claude-code", "cursor", "osa-runtime", "cli"]


class BladDystrybucji(ValueError):
    """Błąd bezpiecznego planowania lub weryfikacji instalacji."""


class PlanInstalacjiIn(BaseModel):
    skill_id: str
    runtime: Runtime
    wersja: str | None = None

    @field_validator("skill_id")
    @classmethod
    def poprawny_skill_id(cls, value: str) -> str:
        if not WZOR_ID.fullmatch(value):
            raise ValueError("Niepoprawny identyfikator skilla")
        return value

    @field_validator("wersja")
    @classmethod
    def poprawna_wersja(cls, value: str | None) -> str | None:
        if value is not None and not WZOR_WERSJI.fullmatch(value):
            raise ValueError("Niepoprawna wersja SemVer")
        return value


class WeryfikacjaInstalacjiIn(BaseModel):
    skill_id: str
    runtime: Runtime
    wersja: str
    checksum_pakietu: str = Field(min_length=64, max_length=64)

    @field_validator("skill_id")
    @classmethod
    def poprawny_skill_id(cls, value: str) -> str:
        if not WZOR_ID.fullmatch(value):
            raise ValueError("Niepoprawny identyfikator skilla")
        return value

    @field_validator("wersja")
    @classmethod
    def poprawna_wersja(cls, value: str) -> str:
        if not WZOR_WERSJI.fullmatch(value):
            raise ValueError("Niepoprawna wersja SemVer")
        return value

    @field_validator("checksum_pakietu")
    @classmethod
    def poprawny_checksum(cls, value: str) -> str:
        if not WZOR_SHA256.fullmatch(value):
            raise ValueError("Niepoprawny checksum SHA-256")
        return value


def pobierz_pakiet_registry(registry: Registry, skill_id: str):
    package = registry.pakiety.get(skill_id)
    if package is None:
        raise BladDystrybucji(f"Nie znaleziono skilla: {skill_id}")
    return package


def publiczny_manifest(registry: Registry, skill_id: str) -> dict:
    return pobierz_pakiet_registry(registry, skill_id).manifest.model_dump(mode="json")


def szczegoly_skilla(registry: Registry, skill_id: str) -> dict:
    package = pobierz_pakiet_registry(registry, skill_id)
    manifest = package.manifest
    return {
        "id": manifest.id,
        "nazwa": manifest.nazwa,
        "opis": manifest.opis,
        "wersja": manifest.wersja,
        "kategoria": manifest.kategoria,
        "status": manifest.status,
        "jezyk": manifest.jezyk,
        "uprawnienie": manifest.uprawnienie,
        "runtime": manifest.runtime,
        "systemy_operacyjne": manifest.systemy_operacyjne,
        "narzedzia": manifest.narzedzia,
        "zaleznosci": manifest.zaleznosci,
        "dowody": manifest.dowody,
        "testy_kontraktowe": manifest.testy_kontraktowe,
        "checksum_pakietu": manifest.checksum_pakietu,
        "data_aktualizacji": manifest.data_aktualizacji.isoformat(),
    }


def lista_skillsow(registry: Registry) -> list[dict]:
    return [szczegoly_skilla(registry, skill_id) for skill_id in sorted(registry.pakiety)]


def plan_instalacji(registry: Registry, value: PlanInstalacjiIn) -> dict:
    target = pobierz_pakiet_registry(registry, value.skill_id)
    if value.wersja is not None and value.wersja != target.manifest.wersja:
        raise BladDystrybucji(f"Wersja {value.wersja} nie jest dostępna dla skilla {value.skill_id}")
    if value.runtime not in target.manifest.runtime:
        raise BladDystrybucji(f"Runtime {value.runtime} nie jest wspierany przez skill {value.skill_id}")

    ordered: list[str] = []
    visited: set[str] = set()

    def visit(skill_id: str) -> None:
        if skill_id in visited:
            return
        package = pobierz_pakiet_registry(registry, skill_id)
        if value.runtime not in package.manifest.runtime:
            raise BladDystrybucji(f"Runtime {value.runtime} nie jest wspierany przez zależność {skill_id}")
        for dependency in sorted(package.manifest.zaleznosci):
            visit(dependency)
        visited.add(skill_id)
        ordered.append(skill_id)

    visit(value.skill_id)
    operations: list[dict[str, Any]] = []
    requires_approval = False
    for skill_id in ordered:
        manifest = registry.pakiety[skill_id].manifest
        if manifest.uprawnienie == "BLACK":
            raise BladDystrybucji(f"Instalacja skilla {skill_id} jest twardo zabroniona")
        requires_approval = requires_approval or manifest.uprawnienie in {"YELLOW", "RED"}
        operations.append(
            {
                "kolejnosc": len(operations) + 1,
                "skill_id": skill_id,
                "wersja": manifest.wersja,
                "checksum_pakietu": manifest.checksum_pakietu,
                "uprawnienie": manifest.uprawnienie,
            }
        )
    return {
        "wynik": "PASS",
        "skill_id": value.skill_id,
        "runtime": value.runtime,
        "wymaga_approval": requires_approval,
        "operacje": operations,
    }


def zweryfikuj_instalacje(registry: Registry, value: WeryfikacjaInstalacjiIn) -> dict:
    package = pobierz_pakiet_registry(registry, value.skill_id)
    manifest = package.manifest
    reasons: list[str] = []
    if value.runtime not in manifest.runtime:
        reasons.append("runtime_niewspierany")
    if value.wersja != manifest.wersja:
        reasons.append("wersja_niezgodna")
    if value.checksum_pakietu != manifest.checksum_pakietu:
        reasons.append("checksum_niezgodny")
    return {
        "wynik": "PASS" if not reasons else "FAIL",
        "zgodna": not reasons,
        "skill_id": value.skill_id,
        "wersja_oczekiwana": manifest.wersja,
        "checksum_oczekiwany": manifest.checksum_pakietu,
        "powody": reasons,
    }


def sprawdz_aktualizacje(
    registry: Registry,
    skill_id: str | None,
    zainstalowana_wersja: str | None,
    runtime: Runtime | None,
) -> dict:
    if skill_id is None:
        updates = [
            {
                "skill_id": item["id"],
                "najnowsza_wersja": item["wersja"],
                "checksum_pakietu": item["checksum_pakietu"],
            }
            for item in lista_skillsow(registry)
            if item["status"] == "aktywny" and (runtime is None or runtime in item["runtime"])
        ]
        return {"liczba": len(updates), "aktualizacje": updates}

    package = pobierz_pakiet_registry(registry, skill_id)
    manifest = package.manifest
    if runtime is not None and runtime not in manifest.runtime:
        raise BladDystrybucji(f"Runtime {runtime} nie jest wspierany przez skill {skill_id}")
    if zainstalowana_wersja is not None and not WZOR_WERSJI.fullmatch(zainstalowana_wersja):
        raise BladDystrybucji("Zainstalowana wersja nie jest poprawnym SemVer")
    return {
        "skill_id": skill_id,
        "zainstalowana_wersja": zainstalowana_wersja,
        "najnowsza_wersja": manifest.wersja,
        "aktualizacja_dostepna": zainstalowana_wersja is not None and zainstalowana_wersja != manifest.wersja,
        "checksum_pakietu": manifest.checksum_pakietu,
    }
