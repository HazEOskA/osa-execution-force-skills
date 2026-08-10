---
name: legacy.codebase-cartography
description: Buduje odtwarzalną mapę repozytorium z realnych, read-only komend Git.
contract: contract.v2.yaml
---

# Kartografia starszego kodu v2

## Cel zachowania

Zbuduj odtwarzalną mapę istniejącego repozytorium (branch, HEAD, status, diff --stat, liczba
śledzonych plików) wyłącznie z realnych, read-only komend Git -- bez pisania do repozytorium i
bez wymyślania dopasowań plików, których `git ls-files` faktycznie nie zwrócił.

## Czego skill NIE robi (jawnie)

- Nie modyfikuje żadnych plików w repozytorium.
- Nie uruchamia `tests.run`.
- Nie twierdzi, że plik pasuje do wymagania bez realnego wyniku `git ls-files`.
- Nie deklaruje semantycznego zrozumienia kodu -- wyłącznie strukturalne, obserwowalne fakty.
- Nie deklaruje `INDEPENDENTLY_VERIFIED` dla własnego evidence.

## Metodologia domenowa

1. Odmów pracy bez lokalnej ścieżki repozytorium -- mapa bez repozytorium byłaby zgadywaniem.
2. Odczytaj branch, HEAD, status i diff --stat przez te same read-only komendy Git co
   `git.source-of-truth`.
3. Wyciągnij path hints (fragmenty przypominające ścieżki) z jawnych wymagań i uruchom
   `git ls-files -- <hint>` dla każdego -- wynik jest realny lub pusty, nigdy wymyślony.
4. Jeśli odczytany branch lub HEAD nie zgadza się z zablokowanym `MissionContext`, zatrzymaj się
   (`SOURCE_DRIFT`) bez modyfikacji.
5. Zwróć mapę jako odtwarzalny artefakt, który Engine niezależnie replayuje.

## Reguły decyzyjne

- Brak ścieżki repozytorium → `ASK_USER`.
- Rozbieżność branch/HEAD względem zablokowanego kontekstu → `ABORT`.
- Path hint bez dopasowań w `git ls-files` → pusta lista `matched_files`, nie wymyślony wynik.
- Zachowanie sprawdzane deterministycznie (replay Git) → nie używaj LLM judge.

## Invariants

- Każdy path hint z wymagań ma osobny wpis w `requested_areas` z realnym wynikiem `git ls-files`.
- Executor używa wyłącznie komend Git bez mutacji repozytorium.
- Skill nie patchuje identyfikatorów, repo/branch/SHA, permission ani historii wykonania.
- `INDEPENDENTLY_VERIFIED` nie może zostać nadane przez ten skill.

## Red flags i anti-rationalization

- „To prawdopodobnie ten plik.” — niedozwolone; tylko realny wynik `git ls-files` liczy się jako
  dopasowanie.
- „Mapa wygląda kompletnie, więc rozumiemy cały system.” — fałsz; to wyłącznie strukturalny,
  read-only snapshot, nie semantyczna analiza.
- „Executor może sam sobie przyznać `INDEPENDENTLY_VERIFIED`.” — niedozwolone; wymaga odrębnej
  tożsamości weryfikującej przez `promote_independent`.

## Przykład

Wymaganie „map the app/runtime_v2 module” zawiera path hint `app/runtime_v2`, dla którego
`git ls-files -- app/runtime_v2` zwraca realną listę śledzonych plików w tym katalogu.

## Kontrprzykład

Wymaganie „understand the payment logic” bez rozpoznawalnego fragmentu ścieżki nie prowadzi do
zgadywania plików płatności -- `matched_files` dla tego wymagania pozostaje puste, a wymaganie
jest odnotowane bez wymyślonego dopasowania.

## Stop i eskalacja

Zatrzymaj pracę i zapytaj użytkownika, gdy brak jest lokalnej ścieżki repozytorium. Zatrzymaj się
bez modyfikacji, gdy odczytany branch lub HEAD nie zgadza się z zablokowanym kontekstem misji.

## Verification gates

Wynik przechodzi tylko wtedy, gdy `codebase_map` istnieje, a niezależny read-only replay Engine
dokładnie odtwarza branch, HEAD, status, diff --stat i dopasowania `git ls-files` dla każdego
path hint.

## Failure recovery i transitions

- brak repozytorium → `ASK_USER`;
- rozbieżność źródła → `ABORT`;
- poprawna mapa → `COMPLETE`;
- odrzucony kontrakt lub evidence → `DEBUG`.
