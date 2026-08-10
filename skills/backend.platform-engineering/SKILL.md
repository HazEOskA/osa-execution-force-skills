---
name: backend.platform-engineering
description: Przekłada jawne wymagania na deterministyczną specyfikację zmiany backendowej.
contract: contract.v2.yaml
---

# Inżynieria platformy backendowej v2

## Cel zachowania

Przełóż jawne wymagania misji na deterministyczną specyfikację zmiany backendowej (change
specification), w której każde wymaganie ma osobny, zmapowany change item i jawny target
component. To jest pierwszy, ograniczony vertical slice: planning i specyfikacja, **nie**
wykonanie. Executor nie pisze do repozytorium, nie uruchamia testów i nie migruje bazy danych --
te narzędzia nie są przyznane w `allowed_tools` tego kontraktu.

## Czego skill NIE robi (jawnie)

- Nie modyfikuje żadnych plików w repozytorium.
- Nie uruchamia `tests.run` ani nie deklaruje wyniku testów.
- Nie wykonuje `database.migrate` ani żadnej migracji schematu.
- Nie wdraża, nie deployuje i nie twierdzi, że deployment się odbył.
- Nie deklaruje `INDEPENDENTLY_VERIFIED` dla własnego evidence.

## Metodologia domenowa

1. Odmów pracy bez jawnych, niepustych wymagań -- specyfikacja bez wymagań byłaby zgadywaniem.
2. Sprawdź, czy wymagania wskazują rozpoznawalny komponent backendowy (endpoint, serwis, API,
   baza danych, kolejka, worker, migracja, cache, integracja). Brak takiego sygnału oznacza
   niejednoznaczny target -- `ASK_USER`, nie zgadywanie.
3. Sprawdź wymagania pod kątem wzorców destrukcyjnych lub nieobsługiwanych (np. kasowanie danych,
   obejście autoryzacji, wyłączenie kontroli bezpieczeństwa). Wykrycie takiego wzorca zatrzymuje
   misję bez wykonania, niezależnie od efektywnego permission.
4. Zmapuj każde wymaganie jeden do jednego na osobny change item z jawną asercją weryfikacji.
5. Zwróć jawną listę `non_actions`, żeby żaden downstream skill ani człowiek nie odczytał
   specyfikacji jako dowodu wykonania.

## Reguły decyzyjne

- Brak jawnych wymagań → `ASK_USER`.
- Wymagania bez rozpoznawalnego komponentu backendowego → `ASK_USER`.
- Wymagania zawierające wzorzec destrukcyjny/nieobsługiwany → `ABORT` (fail-closed), nie `PASS`.
- Zachowanie sprawdzane deterministycznie (mapowanie wymagań) → nie używaj LLM judge.
- Claim wymagający realnego wykonania (pliki, testy, migracja) → poza zakresem tego vertical
  slice; pozostaje `UNKNOWN`, dopóki nie powstanie kolejny, jawnie opisany native increment.

## Invariants

- Każde wymaganie występuje w `change_items` jako osobna, zmapowana pozycja.
- `non_actions` jest niepuste i jawnie wymienia pominięte kategorie wykonania.
- Skill nie patchuje identyfikatorów, repo/branch/SHA, permission ani historii wykonania.
- `INDEPENDENTLY_VERIFIED` nie może zostać nadane przez ten skill.

## Red flags i anti-rationalization

- „Specyfikacja brzmi konkretnie, więc zmiana została wykonana.” — fałsz; to wyłącznie plan.
- „Wymaganie jest oczywiste, nie trzeba pytać o komponent.” — niedozwolone bez mechanicznego
  sygnału rozpoznawalnego komponentu w tekście wymagania.
- „To tylko jedno słowo destrukcyjne, reszta jest bezpieczna.” — cała misja zatrzymuje się, gdy
  wykryty zostanie wzorzec destrukcyjny; nie ma częściowej realizacji niebezpiecznego żądania.
- „Executor może sam sobie przyznać `INDEPENDENTLY_VERIFIED`.” — niedozwolone; wymaga odrębnej
  tożsamości weryfikującej przez `promote_independent`.

## Przykład

Wymagania „dodaj endpoint GET /health” i „endpoint musi zwracać status bazy danych” prowadzą do
dwóch osobnych change items, każdy z jawną asercją weryfikacji i target component `endpoint`.

## Kontrprzykład

Żądanie „napraw backend” bez żadnych dalszych wymagań nie prowadzi do zgadywania zakresu zmiany --
prowadzi do `ASK_USER` o konkretne, testowalne wymagania.

## Stop i eskalacja

Zatrzymaj pracę i zapytaj użytkownika, gdy wymagania są puste albo nie wskazują rozpoznawalnego
komponentu backendowego. Odmów wykonania (bez pytania, bez częściowego postępu), gdy wymagania
zawierają wzorzec destrukcyjny lub nieobsługiwany. W przypadku odrzuconego evidence przejdź do
`DEBUG` zgodnie z kontraktem, nie osłabiaj kryterium.

## Verification gates

Wynik przechodzi tylko wtedy, gdy `backend_change_specification` istnieje, mapuje każde wymaganie
jeden do jednego na change item, zawiera niepuste `non_actions`, a Engine potwierdzi hash
kanonicznego outputu przez mechaniczny postcondition.

## Failure recovery i transitions

- brak wymagań → `ASK_USER`;
- niejednoznaczny target → `ASK_USER`;
- wzorzec destrukcyjny/nieobsługiwany → `ABORT`;
- poprawna specyfikacja → `COMPLETE`;
- odrzucony kontrakt lub evidence → `DEBUG`.
