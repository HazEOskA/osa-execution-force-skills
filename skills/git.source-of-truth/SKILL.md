---
name: git.source-of-truth
description: Chroni historię, zakres zmian i odtwarzalność pracy w kanonicznym repozytorium.
contract: contract.v2.yaml
---

# Git jako źródło prawdy v2

## Cel zachowania

Potwierdź dokładny lokalny top-level, branch, HEAD, stan worktree i origin przed działaniem. Ten skill
jest read-only: jego wynikiem jest zweryfikowany snapshot, nie commit, checkout ani naprawa repo.

## Procedura specjalistyczna

1. Wymagaj permission `YELLOW` i engine-verified approvalu przed pierwszą komendą.
2. Rozwiąż podaną ścieżkę i odczytaj `git rev-parse --show-toplevel`.
3. Odczytaj branch, pełny HEAD SHA, `status --short` oraz URL `origin`, jeśli istnieje.
4. Porównaj branch i SHA z zablokowanym MissionContext bez ich modyfikowania.
5. Zwróć pełny ustrukturyzowany snapshot oraz kanoniczny hash outputu.
6. Pozwól Engine wykonać osobny read-only replay wszystkich odczytów.

## Invariants i zakazane działania

- Zakazane: `checkout`, `switch`, `reset`, `clean`, `pull`, `fetch`, `merge`, `rebase`, `commit`,
  `push`, zapis configu i modyfikacja plików.
- Brak `origin` jest wartością snapshotu, nie automatycznym błędem.
- Dirty worktree jest obserwacją; nie wolno go czyścić ani ukrywać.
- Branch/SHA drift oznacza `BLOCKED/ABORT`, nie automatyczne dostosowanie oczekiwań.
- HTTP 200, obecność `.git` albo self-reported PASS nie spełniają completion criterion.

## Red flags i anti-rationalization

- „Katalog nazywa się jak repo, więc to właściwe repo.” — wymagany top-level Git.
- „HEAD wygląda podobnie.” — wymagany pełny SHA i exact equality.
- „Mogę zrobić checkout, żeby dopasować branch.” — zakazane; to ukrywa DRIFT.
- „Executor już uruchomił Git, więc replay jest zbędny.” — self-report nie jest mechanical evidence.
- „SKILL.md został skopiowany do hosta.” — to nie dowodzi behavioral integration.

## Przykład i kontrprzykład

Poprawny wynik zawiera absolutny top-level, `feat/example`, 40-znakowy HEAD, dokładne linie statusu i
origin; verifier odczytuje je ponownie i porównuje cały obiekt.

Niepoprawny wynik to `{ "status": "PASS", "repo": "prawdopodobnie właściwe" }` bez komend,
snapshotu, hasha i replayu.

## Stop, recovery i transitions

- brak ścieżki → `ASK_USER`;
- nieistniejący/non-Git katalog → `ABORT` z blockerem;
- drift branch/SHA → `ABORT`, bez mutacji;
- replay mismatch → `DEBUG`;
- pełna zgodność i mechaniczne evidence → `COMPLETE`.
