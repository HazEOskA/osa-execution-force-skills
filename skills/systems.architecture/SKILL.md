---
name: systems.architecture
description: Odczytaj realną topologię modułów, zależności i entrypointów oraz wykryj sprzeczności między faktycznymi artefaktami.
contract: contract.v2.yaml
---

# Architektura systemów v2

## Cel zachowania

Odczytaj realną topologię modułów, zależności i entrypointów oraz wykryj sprzeczności między faktycznymi artefaktami.

Wynik jest budowany deterministycznie i replayowany niezależnie przez Engine, więc nie może
zawierać niczego, czego realne źródło nie zawiera.

## Czego skill NIE robi (jawnie)

- Nie proponuje architektury docelowej -- raportuje stan zaobserwowany.
- Nie modyfikuje żadnego modułu, manifestu ani konfiguracji.
- Nie ocenia jakości architektury; sprzeczność to rozbieżność dwóch realnych plików.
- Nie deklaruje `INDEPENDENTLY_VERIFIED` dla własnego evidence.

## Metodologia domenowa

1. Odmów pracy bez wymaganego wejścia (`repository`) -- analiza bez źródła byłaby zgadywaniem.
2. Odczytaj realny stan: pliki repozytorium, wynik Git albo stan `MissionContext`.
3. Zbuduj typowany wynik wyłącznie z wartości zaobserwowanych.
4. Rzecz nieznaleziona jest raportowana jako brakująca, nigdy uzupełniana domyślną wartością.
5. Zwróć wynik jako artefakt, który Engine odtwarza niezależnie i porównuje co do bajtu.

## Reguły decyzyjne

- brak `repository` → `ASK_USER`;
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

- „To wygląda na monolit, więc trzeba rozbić.” — niedozwolone; to ocena, nie obserwacja.
- „Moduł pewnie importuje X.” — niedozwolone; liczy się realny wynik parsowania importów.
- „Brakującą wartość można uzupełnić rozsądnym domysłem.” — niedozwolone; brak jest brakiem.
- „Wynik wygląda kompletnie, więc jest prawdziwy.” — fałsz; prawdziwość rozstrzyga replay.

## Przykład

pyproject `requires-python >=3.12` przy `FROM python:3.11` w Dockerfile daje sprzeczność `python-version-mismatch` z obiema ścieżkami źródłowymi.

## Kontrprzykład

Brak warstwy cache nie jest raportowany jako wada architektury -- builder nie zna wzorca docelowego i nie zgaduje go.

## Stop i eskalacja

Zatrzymaj pracę i zapytaj użytkownika, gdy brakuje wymaganego wejścia (`repository`). Zatrzymaj się
bez wyniku, gdy realne źródło jest nieczytelne -- analiza bez źródła byłaby zmyślona.

## Verification gates

Wynik przechodzi tylko wtedy, gdy `architecture_analysis` istnieje, a niezależny replay Engine
odtwarza go z tego samego wejścia dokładnie, pole po polu.

## Failure recovery i transitions

- brak `repository` → `ASK_USER`;
- nieczytelne źródło → `ABORT`;
- analiza kompletna bez ustaleń blokujących → `COMPLETE` (`PASS`);
- analiza kompletna z ustaleniami blokującymi → `COMPLETE` (`PARTIAL`) z blockerem;
- odrzucony kontrakt lub evidence → `DEBUG`.
