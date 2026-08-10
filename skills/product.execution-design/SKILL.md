---
name: product.execution-design
description: Przekłada jawne wymagania na deterministyczną specyfikację przepływu wykonania.
contract: contract.v2.yaml
---

# Projektowanie wykonania produktu v2

## Cel zachowania

Przełóż jawne wymagania misji na deterministyczny przepływ wykonania (execution flow
specification), w którym każde wymaganie ma osobny, uporządkowany krok, mierzalny outcome i
explicit success criteria. To jest pierwszy, ograniczony vertical slice: planning i specyfikacja,
**nie** implementacja, badania użytkownika ani walidacja rynkowa.

## Czego skill NIE robi (jawnie)

- Nie implementuje żadnej funkcjonalności ani nie modyfikuje repozytorium.
- Nie przeprowadza badań użytkownika ani walidacji rynkowej.
- Nie deklaruje harmonogramu ani estymacji czasu.
- Nie deklaruje `INDEPENDENTLY_VERIFIED` dla własnego evidence.

## Metodologia domenowa

1. Odmów pracy bez jawnych, niepustych wymagań -- przepływ bez wymagań byłby zgadywaniem.
2. Sprawdź, czy każde wymaganie zawiera rozpoznawalną, mierzalną frazę outcome (np. deliver,
   reduce, increase, enable, provide, ensure, validate, launch). Brak takiego sygnału oznacza
   niemierzalne wymaganie -- `ASK_USER`, nie wymyślanie kryterium sukcesu.
3. Sprawdź wymagania pod kątem wzorców destrukcyjnych lub nieobsługiwanych. Wykrycie takiego
   wzorca zatrzymuje misję bez wykonania, niezależnie od efektywnego permission.
4. Zmapuj każde wymaganie jeden do jednego na osobny, uporządkowany krok z jawnym outcome i
   success criteria.
5. Zwróć jawny `non_scope`, żeby żaden downstream skill ani człowiek nie odczytał specyfikacji
   jako dowodu implementacji.

## Reguły decyzyjne

- Brak jawnych wymagań → `ASK_USER`.
- Wymaganie bez mierzalnej frazy outcome → `ASK_USER`.
- Wymagania zawierające wzorzec destrukcyjny/nieobsługiwany → `ABORT` (fail-closed), nie `PASS`.
- Zachowanie sprawdzane deterministycznie (mapowanie wymagań) → nie używaj LLM judge.

## Invariants

- Każde wymaganie występuje w `steps` jako osobny, uporządkowany krok.
- `non_scope` jest niepuste i jawnie wymienia pominięte kategorie (implementacja, badania,
  walidacja rynkowa, harmonogram).
- Skill nie patchuje identyfikatorów, repo/branch/SHA, permission ani historii wykonania.
- `INDEPENDENTLY_VERIFIED` nie może zostać nadane przez ten skill.

## Red flags i anti-rationalization

- „Przepływ brzmi konkretnie, więc funkcja została zbudowana.” — fałsz; to wyłącznie plan.
- „Wymaganie jest oczywiste, nie trzeba pytać o mierzalny outcome.” — niedozwolone bez
  mechanicznego sygnału mierzalnej frazy w tekście wymagania.
- „Executor może sam sobie przyznać `INDEPENDENTLY_VERIFIED`.” — niedozwolone; wymaga odrębnej
  tożsamości weryfikującej przez `promote_independent`.

## Przykład

Wymaganie „reduce checkout abandonment by validating the cart before payment” prowadzi do jednego
kroku z jawnym outcome i success criteria zmapowanym na to wymaganie.

## Kontrprzykład

Żądanie „make the product better” bez żadnych dalszych wymagań nie prowadzi do zgadywania
mierzalnego outcome -- prowadzi do `ASK_USER` o konkretne, mierzalne wymagania.

## Stop i eskalacja

Zatrzymaj pracę i zapytaj użytkownika, gdy wymagania są puste albo nie zawierają rozpoznawalnej
mierzalnej frazy outcome. Odmów wykonania, gdy wymagania zawierają wzorzec destrukcyjny lub
nieobsługiwany. W przypadku odrzuconego evidence przejdź do `DEBUG` zgodnie z kontraktem.

## Verification gates

Wynik przechodzi tylko wtedy, gdy `execution_flow_specification` istnieje, mapuje każde wymaganie
jeden do jednego na krok z outcome i success criteria, zawiera niepusty `non_scope`, a Engine
potwierdzi hash kanonicznego outputu przez mechaniczny postcondition.

## Failure recovery i transitions

- brak wymagań → `ASK_USER`;
- niemierzalne wymaganie → `ASK_USER`;
- wzorzec destrukcyjny/nieobsługiwany → `ABORT`;
- poprawna specyfikacja → `COMPLETE`;
- odrzucony kontrakt lub evidence → `DEBUG`.
