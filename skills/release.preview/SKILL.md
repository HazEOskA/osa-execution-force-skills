---
name: release.preview
description: Oceń realną gotowość preview z konfiguracji CI, build i compose.
contract: contract.v2.yaml
---

# Wydanie podglądowe v2

## Cel zachowania

Oceń realną gotowość preview z konfiguracji CI, build i compose; wykonanie wdrożenia zwróć jako jawnie niemożliwe.

Wynik jest budowany deterministycznie i replayowany niezależnie przez Engine, więc nie może
zawierać niczego, czego realne źródło nie zawiera.

## Czego skill NIE robi (jawnie)

- Nie wykonuje wdrożenia -- `deploy.preview` nie ma implementacji.
- Nie weryfikuje środowiska po wdrożeniu -- nie wykonuje żadnego wdrożenia, a `health.check` nie należy do narzędzi tego skilla.
- `deployment_performed` i `deployment_verified` pozostają `false`.
- Nie deklaruje `INDEPENDENTLY_VERIFIED` dla własnego evidence.

## Metodologia domenowa

1. Odmów pracy bez wymaganego wejścia (`repository`, `requirements`) -- analiza bez źródła byłaby zgadywaniem.
2. Odczytaj realny stan: pliki repozytorium, wynik Git albo stan `MissionContext`.
3. Zbuduj typowany wynik wyłącznie z wartości zaobserwowanych.
4. Rzecz nieznaleziona jest raportowana jako brakująca, nigdy uzupełniana domyślną wartością.
5. Zwróć wynik jako artefakt, który Engine odtwarza niezależnie i porównuje co do bajtu.

## Reguły decyzyjne

- brak `repository` → `ASK_USER`;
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

- „Preview wdrożone.” — niedozwolone; nic nie zostało wdrożone.
- „CI zielone, więc środowisko działa.” — fałsz; to dwie różne rzeczy.
- „Brakującą wartość można uzupełnić rozsądnym domysłem.” — niedozwolone; brak jest brakiem.
- „Wynik wygląda kompletnie, więc jest prawdziwy.” — fałsz; prawdziwość rozstrzyga replay.

## Przykład

Żądanie „deploy the preview” daje `execution_status: EXECUTOR_MISSING` i `blocking_reasons` z brakującą zdolnością.

## Kontrprzykład

Kompletna konfiguracja CI nie podnosi `deployment_performed` do `true` -- gotowość to nie wykonanie.

## Stop i eskalacja

Zatrzymaj pracę i zapytaj użytkownika, gdy brakuje wymaganego wejścia (`repository`, `requirements`). Zatrzymaj się
bez wyniku, gdy realne źródło jest nieczytelne -- analiza bez źródła byłaby zmyślona.

## Verification gates

Wynik przechodzi tylko wtedy, gdy `preview_release_analysis` istnieje, a niezależny replay Engine
odtwarza go z tego samego wejścia dokładnie, pole po polu.

## Failure recovery i transitions

- brak `repository` → `ASK_USER`;
- brak `requirements` → `ASK_USER`;
- nieczytelne źródło → `ABORT`;
- analiza kompletna bez ustaleń blokujących → `COMPLETE` (`PASS`);
- analiza kompletna z ustaleniami blokującymi → `COMPLETE` (`PARTIAL`) z blockerem;
- odrzucony kontrakt lub evidence → `DEBUG`.
