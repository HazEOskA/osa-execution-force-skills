---
name: audit.anti-shortcut
description: Wykrywa atrapy, pominięte bramy i deklaracje pozbawione dowodów.
contract: contract.v2.yaml
---

# Audyt anty-skrótowy v2

## Cel zachowania

Niezależnie sprawdź rezultat poprzedniego skilla pod kątem skrótów, nieudowodnionych claimów,
pominiętych negatywnych ścieżek i osłabienia completion criteria.

## Procedura specjalistyczna

1. Odczytaj wyłącznie potrzebny fact z MissionContext; nie ufaj deklaracji producenta.
2. Sprawdź wymagane pola i niezmienniki mechanicznie.
3. Oddziel obecność artefaktu od udowodnionego zachowania.
4. Wypisz konkretne red flags; ogólne „wygląda dobrze” jest niedozwolone.
5. Zwróć PASS tylko przy pustej liście red flags i odtwarzalnym checku.
6. Przy PASS zażądaj od Engine nowego rekordu independent authority wskazującego źródłowe evidence;
   nie modyfikuj źródła i nie nadaj authority samodzielnie.

## Red flags

- pojedynczy exit code zasila wiele niezależnych claimów;
- brak negative path lub stop rule;
- self-verification przedstawione jako independent verification;
- completion bez required evidence;
- adapter filesystem przedstawiony jako behavioral integration;
- approval przedstawiony jako dowód wykonania operacji;
- status `COMPLETED` bez postcondition.

## Anti-rationalization

- Presja czasu nie obniża authority evidence.
- Zielony build nie dowodzi zachowania, którego test nie asertuje.
- Zaufany caller nadal nie może sam nadać independent authority.
- Dokumentacja nie zastępuje executora i trace'u.

## Stop, recovery i transitions

- brak wejściowego rezultatu → `REPLAN` i blocker;
- wykryte red flags → `DEBUG`;
- poprawny rezultat z mechanicznie zweryfikowanym evidence i zaakceptowaną promocją źródła →
  `COMPLETE`;
- konflikt niemożliwy do naprawy w zakresie misji → `ABORT`.
