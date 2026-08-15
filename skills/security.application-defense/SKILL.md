---
name: security.application-defense
description: Sprawdź deterministycznie obecność konkretnych kontroli bezpieczeństwa w realnym kodzie i konfiguracji.
contract: contract.v2.yaml
---

# Obrona bezpieczeństwa aplikacji v2

## Cel zachowania

Sprawdź deterministycznie obecność konkretnych kontroli bezpieczeństwa w realnym kodzie i konfiguracji.

Wynik jest budowany deterministycznie i replayowany niezależnie przez Engine, więc nie może
zawierać niczego, czego realne źródło nie zawiera.

## Czego skill NIE robi (jawnie)

- Nie uruchamia skanera podatności -- w repozytorium nie ma bazy CVE.
- Nie wykonuje żadnego żądania sieciowego ani testu penetracyjnego.
- Nie deklaruje, że aplikacja jest bezpieczna.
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

- „Znaleziono podatność krytyczną.” — niedozwolone bez realnego skanera; ten skill go nie ma.
- „Wszystkie kontrole obecne, więc aplikacja jest bezpieczna.” — fałsz; obecność kontroli to nie dowód skuteczności.
- „Brakującą wartość można uzupełnić rozsądnym domysłem.” — niedozwolone; brak jest brakiem.
- „Wynik wygląda kompletnie, więc jest prawdziwy.” — fałsz; prawdziwość rozstrzyga replay.

## Przykład

Brak `compare_digest` w `app/security.py` daje `constant-time-key-comparison` w `absent_controls`, z jawną ścieżką źródłową.

## Kontrprzykład

Nie jest raportowana żadna podatność CVE ani wersja zależności jako „ryzykowna” -- builder nie ma danych, na których mógłby to oprzeć.

## Stop i eskalacja

Zatrzymaj pracę i zapytaj użytkownika, gdy brakuje wymaganego wejścia (`repository`). Zatrzymaj się
bez wyniku, gdy realne źródło jest nieczytelne -- analiza bez źródła byłaby zmyślona.

## Verification gates

Wynik przechodzi tylko wtedy, gdy `security_posture_analysis` istnieje, a niezależny replay Engine
odtwarza go z tego samego wejścia dokładnie, pole po polu.

## Failure recovery i transitions

- brak `repository` → `ASK_USER`;
- nieczytelne źródło → `ABORT`;
- analiza kompletna bez ustaleń blokujących → `COMPLETE` (`PASS`);
- analiza kompletna z ustaleniami blokującymi → `COMPLETE` (`PARTIAL`) z blockerem;
- odrzucony kontrakt lub evidence → `DEBUG`.
