---
name: ci.quality-gates
description: Inwentaryzuje bramy jakości zadeklarowane w realnym workflow CI, bez uruchamiania go.
contract: contract.v2.yaml
---

# Bramy jakości CI v2

## Cel zachowania

Zbuduj odtwarzalny inwentarz bram jakości, które `.github/workflows/ci.yml` faktycznie
deklaruje: joby, ich zależności, kroki i realne komendy -- bez uruchamiania workflow i bez
twierdzenia, że którakolwiek brama przeszła.

## Czego skill NIE robi (jawnie)

- Nie uruchamia workflow, testów, lintera ani żadnego kroku CI.
- Nie deklaruje, że brama jest zielona -- wyłącznie że jest zadeklarowana.
- Nie modyfikuje workflow ani żadnego pliku repozytorium.
- Nie uzupełnia inwentarza o bramy „które powinny tam być”.
- Nie deklaruje `INDEPENDENTLY_VERIFIED` dla własnego evidence.

## Metodologia domenowa

1. Odmów pracy bez lokalnej ścieżki repozytorium -- workflow byłby nieczytelny.
2. Odczytaj `.github/workflows/ci.yml` przez `yaml.safe_load`; brak pliku zatrzymuje misję.
3. Dla każdego joba (posortowanego deterministycznie) zapisz `name`, `runs-on`, `needs`
   i liczbę kroków.
4. Dla każdego kroku zapisz `name`, `uses`, czy krok uruchamia komendę i jakie dokładnie
   linie komend deklaruje.
5. Zwróć inwentarz jako artefakt, który Engine niezależnie replayuje z tego samego pliku.

## Reguły decyzyjne

- Brak repozytorium → `ASK_USER`.
- Brak lub niepoprawny `.github/workflows/ci.yml` → `ABORT`.
- Job bez kroków → `step_count: 0`, nie wymyślone kroki.
- Zachowanie sprawdzane deterministycznie (replay YAML) → nie używaj LLM judge.

## Invariants

- Każdy job i krok w inwentarzu istnieje dosłownie w workflow.
- Inwentarz nigdy nie zawiera bramy, której workflow nie deklaruje.
- Żadne pole nie oznacza wyniku wykonania -- wyłącznie deklarację.
- Skill nie patchuje identyfikatorów, repo/branch/SHA, permission ani historii wykonania.

## Red flags i anti-rationalization

- „CI ma joba `test`, więc testy przechodzą.” — fałsz; inwentarz mówi tylko, że job istnieje.
- „Brakuje joba coverage, ale pewnie jest w innym workflow.” — niedozwolone; inwentarz
  obejmuje dokładnie ten plik, a brak jest brakiem.
- „Dopiszmy bramę, którą repo powinno mieć.” — niedozwolone; inwentarz to obserwacja,
  nie rekomendacja.

## Przykład

Workflow z jobem `quality` zawierającym krok `run: ruff check .` daje wpis
`job_id: quality` z krokiem, którego `runs_command` to `true`, a `command_lines`
zawiera dosłownie `ruff check .`.

## Kontrprzykład

Repozytorium bez `.github/workflows/ci.yml` nie prowadzi do inwentarza „typowych” bram CI --
misja zatrzymuje się z `CI_WORKFLOW_UNAVAILABLE`, ponieważ inwentarz bez pliku byłby fałszem.

## Stop i eskalacja

Zatrzymaj pracę i zapytaj użytkownika, gdy brak jest lokalnej ścieżki repozytorium. Zatrzymaj
się bez wyniku, gdy workflow CI nie istnieje albo nie daje się odczytać.

## Verification gates

Wynik przechodzi tylko wtedy, gdy `ci_gate_inventory` istnieje, a niezależny read-only replay
Engine odtwarza z tego samego pliku dokładnie te same joby, zależności, liczby kroków
i linie komend.

## Failure recovery i transitions

- brak repozytorium → `ASK_USER`;
- brak lub niepoprawny workflow → `ABORT`;
- poprawny inwentarz → `COMPLETE`;
- odrzucony kontrakt lub evidence → `DEBUG`.
