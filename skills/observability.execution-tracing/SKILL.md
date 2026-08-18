---
name: observability.execution-tracing
description: Zrekonstruuj oś czasu misji z realnych zdarzeń RuntimeV2 i wykryj luki, przerwania łańcucha i niemożliwe przejścia.
contract: contract.v2.yaml
---

# Śledzenie wykonania v2

## Cel zachowania

Zrekonstruuj oś czasu misji z realnych zdarzeń RuntimeV2 i wykryj luki, przerwania łańcucha i niemożliwe przejścia.

Wynik jest budowany deterministycznie i replayowany niezależnie przez Engine, więc nie może
zawierać niczego, czego realne źródło nie zawiera.

## Czego skill NIE robi (jawnie)

- Nie odczytuje metryk ani tras z systemu zewnętrznego -- `metrics.read` nie należy do narzędzi tego skilla i nie ma skonfigurowanego providera zewnętrznego.
- Nie deklaruje, że tracing jest zdrowy.
- Nie uzupełnia brakujących zdarzeń wartością domyślną.
- Nie deklaruje `INDEPENDENTLY_VERIFIED` dla własnego evidence.

## Metodologia domenowa

1. Odmów pracy bez wymaganego wejścia (`completed_skills`) -- analiza bez źródła byłaby zgadywaniem.
2. Odczytaj realny stan: pliki repozytorium, wynik Git albo stan `MissionContext`.
3. Zbuduj typowany wynik wyłącznie z wartości zaobserwowanych.
4. Rzecz nieznaleziona jest raportowana jako brakująca, nigdy uzupełniana domyślną wartością.
5. Zwróć wynik jako artefakt, który Engine odtwarza niezależnie i porównuje co do bajtu.

## Reguły decyzyjne

- brak `completed_skills` → `ASK_USER`;
- nieczytelne źródło → `ABORT`;
- ustalenia blokujące → `PARTIAL` z jawnym blockerem misji, nigdy `PASS`;
- zachowanie sprawdzane deterministycznie (replay) → nie używaj LLM judge.

## Invariants

- Każda wartość wyniku pochodzi z realnego źródła.
- Ten sam projection daje identyczny wynik -- replay wymaga równości co do bajtu.
- Skill nie patchuje identyfikatorów, repo/branch/SHA, permission ani historii wykonania.
- `INDEPENDENTLY_VERIFIED` nie może zostać nadane przez ten skill.
- Skill deklaruje wyłącznie narzędzia o potwierdzonym backingu
  (`registry/capability_backing.v1.yaml`).

## Red flags i anti-rationalization

- „Tracing wygląda zdrowo.” — niedozwolone; raportowana jest zawartość rekordów.
- „Brakujące zdarzenie pewnie się zgubiło.” — niedozwolone; brak jest odnotowany jako luka.
- „Brakującą wartość można uzupełnić rozsądnym domysłem.” — niedozwolone; brak jest brakiem.
- „Wynik wygląda kompletnie, więc jest prawdziwy.” — fałsz; prawdziwość rozstrzyga replay.

## Przykład

Zdarzenie, którego `parent_hash` nie zgadza się z poprzednim `event_hash`, trafia do `hash_chain_breaks`.

## Kontrprzykład

Skill ukończony bez odpowiadającego `evidence_ref` trafia do `completed_skills_without_evidence`, a nie jest cicho uznany za udowodniony.

## Stop i eskalacja

Zatrzymaj pracę i zapytaj użytkownika, gdy brakuje wymaganego wejścia (`completed_skills`). Zatrzymaj się
bez wyniku, gdy realne źródło jest nieczytelne -- analiza bez źródła byłaby zmyślona.

## Verification gates

Wynik przechodzi tylko wtedy, gdy `execution_trace_analysis` istnieje, a niezależny replay Engine
odtwarza go z tego samego wejścia dokładnie, pole po polu.

## Failure recovery i transitions

- brak `completed_skills` → `ASK_USER`;
- nieczytelne źródło → `ABORT`;
- analiza kompletna bez ustaleń blokujących → `COMPLETE` (`PASS`);
- analiza kompletna z ustaleniami blokującymi → `COMPLETE` (`PARTIAL`) z blockerem;
- odrzucony kontrakt lub evidence → `DEBUG`.
