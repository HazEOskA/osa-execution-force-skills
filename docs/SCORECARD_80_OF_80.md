# Scorecard 80/80

> To legacy scorecard domenowy `/api/v1`, a nie authority ani behavioral acceptance Runtime v2.

Scorecard ma 16 domen po 5 punktów. Każda domena bierze maksimum poziomu wyłącznie z Evidence o `verification_status=VERIFIED` i `result=PASS`.

Aktualny repozytoryjny raport `reports/SCORECARD_80_OF_80.md` pokazuje **75/80**: 15 domen ma odtwarzalne procedury i evidence, a domena CI/CD i deployment jest `BLOCKED`. To celowe zachowanie fail-closed. Repozytorium nie seeduje 80/80 i nie zmienia algorytmu dla zielonego wyniku.

Workflow tworzy `reports/ci-evidence.json` dopiero po przejściu bram materialnych, a następnie ponownie uruchamia weryfikator. Wynik 80/80 z CI jest ważny wyłącznie razem z artefaktem konkretnego runu i zgodnym SHA.

Źródła:

- `scripts/verify_scorecard.py` — wykonanie 16 misji;
- `reports/scorecard-verification.json` — wynik maszynowy;
- `reports/scorecard-evidence/` — stdout procedur;
- `GET /api/v1/scorecard` — wynik bieżącej bazy.
