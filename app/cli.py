from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from app.polish_cli import PolskiParserArgumentow
from app.registry_compiler import RegistryError, compile_registry, zbuduj_pakiet
from app.runtime_v2.contracts import MissionContext, MissionState
from app.runtime_v2.engine import RuntimeV2, RuntimeV2Error


def _configure_utf8_stdio() -> None:
    """Keep machine-readable JSON valid on Windows CP1252 terminals."""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            reconfigure(encoding="utf-8")


def parser_cli() -> argparse.ArgumentParser:
    parser = PolskiParserArgumentow(
        prog="python -m app.cli",
        description="Walidacja i deterministyczne pakowanie registry OSA Execution Force.",
    )
    commands = parser.add_subparsers(dest="komenda", required=True)
    commands.add_parser(
        "validate-registry",
        help="Sprawdź registry, manifesty, zależności i checksumy pakietów.",
    )
    commands.add_parser(
        "raport-registry",
        help="Wygeneruj pełny raport kompilacji registry po polsku.",
    )
    package = commands.add_parser(
        "pakuj-skill",
        help="Zbuduj deterministyczny pakiet ZIP wskazanego skilla.",
    )
    package.add_argument("skill_id", help="Stabilny identyfikator skilla.")
    package.add_argument("output", type=Path, help="Docelowa ścieżka pliku ZIP.")
    mission = commands.add_parser(
        "run-mission-v2",
        help="Uruchom natural-language mission przez resolver i Runtime v2.",
    )
    mission.add_argument("task", help="Natural-language task bez skill_id.")
    mission.add_argument("--goal", help="Opcjonalny jawny cel misji.")
    mission.add_argument("--requirement", action="append", default=[], help="Wymaganie misji.")
    mission.add_argument("--repository", help="Repozytorium albo lokalna ścieżka.")
    mission.add_argument("--branch", help="Oczekiwany branch.")
    mission.add_argument("--commit-sha", help="Oczekiwany commit SHA.")
    return parser


def main(argv: list[str] | None = None) -> int:
    _configure_utf8_stdio()
    arguments = parser_cli().parse_args(argv)
    try:
        registry = compile_registry()
        if arguments.komenda in {"validate-registry", "raport-registry"}:
            print(json.dumps(registry.raport(), ensure_ascii=False, indent=2))
            return 0

        if arguments.komenda == "run-mission-v2":
            context = MissionContext(
                goal=arguments.goal or arguments.task,
                original_intent=arguments.task,
                requirements=arguments.requirement,
                repository=arguments.repository,
                branch=arguments.branch,
                commit_sha=arguments.commit_sha,
            )
            result = RuntimeV2(registry=registry).run(context)
            print(json.dumps(result.model_dump(mode="json"), ensure_ascii=False, indent=2))
            return 0 if result.state == MissionState.COMPLETED else 2

        if arguments.skill_id not in registry.pakiety:
            raise RegistryError(f"Nieznany skill: {arguments.skill_id}")
        package, checksum = zbuduj_pakiet(arguments.skill_id)
        output: Path = arguments.output
        output.parent.mkdir(parents=True, exist_ok=True)
        temporary = output.with_suffix(f"{output.suffix}.tmp")
        temporary.write_bytes(package)
        temporary.replace(output)
        print(
            json.dumps(
                {
                    "wynik": "PASS",
                    "skill_id": arguments.skill_id,
                    "plik": str(output),
                    "sha256": checksum,
                    "rozmiar_bajtow": len(package),
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0
    except (OSError, RegistryError, RuntimeV2Error) as exc:
        print(
            json.dumps({"wynik": "FAIL", "blad": str(exc)}, ensure_ascii=False, indent=2),
            file=sys.stderr,
        )
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
