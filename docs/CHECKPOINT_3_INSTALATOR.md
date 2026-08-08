# Checkpoint 3 — instalator i adaptery

> Dokument historyczny control plane v1. Adaptery te są dziś jawnie klasyfikowane jako
> `FILESYSTEM_PACKAGE_INSTALLATION`, zgodnie z `docs/ADAPTERY_RUNTIME.md`.

Data walidacji: 2026-08-02  
Branch: `finish/osa-skills-80-of-80`  
Punkt bazowy checkpointu: `facb89f3e0b19fc4e58b95e22eb7e420a3f3ace3`

## Implementacja

- produkcyjny entrypoint `osa-skills`;
- 11 wymaganych komend po polsku;
- adaptery Codex, Claude Code, Cursor, OSA Runtime i Generic Filesystem;
- atomowa instalacja i aktualizacja;
- lokalny lockfile;
- wykrywanie ręcznych zmian;
- dry-run i offline cache;
- bezpieczne rozpakowanie ZIP;
- backup, rollback i odzyskiwalne usunięcie;
- synchronizacja oraz diagnoza instalacji;
- brak wykonywania skryptów pobranych ze skilla.

## Walidacja

| Sprawdzenie | Wynik |
|---|---:|
| testy instalatora i adapterów | 19 PASS |
| pełny `python -m pytest -q` | 40 PASS |
| compileall | PASS |
| ruff lint | PASS |
| ruff format | PASS |
| `osa-skills wersja` | `1.0.0` |
| polski help CLI | PASS |
| coverage przy progu 95% | FAIL: 79.66% |

## Pokryte scenariusze

- pięć klas adapterów;
- wykrywanie runtime’ów;
- odrzucenie traversal w ID;
- świeża instalacja;
- reinstalacja bez zmian;
- aktualizacja z backupem;
- konflikt ręcznych zmian;
- dry-run bez zapisu;
- instalacja offline;
- błędny SHA-256;
- ZIP slip;
- rollback po błędzie drugiego pakietu;
- odzyskiwalne usunięcie;
- synchronizacja i wykrycie uszkodzenia;
- polska wersja i pomoc CLI.

## Pozostały gap

Globalne coverage 95% pozostaje niespełnione. Brakuje panelu webowego i testu locka językowego, 16 zweryfikowanych domen scorecardu, macierzy 80 testów, PostgreSQL/Alembic oraz końcowych bram security/deployment.

## Rollback

Przywróć branch do `facb89f3e0b19fc4e58b95e22eb7e420a3f3ace3`. `main` pozostaje bez zmian.
