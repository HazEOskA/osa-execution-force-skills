from __future__ import annotations

import re
from pathlib import Path

from app.cli import parser_cli as parser_registry
from app.installer import parser_cli as parser_instalatora
from app.main import app

ROOT = Path(__file__).parents[1]


def test_panel_zawiera_wszystkie_polskie_ekrany():
    source = (ROOT / "app/web/panel.js").read_text(encoding="utf-8")
    required = [
        "Przegląd systemu",
        "Skillsy",
        "Szczegóły skilla",
        "Narzędzia",
        "Instalacje",
        "Aktualizacje",
        "Misje",
        "Dowody",
        "Scorecard 80/80",
        "Luka rozwojowa",
        "Approvale",
        "Rollbacki",
        "Bezpieczeństwo",
        "Raport tygodniowy",
        "Stan backendu",
    ]
    for label in required:
        assert label in source


def test_ui_i_readme_nie_zawieraja_starych_angielskich_komunikatow():
    paths = [
        ROOT / "README.md",
        ROOT / "app/web/index.html",
        ROOT / "app/web/panel.js",
        ROOT / "app/main.py",
    ]
    banned = [
        r"\bMissing Bearer API key\b",
        r"\bInvalid API key\b",
        r"\bMission not found\b",
        r"\bRollback not found\b",
        r"\bOnly VERIFIED",
        r"\brequires reproducible proof\b",
        r"\bCanonical FastAPI backend\b",
        r"\bVerified capabilities\b",
        r"\bDeployment contract\b",
    ]
    for path in paths:
        source = path.read_text(encoding="utf-8")
        for pattern in banned:
            assert re.search(pattern, source, flags=re.IGNORECASE) is None, f"{path}: {pattern}"


def test_cli_ma_polskie_naglowki_i_opisy():
    for parser in (parser_registry(), parser_instalatora()):
        help_text = parser.format_help()
        assert "użycie:" in help_text
        assert "argumenty pozycyjne:" in help_text
        assert "opcje:" in help_text
        assert "positional arguments:" not in help_text
        assert "show this help message" not in help_text


def test_openapi_ma_polskie_summary_i_opisy_odpowiedzi():
    schema = app.openapi()
    assert schema["info"]["title"] == "OSA Execution Force — API operatora"
    assert "Kanoniczne API dystrybucji" in schema["info"]["description"]
    summaries = []
    descriptions = []
    for path in schema["paths"].values():
        for operation in path.values():
            if not isinstance(operation, dict):
                continue
            summaries.append(operation.get("summary", ""))
            descriptions.extend(
                response.get("description", "") for response in operation.get("responses", {}).values()
            )
    assert summaries and all(summary for summary in summaries)
    assert "Successful Response" not in descriptions
    assert "Validation Error" not in descriptions
    assert "Odpowiedź poprawna" in descriptions
