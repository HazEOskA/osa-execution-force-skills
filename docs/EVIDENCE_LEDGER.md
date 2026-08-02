# Evidence Ledger

Evidence jest dziennikiem append-only. API udostępnia wyłącznie listowanie i dopisywanie; nie ma endpointu UPDATE ani DELETE. SQLAlchemy blokuje obie operacje zdarzeniami, a migracja tworzy triggery SQLite lub PostgreSQL.

`VERIFIED + PASS` wymaga odtwarzalnego dowodu. Dla komendy obowiązkowe są `command`, `cwd`, `exit_code`, `trace_id`, `execution_id`, `actor_id` oraz stdout albo artefakt. Fingerprint pełnego payloadu zapewnia idempotencję.

Scorecard ignoruje `UNVERIFIED`, `REJECTED`, `PARTIAL`, `BLOCKED` i `FAILED`.

Weryfikator domenowy:

```bash
python scripts/verify_scorecard.py --commit-sha <40-znakowy-sha>
```

Bez dowodu CI komenda kończy się kodem 2 i zapisuje uczciwy wynik 75/80. Przekazanie `--ci-evidence` jest akceptowane tylko dla JSON ze statusem PASS i SHA zgodnym z weryfikowanym commitem.
