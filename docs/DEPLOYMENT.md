# Deployment

## Development

```bash
cp .env.example .env
docker compose up --build
```

Development może używać SQLite na wolumenie. Nie jest to konfiguracja produkcyjna.

## Production

`docker-compose.production.yml` uruchamia PostgreSQL 17 oraz API. Wymagane są:

- `POSTGRES_PASSWORD`;
- `OSA_ACTIONS_API_KEY`;
- `OSA_APPROVAL_SIGNING_SECRET`;
- `OSA_CORS_ORIGINS` jako lista JSON;
- opcjonalnie `OSA_FORWARDED_ALLOW_IPS` ograniczone do zaufanego proxy.

`Settings` odrzuca production z SQLite, krótkim/przykładowym sekretem lub pustym CORS. Kontener wykonuje `alembic upgrade head` przed startem i ma healthcheck `/health`.

GitHub Actions wykonuje registry, lint, format, mypy, compileall, testy, coverage ≥95%, test językowy, acceptance v2 per testcase, corpus resolvera, behavioral vertical slice D, migrację, Docker build, Trivy, smoke, health, legacy scorecard oraz upload raportów.

Lokalny clean-room zakończył się PASS dla 14 kroków: wheel, nowy venv offline, registry, migracja, start, health, lista, instalacja, walidacja, aktualizacja, usunięcie, restore, cache offline i restart. Raporty: `reports/CLEAN_ROOM.md` oraz `reports/clean-room.json`.

Aktualny zewnętrzny wynik deploymentu: **UNKNOWN** — brak dostępnego runu/artefaktu w konektorze. Sama obecność workflow nie jest dowodem wdrożenia.
