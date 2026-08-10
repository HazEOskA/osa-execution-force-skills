---
name: professional.handover
description: Buduje wierny raport przekazania z już zweryfikowanego stanu misji.
contract: contract.v2.yaml
---

# Profesjonalne przekazanie v2

## Cel zachowania

Zbuduj raport przekazania (handover) wyłącznie z pól `MissionContext`, które inne skille już
zweryfikowały: `completed_skills`, `evidence_refs`, `artifacts`, `decisions`, `blockers` i
`open_questions`. To jest wierny mechaniczny summarizer, nie nowe źródło evidence -- nie generuje
żadnych nowych claimów o pracy innych skillów.

## Czego skill NIE robi (jawnie)

- Nie generuje nowego evidence o wykonanej pracy -- wyłącznie odczytuje istniejące.
- Nie interpretuje ani nie skraca stanu misji w sposób tracący informację.
- Nie rozwiązuje `blockers` ani `open_questions` -- wyłącznie je raportuje.
- Nie deklaruje `INDEPENDENTLY_VERIFIED` dla własnego evidence.

## Metodologia domenowa

1. Odmów pracy, gdy `completed_skills` jest puste -- nie ma czego przekazać, a fabrykowanie
   ukończenia jest zabronione.
2. Zbuduj `handover_report` jako dokładne odwzorowanie `completed_skills`, `evidence_refs`,
   `artifacts`, `decisions`, `blockers` i `open_questions` -- bez reinterpretacji.
3. Zwróć raport do mechanicznej weryfikacji fidelity: Engine niezależnie porównuje każde pole
   raportu z aktualnym `MissionContext` bit-po-bicie.

## Reguły decyzyjne

- Brak `completed_skills` → `ASK_USER` ("nothing to hand over yet").
- Rozbieżność między raportem a `MissionContext` → odrzucone evidence, nie `PASS`.
- Zachowanie sprawdzane deterministycznie (dokładna zgodność pól) → nie używaj LLM judge.

## Invariants

- `handover_report.summary_of_completed_work == context.completed_skills` dokładnie.
- `handover_report.evidence_index == context.evidence_refs` dokładnie.
- `handover_report.open_risks` oraz `handover_report.unresolved_questions` odzwierciedlają
  `context.blockers` i `context.open_questions` dokładnie, bez rozwiązywania ich.
- `INDEPENDENTLY_VERIFIED` nie może zostać nadane przez ten skill.

## Red flags i anti-rationalization

- „Podsumowanie brzmi lepiej niż surowe dane, więc je poprawmy.” — niedozwolone; fidelity, nie
  redakcja.
- „Ten blocker już nieaktualny, pomińmy go.” — niedozwolone; skill raportuje, nie rozstrzyga.
- „Executor może sam sobie przyznać `INDEPENDENTLY_VERIFIED`.” — niedozwolone; wymaga odrębnej
  tożsamości weryfikującej przez `promote_independent`.

## Przykład

Misja z `completed_skills=["testing.strategy", "audit.anti-shortcut"]` i dwoma evidence_refs
prowadzi do raportu, w którym `summary_of_completed_work` i `evidence_index` odzwierciedlają
dokładnie te dwie wartości.

## Kontrprzykład

Misja bez żadnego ukończonego skilla nie prowadzi do wygenerowania pustego lub wymyślonego
raportu przekazania -- prowadzi do `ASK_USER`.

## Stop i eskalacja

Zatrzymaj pracę i zapytaj użytkownika, gdy `completed_skills` jest puste. W przypadku odrzuconego
evidence (rozbieżność fidelity) przejdź do stanu, w którym misja nie deklaruje ukończenia.

## Verification gates

Wynik przechodzi tylko wtedy, gdy `handover_report` istnieje, a Engine niezależnie potwierdza,
że każde pole raportu dokładnie odpowiada aktualnemu `MissionContext`.

## Failure recovery i transitions

- brak ukończonych skillów → `ASK_USER`;
- wierny raport → `COMPLETE`;
- odrzucone evidence (rozbieżność fidelity) → misja nie deklaruje ukończenia.
