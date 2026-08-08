# Historyczna macierz 80/80 — INVALIDATED

Ten raport nie jest ważnym acceptance evidence. Poprzedni generator przypisywał jeden exit code
całej kategorii wielu odrębnym claimom, więc `80/80 PASS` było silniejsze niż faktyczny dowód.

Aktualny generator zapisuje `reports/acceptance-v2.json` i `reports/ACCEPTANCE_V2.md`. Każdy check
ma własny identyfikator testcase JUnit, exact assertion, exact execution, commit SHA i osobny
artefakt. Pliki `reports/acceptance-evidence/a.txt`–`i.txt` pozostają wyłącznie historycznym stdout i
nie nadają statusu żadnemu claimowi.
