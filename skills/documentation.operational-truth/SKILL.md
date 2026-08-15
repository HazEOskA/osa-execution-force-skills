---
name: documentation.operational-truth
description: Potwierdza obecność wskazanych dokumentów operacyjnych realnym wynikiem git ls-files.
contract: contract.v2.yaml
---

# Dokumentacja prawdy operacyjnej v2

## Cel zachowania

Sprawdź, które jawnie wskazane dokumenty operacyjne są faktycznie śledzone w repozytorium.
Każdy status `PRESENT` musi wynikać z realnego dopasowania `git ls-files`; brak dopasowania to
zawsze `MISSING`, raportowany jawnie jako blocker -- nigdy ukryty pod `PASS`.

## Czego skill NIE robi (jawnie)

- Nie tworzy ani nie modyfikuje żadnego dokumentu.
- Nie ocenia treści, jakości ani aktualności istniejącego dokumentu.
- Nie deklaruje pokrycia dokumentacyjnego bez realnego wyniku `git ls-files`.
- Nie zamienia braku dokumentu w „prawdopodobnie jest gdzie indziej”.
- Nie deklaruje `INDEPENDENTLY_VERIFIED` dla własnego evidence.

## Metodologia domenowa

1. Odmów pracy bez lokalnej ścieżki repozytorium -- audyt byłby zgadywaniem.
2. Odmów pracy bez jawnych wymagań -- audyt bez referencji byłby wymyślony.
3. Odczytaj listę śledzonych dokumentów przez `git ls-files -- docs`.
4. Wyciągnij z każdego wymagania referencje w kształcie pliku `.md`.
5. Dla każdej referencji uruchom `git ls-files -- <referencja>`; jeśli brak trafienia,
   dopuść wyłącznie dopasowanie po dokładnej nazwie pliku wśród śledzonych dokumentów.
6. Oznacz referencję `PRESENT` albo `MISSING` i zwróć audyt jako odtwarzalny artefakt.

## Reguły decyzyjne

- Brak repozytorium → `ASK_USER`.
- Brak wymagań albo brak referencji `.md` w wymaganiach → `ASK_USER`.
- Nieczytelne repozytorium → `ABORT`.
- Jakakolwiek referencja `MISSING` → wynik `PARTIAL` z blockerem, nie `PASS`.
- Zachowanie sprawdzane deterministycznie (replay Git) → nie używaj LLM judge.

## Invariants

- `PRESENT` wymaga realnego trafienia `git ls-files`.
- Każda jawnie wskazana referencja ma osobny wpis ze statusem.
- Brakujące referencje są widoczne w `missing_references` i w blockerze misji.
- Skill nie patchuje identyfikatorów, repo/branch/SHA, permission ani historii wykonania.

## Red flags i anti-rationalization

- „`RUNBOOK.md` pewnie istnieje, to standardowy plik.” — niedozwolone; liczy się trafienie Git.
- „Dokument istnieje, więc jest aktualny.” — fałsz; audyt nie ocenia treści.
- „Brakuje jednego dokumentu, ale reszta jest, więc `PASS`.” — niedozwolone; brak to `PARTIAL`
  i jawny blocker.
- „Napiszmy brakujący dokument przy okazji.” — niedozwolone; ten skill nie pisze.

## Przykład

Wymaganie „verify docs/RECOVERY.md and docs/THREAT_MODEL.md are tracked” daje dwa wpisy;
oba mają status `PRESENT`, ponieważ `git ls-files` zwraca dla nich realne ścieżki.

## Kontrprzykład

Wymaganie „verify docs/DISASTER_PLAN.md is tracked” dla nieistniejącego pliku nie prowadzi do
uznania, że plan awaryjny jest udokumentowany gdzie indziej -- referencja dostaje status
`MISSING`, misja kończy się `PARTIAL`, a brak trafia do blockerów.

## Stop i eskalacja

Zatrzymaj pracę i zapytaj użytkownika, gdy brak jest repozytorium, wymagań albo gdy wymagania
nie wskazują żadnego dokumentu `.md`. Zatrzymaj się bez wyniku, gdy repozytorium jest
nieczytelne dla read-only audytu.

## Verification gates

Wynik przechodzi tylko wtedy, gdy `documentation_audit` istnieje, a niezależny read-only replay
Engine odtwarza z tego samego repozytorium dokładnie tę samą listę śledzonych dokumentów oraz
te same statusy i dopasowania dla każdej referencji.

## Failure recovery i transitions

- brak repozytorium / wymagań / referencji → `ASK_USER`;
- nieczytelne repozytorium → `ABORT`;
- audyt kompletny, wszystko obecne → `COMPLETE` (`PASS`);
- audyt kompletny z brakami → `COMPLETE` (`PARTIAL`) z blockerem;
- odrzucony kontrakt lub evidence → `DEBUG`.
