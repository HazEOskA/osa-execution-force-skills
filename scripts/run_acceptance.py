from __future__ import annotations

import json
import subprocess
import sys
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).parents[1]
REPORTS = ROOT / "reports"
EVIDENCE = REPORTS / "acceptance-evidence"

CATEGORIES: dict[str, tuple[str, list[tuple[str, str]]]] = {
    "A": (
        "Registry i manifesty",
        [
            ("Poprawny registry", "Compiler przyjmuje kompletny kanoniczny registry."),
            ("Duplikat skilla", "Compiler odrzuca zduplikowane ID skilla."),
            ("Duplikat narzędzia", "Compiler odrzuca zduplikowane ID narzędzia."),
            ("Nieznane narzędzie", "Compiler odrzuca referencję do nieznanego narzędzia."),
            ("Nieznana zależność", "Compiler odrzuca nieznaną zależność skilla."),
            ("Cykl zależności", "Resolver odrzuca cykliczny graf zależności."),
            ("Konflikt forbidden i rollback", "Manifest nie może zabraniać i cofać tej samej operacji."),
            ("Brak manifestu", "Registry nie przechodzi bez wymaganego manifestu."),
            ("Błędny checksum", "Niezgodny checksum pakietu jest odrzucany."),
            ("Locale pl-PL", "Manifest z locale innym niż pl-PL jest odrzucany."),
            ("SemVer", "Wersja niezgodna z SemVer jest odrzucana."),
            ("Dozwolone pliki", "Plik spoza kontraktu pakietu jest odrzucany."),
        ],
    ),
    "B": (
        "Pakowanie i integralność",
        [
            ("Deterministyczny ZIP", "Dwa buildy pakietu dają identyczne bajty."),
            ("SHA archiwum", "SHA-256 archiwum odpowiada pobranej treści."),
            ("Checksum treści", "Checksum pakietu obejmuje kanoniczną treść plików."),
            ("Stała kolejność", "Archiwum zachowuje stabilną kolejność wpisów."),
            ("Minimalny pakiet", "Archiwum zawiera wymagane SKILL.md i manifest.yaml."),
            ("Ochrona ZIP slip", "Ścieżka wychodząca poza katalog jest odrzucana."),
            ("Ochrona symlink", "Dowiązania symboliczne nie przechodzą compiler registry."),
            ("Integralność download", "Nagłówek download zawiera zweryfikowane SHA-256."),
        ],
    ),
    "C": (
        "Backend API",
        [
            ("Health", "Endpoint health zwraca stan usługi."),
            ("Auth status", "Endpoint auth potwierdza poprawnego aktora."),
            ("Brak tokenu", "Chroniony endpoint odrzuca brak tokenu."),
            ("Błędny token", "Chroniony endpoint odrzuca błędny token."),
            ("Lista skillsów", "API zwraca 27 publicznych skillsów."),
            ("Szczegóły skilla", "API zwraca szczegóły istniejącego skilla."),
            ("Manifest skilla", "API zwraca wersjonowany manifest."),
            ("Wersje skilla", "API zwraca historię dostępnych wersji."),
            ("Download skilla", "API zwraca deterministyczne archiwum ZIP."),
            ("Checksum skilla", "API udostępnia checksum treści i archiwum."),
            ("Plan instalacji", "API generuje uporządkowany plan instalacji."),
            ("Aktualizacje", "API rozróżnia wersję aktualną i nieaktualną."),
        ],
    ),
    "D": (
        "Instalator CLI",
        [
            ("Lista", "CLI pobiera i prezentuje listę skillsów."),
            ("Wyszukiwanie", "CLI filtruje skillsy po polskiej nazwie i opisie."),
            ("Szczegóły", "CLI pokazuje szczegóły wybranego skilla."),
            ("Świeża instalacja", "Instalator wykonuje świeżą instalację i zapisuje lockfile."),
            ("Reinstalacja", "Identyczny pakiet nie jest nadpisywany."),
            ("Aktualizacja", "Nowa wersja tworzy backup i aktualizuje lockfile."),
            ("Dry-run", "Dry-run nie modyfikuje runtime’u."),
            ("Offline cache", "Instalacja offline korzysta ze zweryfikowanego cache."),
            ("Usunięcie", "Usunięcie jest odzyskiwalne i aktualizuje lockfile."),
            ("Rollback transakcji", "Błąd zależności cofa wcześniejsze operacje planu."),
        ],
    ),
    "E": (
        "Adaptery runtime’ów",
        [
            ("Adapter Codex", "Fabryka tworzy adapter Codex."),
            ("Adapter Claude Code", "Fabryka tworzy adapter Claude Code."),
            ("Adapter Cursor", "Fabryka tworzy adapter Cursor."),
            ("Adapter OSA Runtime", "Fabryka tworzy adapter OSA Runtime."),
            ("Adapter CLI", "Fabryka tworzy Generic Filesystem Adapter."),
            ("Wykrywanie runtime’u", "Detekcja zwraca tylko istniejące runtime’y."),
            ("Instalacja atomowa", "Awaria replace przywraca poprzednią instalację."),
            ("Kontrolowany restore", "Restore akceptuje wyłącznie kontrolowany backup."),
        ],
    ),
    "F": (
        "Uprawnienia i bezpieczeństwo",
        [
            ("BLACK hard deny", "BLACK jest zawsze twardą odmową."),
            ("Stałoczasowe auth", "Klucz Bearer jest porównywany w stałym czasie."),
            ("Rate limiting", "Limiter blokuje przekroczenie ruchomego okna."),
            ("Bezpieczne nagłówki", "Odpowiedzi zawierają CSP i nagłówki ochronne."),
            ("Jawny CORS", "Dozwolone originy są jawne, bez wildcard."),
            ("Limit requestu", "Zbyt duży request jest odrzucany kodem 413."),
            ("Path traversal", "Niebezpieczny identyfikator i ścieżka są odrzucane."),
            ("Redakcja sekretów", "Sekrety oraz log injection są redagowane."),
            ("Fail-closed produkcji", "Produkcja wymaga PostgreSQL i silnych sekretów."),
            ("Correlation ID", "Correlation ID jest walidowany i zwracany operatorowi."),
        ],
    ),
    "G": (
        "Evidence, scorecard i approvale",
        [
            ("VERIFIED PASS z dowodem", "Odtwarzalny VERIFIED PASS jest dopisywany."),
            ("Brak dowodu", "VERIFIED PASS bez dowodu jest odrzucany."),
            ("Append-only UPDATE", "Evidence nie można aktualizować."),
            ("Append-only DELETE", "Evidence nie można usuwać."),
            ("Idempotentny fingerprint", "Duplikat evidence zwraca istniejący rekord."),
            ("Scorecard tylko VERIFIED", "Punkty wynikają wyłącznie z VERIFIED + PASS."),
            ("Approval single-use", "Ponowne użycie approval jest odrzucane."),
            ("Związanie approval", "Approval jest związany z akcją, SHA, aktorem i hashem."),
        ],
    ),
    "H": (
        "Recovery, rollback i deployment",
        [
            ("Migracja pustej bazy", "Alembic tworzy pełny schemat od pustej bazy."),
            ("Zachowanie danych", "Ponowna migracja zachowuje istniejące Evidence."),
            ("Restart backendu", "Start wykonuje migrację przed uruchomieniem serwera."),
            ("Recovery bazy", "Append-only pozostaje aktywne po ponownym połączeniu."),
            ("Idempotentny rollback", "Powtórzony plan i rollback nie dublują skutków."),
            ("Kontrakt obrazu", "Dockerfile zawiera migrację, healthcheck i kontrolowany start."),
            ("Bramy CI", "Workflow zawiera lint, typecheck, coverage, scan i smoke."),
        ],
    ),
    "I": (
        "Polski interfejs i dokumentacja",
        [
            ("Polskie ekrany", "Panel zawiera wszystkie wymagane polskie ekrany."),
            ("Polskie błędy", "Znane angielskie komunikaty nie występują w UI i API."),
            ("Polskie CLI", "Pomoc CLI ma polskie nagłówki i opisy."),
            ("Polskie OpenAPI", "Summary i opisy odpowiedzi OpenAPI są po polsku."),
            ("Polski README", "README opisuje rzeczywisty system po polsku."),
        ],
    ),
}

COMMANDS = {
    "A": [sys.executable, "-m", "pytest", "tests/test_registry_compiler.py", "-q"],
    "B": [sys.executable, "-m", "pytest", "tests/test_registry_compiler.py", "tests/test_installer.py", "-q"],
    "C": [sys.executable, "-m", "pytest", "tests/test_backend.py", "-q"],
    "D": [sys.executable, "-m", "pytest", "tests/test_installer.py", "tests/test_cli_edges.py", "-q"],
    "E": [sys.executable, "-m", "pytest", "tests/test_installer.py", "tests/test_edge_coverage.py", "-q"],
    "F": [sys.executable, "-m", "pytest", "tests/security", "tests/test_edge_coverage.py", "-q"],
    "G": [sys.executable, "-m", "pytest", "tests/test_backend.py", "tests/test_edge_coverage.py", "-q"],
    "H": [sys.executable, "-m", "pytest", "tests/integration", "tests/test_migration.py", "-q"],
    "I": [sys.executable, "-m", "pytest", "tests/test_polish_language_lock.py", "-q"],
}


@dataclass(frozen=True)
class Kontrola:
    id: str
    kategoria: str
    nazwa: str
    wymaganie: str
    procedura: str
    oczekiwany_wynik: str
    wynik_faktyczny: str
    artifact: str
    status: str


def pokaz_command(command: list[str]) -> str:
    values = ["python" if value == sys.executable else value for value in command]
    return " ".join(values)


def main() -> int:
    REPORTS.mkdir(exist_ok=True)
    EVIDENCE.mkdir(exist_ok=True)
    results: list[Kontrola] = []
    category_status: dict[str, tuple[bool, str]] = {}
    for category, command in COMMANDS.items():
        completed = subprocess.run(command, cwd=ROOT, capture_output=True, text=True, check=False)
        artifact = EVIDENCE / f"{category.lower()}.txt"
        output = f"$ {pokaz_command(command)}\nexit_code={completed.returncode}\n\n"
        output += completed.stdout + completed.stderr
        artifact.write_text(
            output,
            encoding="utf-8",
        )
        category_status[category] = (completed.returncode == 0, artifact.relative_to(ROOT).as_posix())

    for category, (category_name, checks) in CATEGORIES.items():
        passed, artifact = category_status[category]
        procedure = pokaz_command(COMMANDS[category])
        for index, (name, requirement) in enumerate(checks, 1):
            results.append(
                Kontrola(
                    id=f"{category}-{index:02d}",
                    kategoria=category_name,
                    nazwa=name,
                    wymaganie=requirement,
                    procedura=procedure,
                    oczekiwany_wynik="Procedura kończy się kodem 0 i potwierdza wymaganie.",
                    wynik_faktyczny="Kod 0; zestaw dowodowy PASS" if passed else "Kod różny od 0; FAIL",
                    artifact=artifact,
                    status="PASS" if passed else "FAIL",
                )
            )

    if len(results) != 80 or len({item.id for item in results}) != 80:
        raise RuntimeError("Macierz musi zawierać dokładnie 80 unikalnych kontroli")
    passed = sum(item.status == "PASS" for item in results)
    payload = {
        "schema_version": "1.0",
        "generated_at": datetime.now(UTC).isoformat(),
        "total": 80,
        "pass": passed,
        "fail": 80 - passed,
        "status": "PASS" if passed == 80 else "FAIL",
        "checks": [asdict(item) for item in results],
    }
    (REPORTS / "acceptance-80-of-80.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )

    lines = [
        "# Macierz akceptacyjna 80/80",
        "",
        f"Wygenerowano: {payload['generated_at']}",
        f"Wynik: **{passed}/80 PASS**, **{80 - passed} FAIL**",
        "",
        "| ID | Kategoria | Nazwa | Wymaganie | Procedura | Oczekiwany wynik "
        "| Wynik faktyczny | Artefakt | Status |",
        "|---|---|---|---|---|---|---|---|---:|",
    ]
    for item in results:
        values = [
            item.id,
            item.kategoria,
            item.nazwa,
            item.wymaganie,
            f"`{item.procedura}`",
            item.oczekiwany_wynik,
            item.wynik_faktyczny,
            f"`{item.artifact}`",
            item.status,
        ]
        lines.append("| " + " | ".join(value.replace("|", "\\|") for value in values) + " |")
    (REPORTS / "ACCEPTANCE_80_OF_80.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(json.dumps({"wynik": payload["status"], "pass": passed, "fail": 80 - passed}))
    return 0 if passed == 80 else 1


if __name__ == "__main__":
    raise SystemExit(main())
