---
name: prompt.contract-engineering
description: Wyekstrahuj deterministycznie klauzule, ich moc obowiązywania i kryteria akceptacji.
contract: contract.v2.yaml
---

# Inżynieria kontraktów promptów v2

## Cel zachowania

Wyekstrahuj deterministycznie klauzule, ich moc obowiązywania i kryteria akceptacji; wykryj sprzeczności.

Wynik jest budowany deterministycznie i replayowany niezależnie przez Engine, więc nie może
zawierać niczego, czego realne źródło nie zawiera.

## Czego skill NIE robi (jawnie)

- Nie przepisuje ani nie poprawia żadnej klauzuli.
- Nie wnioskuje o intencji autora -- ekstrakcja jest leksykalna i tak oznaczona.
- Nie uznaje kontraktu za kompletny.
- Nie deklaruje `INDEPENDENTLY_VERIFIED` dla własnego evidence.

## Metodologia domenowa

1. Odmów pracy bez wymaganego wejścia (`requirements`) -- analiza bez źródła byłaby zgadywaniem.
2. Odczytaj realny stan: pliki repozytorium, wynik Git albo stan `MissionContext`.
3. Zbuduj typowany wynik wyłącznie z wartości zaobserwowanych.
4. Rzecz nieznaleziona jest raportowana jako brakująca, nigdy uzupełniana domyślną wartością.
5. Zwróć wynik jako artefakt, który Engine odtwarza niezależnie i porównuje co do bajtu.

## Reguły decyzyjne

- brak `requirements` → `ASK_USER`;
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

- „Autor pewnie miał na myśli X.” — niedozwolone; ekstrakcja jest leksykalna.
- „Kontrakt jest kompletny.” — niedozwolone; brak kryteriów akceptacji jest raportowany.
- „Brakującą wartość można uzupełnić rozsądnym domysłem.” — niedozwolone; brak jest brakiem.
- „Wynik wygląda kompletnie, więc jest prawdziwy.” — fałsz; prawdziwość rozstrzyga replay.

## Przykład

Klauzula „must log tokens” i „must not log tokens” dają wpis w `conflicts` ze wspólnym terminem `tokens`.

## Kontrprzykład

Klauzula bez „when/then/verified” trafia do `clauses_without_acceptance_criterion` zamiast zostać uznana za testowalną.

## Stop i eskalacja

Zatrzymaj pracę i zapytaj użytkownika, gdy brakuje wymaganego wejścia (`requirements`). Zatrzymaj się
bez wyniku, gdy realne źródło jest nieczytelne -- analiza bez źródła byłaby zmyślona.

## Verification gates

Wynik przechodzi tylko wtedy, gdy `prompt_contract_analysis` istnieje, a niezależny replay Engine
odtwarza go z tego samego wejścia dokładnie, pole po polu.

## Failure recovery i transitions

- brak `requirements` → `ASK_USER`;
- nieczytelne źródło → `ABORT`;
- analiza kompletna bez ustaleń blokujących → `COMPLETE` (`PASS`);
- analiza kompletna z ustaleniami blokującymi → `COMPLETE` (`PARTIAL`) z blockerem;
- odrzucony kontrakt lub evidence → `DEBUG`.
