# SKILL.md v2 — kontrakt treści behawioralnej

`SKILL.md` v2 opisuje specjalistyczną metodologię dla modelu lub operatora. Nie jest samodzielnym
kontraktem wykonawczym: musi wskazywać rygorystyczny `contract.v2.yaml`, a wykonanie wymaga
zarejestrowanego executora albo zweryfikowanego adaptera.

## Front matter

```yaml
---
name: domain.skill-id
description: Jednozdaniowy, falsyfikowalny zakres zachowania.
contract: contract.v2.yaml
---
```

`name` musi zgadzać się z manifestem i kontraktem. `contract` nie zastępuje SHA-256 paczki ani
`contract_hash` liczonego przez Engine.

## Wymagane sekcje treści

1. **Cel zachowania** — obserwowalny rezultat i jawne rzeczy, których skill nie robi.
2. **Metodologia domenowa** — uporządkowana procedura właściwa dla domeny, nie generyczny wrapper.
3. **Reguły decyzyjne i heurystyki** — warunki wyboru metody, priorytety i trade-offy.
4. **Invariants** — warunki, których nie wolno naruszyć nawet pod presją czasu.
5. **Red flags i anti-rationalization** — typowe skróty myślowe wraz z regułą odrzucenia.
6. **Przykłady i kontrprzykłady** — co spełnia kontrakt, a co tylko wygląda podobnie.
7. **Stop rules i eskalacja** — kiedy wybrać `ASK_USER`, `REQUIRE_APPROVAL`, `BLOCKED` lub `ABORT`.
8. **Verification gates** — exact checks, wymagany poziom authority i completion criteria.
9. **Failure recovery** — rozpoznawalne failure modes oraz legalne `DEBUG`, `RETRY`, `REPLAN` lub
   `ROLLBACK`.
10. **Transition semantics** — intencja/capability następnego kroku; nigdy sztywne
    `next_skill = X`.

## Reguły wykonania

- Prompt nie może rozszerzyć `allowed_tools`, permission ani ścieżek memory patch.
- Skill zwraca `SkillResult`; nie zwraca całego `MissionContext`.
- Claim `PASS` nie zamyka node’a bez evidence i completion verification.
- Przykład komendy lub artefaktu nie jest twierdzeniem, że został wykonany.
- Anti-rationalization nie może osłabiać stop condition w imię płynności workflow.
- Brak danych daje pytanie lub `UNKNOWN`, nie wymyśloną wartość.

## Proof wymagany przy migracji skilla

Migracja z `LEGACY_DESCRIPTOR` do kontraktu natywnego wymaga jednocześnie:

- `contract.v2.yaml` zgodnego z manifestem v1;
- wyspecjalizowanego `SKILL.md` z powyższymi sekcjami;
- executora lub zweryfikowanego adaptera;
- unit/contract/graph/transition tests;
- behavioral eval reference wskazującego istniejący test lub scenariusz;
- evidence, że executor respektuje stop rules, permission i memory patch allowlist.

`skills/testing.strategy` i `skills/audit.anti-shortcut` są pierwszą implementacją tego kontraktu.
Pozostałe 25 pakietów zachowuje status `LEGACY_DESCRIPTOR` do czasu osobnej migracji z dowodem.
