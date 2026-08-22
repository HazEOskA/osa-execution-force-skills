---
name: core.operator-intent
description: Deterministycznie klasyfikuje bieżącą wiadomość Operatora bez przejmowania routingu.
contract: contract.v2.yaml
---

# Operator Intent v1

## Cel zachowania

Odtwórz bieżącą wiadomość Operatora bez parafrazy i przypisz dokładnie jedną klasyfikację
GOD LAYER. RuntimeV2 wykonuje ten sam builder przed routingiem oraz replayuje wynik jako
mechaniczny postcondition natywnego skilla.

## Granice ownership

- Skill nie routuje i nie wybiera innych skilli.
- Nie zastępuje `god-layer.mission-command`, który odczytuje stan misji.
- Nie zastępuje `prompt.contract-engineering`, który analizuje wymagania leksykalne.
- Nie mutuje aktywnej misji.

## Reguły

1. Jawny samodzielny `STOP` to `STOP_COMMAND`.
2. Jawne zamknięcie sesji to `SESSION_CLOSE`.
3. Garage i side idea mają pierwszeństwo przed zwykłym wejściem misji.
4. Korekta lub nowy priorytet wymagają jawnego markera.
5. Brak wiadomości daje UNKNOWN/BLOCKED, nigdy wymyśloną intencję.

## Verification gate

Engine ponownie uruchamia ten sam deterministyczny builder na ograniczonej projekcji kontekstu
i wymaga dokładnej zgodności wszystkich pól outputu.
