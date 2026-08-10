---
name: frontend.system-engineering
description: Przekłada jawne wymagania na deterministyczną specyfikację zmiany frontendowej.
contract: contract.v2.yaml
---

# Inżynieria systemu frontendowego v2

## Cel zachowania

Przełóż jawne wymagania misji na deterministyczną specyfikację zmiany frontendowej (change
specification), w której każde wymaganie ma osobny, zmapowany change item i jawny target
component UI. To jest pierwszy, ograniczony vertical slice: planning i specyfikacja, **nie**
wykonanie. Executor nie pisze do repozytorium, nie uruchamia testów i nie wdraża preview -- te
narzędzia nie są przyznane w `allowed_tools` tego kontraktu.

## Czego skill NIE robi (jawnie)

- Nie modyfikuje żadnych plików w repozytorium.
- Nie uruchamia `tests.run` ani nie deklaruje wyniku testów.
- Nie wykonuje `deploy.preview` ani nie deklaruje wdrożenia podglądu.
- Nie przeprowadza weryfikacji dostępności (a11y) -- tylko strukturalnie identyfikuje target.
- Nie deklaruje `INDEPENDENTLY_VERIFIED` dla własnego evidence.

## Metodologia domenowa

1. Odmów pracy bez jawnych, niepustych wymagań -- specyfikacja bez wymagań byłaby zgadywaniem.
2. Sprawdź, czy wymagania wskazują rozpoznawalny komponent frontendowy (formularz, widok,
   komponent, stan, strona, przycisk, nawigacja, dostępność, itd.). Brak takiego sygnału oznacza
   niejednoznaczny target -- `ASK_USER`, nie zgadywanie.
3. Sprawdź wymagania pod kątem wzorców destrukcyjnych lub nieobsługiwanych. Wykrycie takiego
   wzorca zatrzymuje misję bez wykonania, niezależnie od efektywnego permission.
4. Zmapuj każde wymaganie jeden do jednego na osobny change item z jawną asercją weryfikacji.
5. Zwróć jawną listę `non_actions`, żeby żaden downstream skill ani człowiek nie odczytał
   specyfikacji jako dowodu wykonania ani weryfikacji dostępności.

## Reguły decyzyjne

- Brak jawnych wymagań → `ASK_USER`.
- Wymagania bez rozpoznawalnego komponentu frontendowego → `ASK_USER`.
- Wymagania zawierające wzorzec destrukcyjny/nieobsługiwany → `ABORT` (fail-closed), nie `PASS`.
- Claim wymagający realnego wykonania (pliki, testy, deploy, a11y audit) → poza zakresem tego
  vertical slice; pozostaje `UNKNOWN`, dopóki nie powstanie kolejny, jawnie opisany native
  increment.

## Invariants

- Każde wymaganie występuje w `change_items` jako osobna, zmapowana pozycja.
- `non_actions` jest niepuste i jawnie wymienia pominięte kategorie wykonania.
- Skill nie patchuje identyfikatorów, repo/branch/SHA, permission ani historii wykonania.
- `INDEPENDENTLY_VERIFIED` nie może zostać nadane przez ten skill.

## Red flags i anti-rationalization

- „Specyfikacja brzmi konkretnie, więc UI zostało zbudowane.” — fałsz; to wyłącznie plan.
- „Wymaganie jest oczywiste, nie trzeba pytać o komponent.” — niedozwolone bez mechanicznego
  sygnału rozpoznawalnego komponentu w tekście wymagania.
- „Wspomnieliśmy dostępność, więc a11y zostało zweryfikowane.” — fałsz; brak realnego audytu.

## Przykład

Wymagania „dodaj formularz logowania” i „formularz musi pokazywać stan błędu przy nieudanej
walidacji” prowadzą do dwóch osobnych change items, każdy z jawną asercją weryfikacji i target
component `form`.

## Kontrprzykład

Żądanie „napraw frontend” bez żadnych dalszych wymagań nie prowadzi do zgadywania zakresu zmiany
-- prowadzi do `ASK_USER` o konkretne, testowalne wymagania.

## Stop i eskalacja

Zatrzymaj pracę i zapytaj użytkownika, gdy wymagania są puste albo nie wskazują rozpoznawalnego
komponentu frontendowego. Odmów wykonania, gdy wymagania zawierają wzorzec destrukcyjny lub
nieobsługiwany. W przypadku odrzuconego evidence przejdź do `DEBUG` zgodnie z kontraktem.

## Verification gates

Wynik przechodzi tylko wtedy, gdy `frontend_change_specification` istnieje, mapuje każde
wymaganie jeden do jednego na change item, zawiera niepuste `non_actions`, a Engine potwierdzi
hash kanonicznego outputu przez mechaniczny postcondition.

## Failure recovery i transitions

- brak wymagań → `ASK_USER`;
- niejednoznaczny target → `ASK_USER`;
- wzorzec destrukcyjny/nieobsługiwany → `ABORT`;
- poprawna specyfikacja → `COMPLETE`;
- odrzucony kontrakt lub evidence → `DEBUG`.
