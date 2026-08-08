# Checkpoint 2 — backend dystrybucji

> Dokument historyczny control plane v1. Aktualne endpointy v2 opisuje `docs/BACKEND_API.md`.

Data walidacji: 2026-08-02  
Branch: `finish/osa-skills-80-of-80`  
Punkt bazowy checkpointu: `a5d4fb83e9d57401b85828d07462796452cdcd0f`

## Implementacja

Dodano:

- status uwierzytelnienia;
- listę i szczegóły 27 skillsów;
- manifesty, wersje, download i checksumy;
- listę 12 narzędzi z polskimi opisami;
- plan instalacji z resolverem zależności i kontrolą runtime’u;
- weryfikację instalacji przez wersję i checksum;
- sprawdzanie aktualizacji;
- polskie summary OpenAPI dla nowych endpointów;
- ochronę przed ujawnieniem ścieżek i traversal przy downloadzie.

## Walidacja

| Sprawdzenie | Wynik |
|---|---:|
| registry i 27 manifestów | PASS |
| checksum registry | `cf428d202bcbebe1d95576b62578df2237d35128c9f0fd0ca5fe4aed5b511a5a` |
| `python -m compileall -q app tests` | PASS |
| `python -m ruff check .` | PASS |
| `python -m ruff format --check .` | PASS |
| `python -m pytest -q` | 21 PASS |
| smoke `/health` | HTTP 200 |
| smoke `/api/v1/auth/status` | HTTP 200 |
| smoke `/api/v1/skills` | HTTP 200 |
| smoke downloadu | HTTP 200 |
| smoke planu instalacji | HTTP 200 |
| smoke aktualizacji | HTTP 200 |
| liczba ścieżek OpenAPI | 24 |
| coverage przy progu 95% | FAIL: 83.18% |

## Dowody bezpieczeństwa

- Test downloadu porównuje nagłówek SHA-256 z rzeczywistym body archiwum.
- ZIP zawiera wyłącznie `SKILL.md` i `manifest.yaml` danego pakietu.
- Nieznany skill zwraca `404`.
- Próba traversal zwraca `404` albo `422` i nie ujawnia `/workspace/`.
- Plan instalacji jest operacją read-only i nie wykonuje kodu ze skilla.

## Pozostały gap

Globalny próg coverage 95% pozostaje niespełniony. Checkpoint nie zawiera jeszcze lokalnego instalatora, adapterów runtime’ów, offline cache, lockfile, panelu webowego, PostgreSQL/Alembic ani pełnych bram security/deployment.

## Rollback

Przywróć branch do `a5d4fb83e9d57401b85828d07462796452cdcd0f`. `main` pozostaje bez zmian.
