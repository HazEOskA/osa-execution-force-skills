# Runbook operatora

## Szybka diagnoza

```bash
python -m app.cli validate-registry
python -m compileall -q app tests migrations
python -m ruff check .
python -m ruff format --check .
python -m mypy app scripts
python -m pytest -q
python -m pytest --cov=app --cov-report=term-missing --cov-fail-under=100
python scripts/run_acceptance.py
python scripts/evaluate_router_v2.py --output reports/router-eval-v2.json
python scripts/evaluate_router_generalization_v2.py \
  --output reports/router-generalization-v2.json
python scripts/run_behavioral_eval_v2.py tests/fixtures/behavioral_testing_strategy_v2.json \
  --commit-sha <40-znakowy-sha> --output reports/behavioral-eval-v2.json
python scripts/evaluate_host_integration_v2.py --output reports/host-integration-v2.json
```

Regression corpus i generalization corpus muszą być raportowane osobno. Exit `1` generalization
oznacza niespełnienie zamrożonych progów i nie wolno go maskować wynikiem regression.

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

Scorecard jest legacy mechanizmem v1. Do decyzji Runtime v2 używaj authority z `/api/v2/missions/{id}`; `INDEPENDENTLY_VERIFIED` nie może pochodzić od executora tego samego skilla.
