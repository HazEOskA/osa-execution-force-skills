---
name: model.reasoning-router
description: Oceń deterministycznie kwalifikację modeli wyłącznie na podstawie jawnie zadeklarowanych metadanych.
contract: contract.v2.yaml
---

# Router rozumowania modeli v2

## Cel zachowania

Oceń deterministycznie kwalifikację modeli wyłącznie na podstawie jawnie zadeklarowanych metadanych.

Wynik jest budowany deterministycznie i replayowany niezależnie przez Engine, więc nie może
zawierać niczego, czego realne źródło nie zawiera.

## Czego skill NIE robi (jawnie)

- Nie wywołuje żadnego modelu ani API dostawcy.
- Nie deklaruje jakości ani opóźnienia modelu -- pola pomiarowe pozostają `null`.
- Nie wybiera modelu dla misji.
- Nie deklaruje `INDEPENDENTLY_VERIFIED` dla własnego evidence.

## Metodologia domenowa

1. Odmów pracy bez wymaganego wejścia (`known_facts`) -- analiza bez źródła byłaby zgadywaniem.
2. Odczytaj realny stan: pliki repozytorium, wynik Git albo stan `MissionContext`.
3. Zbuduj typowany wynik wyłącznie z wartości zaobserwowanych.
4. Rzecz nieznaleziona jest raportowana jako brakująca, nigdy uzupełniana domyślną wartością.
5. Zwróć wynik jako artefakt, który Engine odtwarza niezależnie i porównuje co do bajtu.

## Reguły decyzyjne

- brak `known_facts` → `ASK_USER`;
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

- „Ten model jest szybszy.” — niedozwolone bez pomiaru; `measured_latency_ms` pozostaje `null`.
- „Brak deklaracji pewnie znaczy, że umie.” — fałsz; brak deklaracji to `UNKNOWN`.
- „Brakującą wartość można uzupełnić rozsądnym domysłem.” — niedozwolone; brak jest brakiem.
- „Wynik wygląda kompletnie, więc jest prawdziwy.” — fałsz; prawdziwość rozstrzyga replay.

## Przykład

Model bez zadeklarowanego pola `capabilities` dostaje `eligibility: UNKNOWN`, nie `ELIGIBLE`.

## Kontrprzykład

Model nie jest uznany za lepszy od innego -- nie ma zmierzonej jakości, więc ranking byłby wymyślony.

## Stop i eskalacja

Zatrzymaj pracę i zapytaj użytkownika, gdy brakuje wymaganego wejścia (`known_facts`). Zatrzymaj się
bez wyniku, gdy realne źródło jest nieczytelne -- analiza bez źródła byłaby zmyślona.

## Verification gates

Wynik przechodzi tylko wtedy, gdy `model_routing_analysis` istnieje, a niezależny replay Engine
odtwarza go z tego samego wejścia dokładnie, pole po polu.

## Failure recovery i transitions

- brak `known_facts` → `ASK_USER`;
- nieczytelne źródło → `ABORT`;
- analiza kompletna bez ustaleń blokujących → `COMPLETE` (`PASS`);
- analiza kompletna z ustaleniami blokującymi → `COMPLETE` (`PARTIAL`) z blockerem;
- odrzucony kontrakt lub evidence → `DEBUG`.
