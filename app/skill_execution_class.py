"""Semantic execution class of every native skill.

``capability_backing`` answers whether this repository *can* perform an
operation. This module answers whether a given skill's own contract places
execution *inside its responsibility* -- a question that was previously
implicit in prose invariants and therefore drifted.

The load-bearing distinction is between a no-execution invariant that encodes
an architectural boundary and one that merely recorded a missing
implementation. The first must outlive every capability that ever gets backed;
the second expires when the gap closes. Conflating them is how a system either
never grows hands, or grows them by deleting its own safety rails.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from functools import lru_cache
from pathlib import Path

import yaml

DEFAULT_CLASS_PATH = Path("registry/skill_execution_class.v1.yaml")


class ExecutionClassError(RuntimeError):
    """The classification file is unreadable, incomplete or self-contradictory."""


class ExecutionClass(StrEnum):
    ANALYSIS_ONLY = "ANALYSIS_ONLY"
    EXECUTION_CAPABLE = "EXECUTION_CAPABLE"
    MIXED = "MIXED"


@dataclass(frozen=True)
class SkillExecutionClass:
    skill_id: str
    execution_class: ExecutionClass
    justification: str
    required_capabilities: tuple[str, ...] = ()
    obsolete_invariants: tuple[str, ...] = field(default=())

    @property
    def executes(self) -> bool:
        return self.execution_class is not ExecutionClass.ANALYSIS_ONLY


class SkillExecutionClassMatrix:
    def __init__(self, entries: dict[str, SkillExecutionClass]) -> None:
        self._entries = entries

    def __contains__(self, skill_id: object) -> bool:
        return skill_id in self._entries

    def __getitem__(self, skill_id: str) -> SkillExecutionClass:
        try:
            return self._entries[skill_id]
        except KeyError as exc:
            raise ExecutionClassError(f"Skill spoza klasyfikacji wykonania: {skill_id}") from exc

    def __iter__(self):
        return iter(sorted(self._entries))

    @property
    def skill_ids(self) -> tuple[str, ...]:
        return tuple(sorted(self._entries))

    @property
    def analysis_only(self) -> tuple[str, ...]:
        return tuple(sorted(k for k, v in self._entries.items() if not v.executes))

    @property
    def executing(self) -> tuple[str, ...]:
        return tuple(sorted(k for k, v in self._entries.items() if v.executes))

    @classmethod
    def load(cls, path: Path = DEFAULT_CLASS_PATH) -> SkillExecutionClassMatrix:
        try:
            source = yaml.safe_load(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, yaml.YAMLError) as exc:
            raise ExecutionClassError(f"Nie można odczytać klasyfikacji wykonania: {exc}") from exc
        if not isinstance(source, dict) or source.get("schema_version") != "1.0":
            raise ExecutionClassError("Klasyfikacja wykonania wymaga schema_version 1.0")
        raw = source.get("skills")
        if not isinstance(raw, list) or not raw:
            raise ExecutionClassError("Klasyfikacja wykonania wymaga niepustej listy 'skills'")
        entries: dict[str, SkillExecutionClass] = {}
        for item in raw:
            if not isinstance(item, dict) or "id" not in item:
                raise ExecutionClassError("Wpis klasyfikacji wymaga pola 'id'")
            skill_id = str(item["id"])
            if skill_id in entries:
                raise ExecutionClassError(f"Zduplikowany wpis klasyfikacji: {skill_id}")
            try:
                execution_class = ExecutionClass(str(item.get("execution_class", "")))
            except ValueError as exc:
                raise ExecutionClassError(
                    f"Nieznana klasa wykonania dla {skill_id}: {item.get('execution_class')!r}"
                ) from exc
            justification = str(item.get("justification") or "").strip()
            if not justification:
                raise ExecutionClassError(f"Wpis klasyfikacji wymaga uzasadnienia: {skill_id}")
            capabilities = tuple(str(x) for x in (item.get("required_capabilities") or []))
            obsolete = tuple(str(x) for x in (item.get("obsolete_invariants") or []))
            if execution_class is ExecutionClass.ANALYSIS_ONLY and (capabilities or obsolete):
                raise ExecutionClassError(
                    f"ANALYSIS_ONLY nie może deklarować capability ani obsolete_invariants: {skill_id}"
                )
            if execution_class is not ExecutionClass.ANALYSIS_ONLY and not capabilities:
                raise ExecutionClassError(f"{execution_class.value} wymaga required_capabilities: {skill_id}")
            if execution_class is not ExecutionClass.ANALYSIS_ONLY and not obsolete:
                raise ExecutionClassError(
                    f"{execution_class.value} musi nazwać obsolete_invariants: {skill_id}"
                )
            entries[skill_id] = SkillExecutionClass(
                skill_id=skill_id,
                execution_class=execution_class,
                justification=justification,
                required_capabilities=capabilities,
                obsolete_invariants=obsolete,
            )
        return cls(entries)


@lru_cache(maxsize=1)
def skill_execution_classes() -> SkillExecutionClassMatrix:
    return SkillExecutionClassMatrix.load()
