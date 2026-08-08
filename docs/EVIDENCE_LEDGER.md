# Evidence Ledger

Evidence jest dziennikiem append-only. API udostępnia wyłącznie listowanie i dopisywanie; nie ma endpointu UPDATE ani DELETE. SQLAlchemy blokuje obie operacje zdarzeniami, a migracja tworzy triggery SQLite lub PostgreSQL.

Runtime v2 używa czterech poziomów authority: `CLAIMED`, `ARTIFACT_PRESENT`, `MECHANICALLY_VERIFIED`, `INDEPENDENTLY_VERIFIED`. Skill dostarcza submission, ale wyłącznie Engine może nadać poziom mechaniczny, a poziom niezależny wymaga innej tożsamości i metody weryfikatora niż executor. Rekord v2 wiąże mission/execution, skill i wersję, contract hash, commit SHA, exact assertion/check, artifact/hash, command/cwd/exit code, executor identity, verifier identity i verification method.

Authority jest append-only. Promocja do `INDEPENDENTLY_VERIFIED` tworzy nowy rekord z
`source_evidence_id`; rekord mechaniczny nie jest mutowany. Skill-verifier może promować wyłącznie
evidence dependency, a Engine odrzuca nieznane źródło, tę samą tożsamość i pustą metodę.

Sam hash outputu daje najwyżej `ARTIFACT_PRESENT`. `MECHANICALLY_VERIFIED` wymaga zarejestrowanego w
Engine deterministycznego postcondition validatora dla dokładnego `check_id`. Pola
`command/cwd/exit_code` zwrócone przez executor bez replay nie są traktowane jako wykonanie komendy.
Nowy native contract bez takiego validatora pozostaje fail-closed na poziomie artefaktu.

Legacy `/api/v1/evidence` nadal używa `VERIFIED + PASS` dla kompatybilności scorecardu. Ten status nie jest równoważny `INDEPENDENTLY_VERIFIED` v2 i nie może być używany jako taki dowód. Dla legacy komendy obowiązkowe są `command`, `cwd`, `exit_code`, `trace_id`, `execution_id`, `actor_id` oraz stdout albo artefakt. Fingerprint pełnego payloadu zapewnia idempotencję.

Scorecard ignoruje `UNVERIFIED`, `REJECTED`, `PARTIAL`, `BLOCKED` i `FAILED`.

Weryfikator domenowy:

```bash
python scripts/verify_scorecard.py --commit-sha <40-znakowy-sha>
```

Bez dowodu CI komenda kończy się kodem 2 i zapisuje uczciwy wynik 75/80. Przekazanie `--ci-evidence` jest akceptowane tylko dla JSON ze statusem PASS i SHA zgodnym z weryfikowanym commitem.
