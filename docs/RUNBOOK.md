# Runbook operatora

## Szybka diagnoza

```bash
python -m app.cli validate-registry
python -m compileall -q app tests migrations
python -m ruff check .
python -m ruff format --check .
python -m mypy app
python -m pytest -q
python -m pytest --cov=app --cov-report=term-missing --cov-fail-under=95
python scripts/run_acceptance.py
```

## Backend nie startuje

1. Sprawdź komunikat walidacji `Settings`.
2. Potwierdź dostępność `OSA_DATABASE_URL`.
3. Uruchom `python -m alembic current` i `python -m alembic upgrade head`.
4. Zweryfikuj registry.
5. Uruchom `python -m app.start` i sprawdź `/health`.

## Instalator zgłasza konflikt

Nie usuwaj lockfile. Uruchom `osa-skills diagnoza`, `osa-skills synchronizuj` i `osa-skills sprawdz <id>`. Ręczne zmiany wymagają jawnej zgody na nadpisanie.

## Scorecard nie ma 80 punktów

Odczytaj `reports/scorecard-verification.json`. Domena bez VERIFIED + PASS musi pozostać na 0. Nie dopisuj ręcznie rekordu; wykonaj brakującą procedurę i uruchom weryfikator.
