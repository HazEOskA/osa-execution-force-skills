---
name: tools.capability-broker
description: Rozstrzyga dostęp do narzędzi wyłącznie na podstawie realnego rejestru narzędzi.
contract: contract.v2.yaml
---

# Broker możliwości narzędzi v2

## Cel zachowania

Rozstrzygnij każdy jawnie żądany identyfikator narzędzia względem realnej treści
`registry/tools.registry.yaml` w repozytorium: nadaj werdykt `GRANTED` z prawdziwym tierem
uprawnień albo `DENIED_UNKNOWN_TOOL` zgodnie z `default: deny` -- bez wykonywania
któregokolwiek z brokerowanych narzędzi.

## Czego skill NIE robi (jawnie)

- Nie wykonuje żadnego brokerowanego narzędzia (`repository.write`, `tests.run`, `shell.run`).
- Nie modyfikuje rejestru narzędzi ani żadnego innego pliku repozytorium.
- Nie nadaje uprawnienia narzędziu, którego nie ma w rejestrze.
- Nie zamienia tieru `BLACK` na ścieżkę approval -- `BLACK` to twarda odmowa.
- Nie deklaruje `INDEPENDENTLY_VERIFIED` dla własnego evidence.

## Metodologia domenowa

1. Odmów pracy bez lokalnej ścieżki repozytorium -- rejestr byłby nieczytelny.
2. Odmów pracy bez jawnych wymagań -- brokerage bez żądania byłby wymyślony.
3. Wyciągnij z wymagań identyfikatory w kształcie narzędzia (kropkowane, np. `git.status`).
4. Dla każdego identyfikatora sprawdź rejestr: obecny → `GRANTED` z realnym `permission`
   i opisem; nieobecny → `DENIED_UNKNOWN_TOOL` na mocy `default: deny`.
5. Policz `effective_permission` jako najbardziej restrykcyjny tier wśród nadanych narzędzi.
6. Jeśli którekolwiek nadane narzędzie ma tier `BLACK`, zatrzymaj misję odmową.

## Reguły decyzyjne

- Brak repozytorium → `ASK_USER`.
- Brak wymagań albo brak identyfikatora narzędzia w wymaganiach → `ASK_USER`.
- Nieczytelny lub niepoprawny rejestr → `ABORT`.
- Żądane narzędzie `BLACK` → `ABORT` (twarda odmowa).
- Zachowanie sprawdzane deterministycznie (replay rejestru) → nie używaj LLM judge.

## Invariants

- Każdy werdykt pochodzi z realnej treści `registry/tools.registry.yaml`.
- Identyfikator spoza rejestru jest zawsze odrzucany, nigdy nadawany na podstawie podobieństwa.
- Executor nie deklaruje wykonania żadnego brokerowanego narzędzia.
- `effective_permission` nigdy nie jest łagodniejszy niż najostrzejszy nadany tier.
- Skill nie patchuje identyfikatorów, repo/branch/SHA, permission ani historii wykonania.

## Red flags i anti-rationalization

- „`repo.write` to pewnie `repository.write`.” — niedozwolone; brak dokładnego wpisu to odmowa.
- „Tier RED, ale zadanie jest pilne, więc przepuśćmy.” — niedozwolone; tier pochodzi z rejestru.
- „`BLACK` można obejść zatwierdzeniem operatora.” — fałsz; `BLACK` nie ma ścieżki approval.
- „Skoro narzędzie zostało nadane, to znaczy, że zostało użyte.” — fałsz; brokerage to
  wyłącznie rozstrzygnięcie dostępu, nie wykonanie.

## Przykład

Wymaganie „mission needs git.status and deploy.production” daje dwa werdykty: `git.status`
→ `GRANTED`/`GREEN`, `deploy.production` → `GRANTED`/`RED`, a `effective_permission` misji
wynosi `RED`.

## Kontrprzykład

Wymaganie „mission needs kubernetes.apply” nie prowadzi do nadania uprawnienia przez analogię
do `deploy.production` -- `kubernetes.apply` nie istnieje w rejestrze, więc werdykt to
`DENIED_UNKNOWN_TOOL`, a misja nie zyskuje żadnego nowego dostępu.

## Stop i eskalacja

Zatrzymaj pracę i zapytaj użytkownika, gdy brak jest repozytorium, wymagań albo gdy wymagania
nie zawierają żadnego identyfikatora narzędzia. Zatrzymaj się odmową, gdy żądane narzędzie ma
tier `BLACK`.

## Verification gates

Wynik przechodzi tylko wtedy, gdy `tool_brokerage` istnieje, a niezależny read-only replay
Engine odtwarza z tego samego rejestru dokładnie te same werdykty, tiery, listy
`granted_tool_ids` i `denied_tool_ids` oraz to samo `effective_permission`.

## Failure recovery i transitions

- brak repozytorium / wymagań / żądania narzędzia → `ASK_USER`;
- nieczytelny rejestr → `ABORT`;
- żądany tier `BLACK` → `ABORT`;
- poprawny brokerage → `COMPLETE`;
- odrzucony kontrakt lub evidence → `DEBUG`.
