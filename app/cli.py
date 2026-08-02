from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from app.polish_cli import PolskiParserArgumentow
from app.registry_compiler import RegistryError, compile_registry, zbuduj_pakiet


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
    return parser


def main(argv: list[str] | None = None) -> int:
    arguments = parser_cli().parse_args(argv)
    try:
        registry = compile_registry()
        if arguments.komenda in {"validate-registry", "raport-registry"}:
            print(json.dumps(registry.raport(), ensure_ascii=False, indent=2))
            return 0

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
    except (OSError, RegistryError) as exc:
        print(
            json.dumps({"wynik": "FAIL", "blad": str(exc)}, ensure_ascii=False, indent=2),
            file=sys.stderr,
        )
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
