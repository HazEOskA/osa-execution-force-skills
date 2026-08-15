"""Capability backing matrix.

Separates two facts that are easy to conflate and dangerous to conflate:

* a tool is *declared* -- it appears in ``registry/tools.registry.yaml`` with a
  permission tier, so the catalogue knows the name;
* a tool is *backed* -- an executor-side implementation exists in this
  repository and the operation can actually be performed.

Declaration without backing is the failure mode this module exists to prevent:
a skill holding ``deploy.production`` in ``allowed_tools`` looks executable, and
nothing in the contract system would otherwise stop an executor from claiming it
deployed. Here, backing is stated explicitly, per tool, and checked.
"""

from __future__ import annotations

import importlib
from dataclasses import dataclass
from enum import StrEnum
from functools import lru_cache
from pathlib import Path

import yaml

DEFAULT_MATRIX_PATH = Path("registry/capability_backing.v1.yaml")


class BackingError(RuntimeError):
    """The backing matrix is unreadable, incomplete or internally inconsistent."""


class Backing(StrEnum):
    BACKED = "BACKED"
    UNBACKED = "UNBACKED"


@dataclass(frozen=True)
class CapabilityBacking:
    tool_id: str
    backing: Backing
    implementation: str | None
    rationale: str

    @property
    def is_backed(self) -> bool:
        return self.backing is Backing.BACKED

    def resolve_implementation(self) -> object:
        """Import the named implementation symbol.

        A BACKED claim that cannot be resolved is a lie the matrix tells about
        itself, so this raises rather than returning None.
        """
        if not self.is_backed or self.implementation is None:
            raise BackingError(f"{self.tool_id} nie jest BACKED; brak implementacji do rozwiązania")
        module_name, _, attribute = self.implementation.partition(":")
        if not module_name or not attribute:
            raise BackingError(f"Niepoprawna referencja implementacji {self.tool_id}: {self.implementation}")
        try:
            module = importlib.import_module(module_name)
        except ImportError as exc:
            raise BackingError(f"Nie można zaimportować {module_name} dla {self.tool_id}: {exc}") from exc
        try:
            return getattr(module, attribute)
        except AttributeError as exc:
            raise BackingError(f"{module_name} nie ma symbolu {attribute} dla {self.tool_id}") from exc


class CapabilityBackingMatrix:
    def __init__(self, entries: dict[str, CapabilityBacking]) -> None:
        self._entries = entries

    def __contains__(self, tool_id: object) -> bool:
        return tool_id in self._entries

    def __getitem__(self, tool_id: str) -> CapabilityBacking:
        try:
            return self._entries[tool_id]
        except KeyError as exc:
            raise BackingError(f"Narzędzie spoza macierzy backingu: {tool_id}") from exc

    def __iter__(self):
        return iter(sorted(self._entries))

    @property
    def tool_ids(self) -> tuple[str, ...]:
        return tuple(sorted(self._entries))

    @property
    def backed(self) -> tuple[str, ...]:
        return tuple(sorted(k for k, v in self._entries.items() if v.is_backed))

    @property
    def unbacked(self) -> tuple[str, ...]:
        return tuple(sorted(k for k, v in self._entries.items() if not v.is_backed))

    def is_backed(self, tool_id: str) -> bool:
        return self[tool_id].is_backed

    def unbacked_among(self, tool_ids: list[str] | tuple[str, ...]) -> list[str]:
        """Which of these declared tools have no implementation behind them."""
        return sorted(
            {item for item in tool_ids if item in self._entries and not self._entries[item].is_backed}
        )

    @classmethod
    def load(cls, path: Path = DEFAULT_MATRIX_PATH) -> CapabilityBackingMatrix:
        try:
            source = yaml.safe_load(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, yaml.YAMLError) as exc:
            raise BackingError(f"Nie można odczytać macierzy backingu: {exc}") from exc
        if not isinstance(source, dict) or source.get("schema_version") != "1.0":
            raise BackingError("Macierz backingu wymaga schema_version 1.0")
        raw = source.get("tools")
        if not isinstance(raw, list) or not raw:
            raise BackingError("Macierz backingu wymaga niepustej listy 'tools'")
        entries: dict[str, CapabilityBacking] = {}
        for item in raw:
            if not isinstance(item, dict) or "id" not in item:
                raise BackingError("Wpis macierzy backingu wymaga pola 'id'")
            tool_id = str(item["id"])
            if tool_id in entries:
                raise BackingError(f"Zduplikowany wpis macierzy backingu: {tool_id}")
            try:
                backing = Backing(str(item.get("backing", "")))
            except ValueError as exc:
                raise BackingError(f"Nieznany backing dla {tool_id}: {item.get('backing')!r}") from exc
            implementation = item.get("implementation")
            implementation = None if implementation is None else str(implementation)
            if backing is Backing.BACKED and not implementation:
                raise BackingError(f"BACKED wymaga implementacji: {tool_id}")
            if backing is Backing.UNBACKED and implementation:
                raise BackingError(f"UNBACKED nie może deklarować implementacji: {tool_id}")
            rationale = str(item.get("verification") or item.get("missing_reason") or "").strip()
            if not rationale:
                raise BackingError(f"Wpis macierzy backingu wymaga uzasadnienia: {tool_id}")
            entries[tool_id] = CapabilityBacking(
                tool_id=tool_id,
                backing=backing,
                implementation=implementation,
                rationale=rationale,
            )
        return cls(entries)


@lru_cache(maxsize=1)
def capability_backing() -> CapabilityBackingMatrix:
    return CapabilityBackingMatrix.load()
