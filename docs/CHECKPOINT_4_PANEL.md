# Checkpoint 4 — polski panel operatora

> Dokument historyczny control plane v1; nie opisuje hierarchicznego Runtime v2.

Data walidacji: 2026-08-02  
Branch: `finish/osa-skills-80-of-80`  
Punkt bazowy checkpointu: `4c2417b71f8b252d6d1734c672b0a50cdc7d3e35`

## Implementacja

- responsywny panel `/panel` z 15 wymaganymi ekranami;
- połączenie wszystkich ekranów z prawdziwym API;
- sesyjne przechowywanie klucza, bez trwałego storage;
- polskie komunikaty błędów, puste stany i etykiety statusów;
- bezpieczne listy approvali i rollbacków;
- stan kontroli bezpieczeństwa bez sekretów;
- rzeczywisty raport tygodniowy;
- polskie tytuły, summary i opisy odpowiedzi OpenAPI;
- polski README i opis pakietu;
- automatyczny test locka językowego;
- assety panelu w paczce Python i obrazie Docker.

## Walidacja

| Sprawdzenie | Wynik |
|---|---:|
| `node --check app/web/panel.js` | PASS |
| test locka językowego | 4 PASS |
| pełny `python -m pytest -q` | 45 PASS |
| compileall | PASS |
| ruff lint | PASS |
| ruff format | PASS |
| live Uvicorn `/panel` | HTTP 200 |
| live Uvicorn `/health` | HTTP 200 |
| live Uvicorn auth status | HTTP 200 |
| live Uvicorn weekly report | HTTP 200 |
| izolowany build wheel i obecność 3 assetów panelu | PASS |
| coverage przy progu 95% | FAIL: 81.43% |
| Docker build | UNKNOWN: Docker nie jest dostępny w środowisku |

## Live smoke

Panel zwrócił polskie elementy „Panel operatora” i „Połącz bezpiecznie”. Health zwrócił `ok`, wersję `1.0.0`; auth potwierdził aktora `osa`; raport tygodniowy zwrócił scorecard z `max_points: 80`.

## Pozostały gap

Coverage 95% pozostaje niespełnione. Scorecard nadal nie ma prawdziwych dowodów 16 × 5, nie istnieje macierz 80 testów, PostgreSQL/Alembic i końcowe bramy security/deployment.

## Rollback

Przywróć branch do `4c2417b71f8b252d6d1734c672b0a50cdc7d3e35`. `main` pozostaje bez zmian.
