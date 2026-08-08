# OSA Skill Runtime v2 — validation report

Data: 2026-08-08  
Repozytorium: `HazEOskA/osa-execution-force-skills`  
Branch lokalny: `feat/skill-runtime-v2`  
Baza: `main@82b04c44224b7d24c7001527e32677c399add22b`  
Weryfikowany commit implementacji: `9f56e7633cdcb4ec8646a4833f536e3c8aae211c`  
Verdict: **PARTIAL**

`PARTIAL` oznacza: Architecture Lock i wymagany pionowy Runtime v2 są wykonane i mechanicznie
zweryfikowane, ale 25 skillsów pozostaje `LEGACY_DESCRIPTOR`, integracje behawioralne pięciu hostów
są `UNKNOWN`, a warianty modelowe A/B/C harnessu nie zostały uruchomione.

## Root Cause

Control plane v1 rygorystycznie dystrybuował paczki, lecz nie miał własności wykonania misji.
Caller wybierał `skill_ids`; 27 pakietów miało niemal identyczną treść, brakowało resolvera, DAG,
state machine, kontrolowanego memory patch i authority-aware evidence. Legacy acceptance rozdzielało
dziewięć exit code’ów kategorii na 80 claimów, a rollback `execute` zapisywał `COMPLETED` bez operacji.

## Architecture Lock

Lock znajduje się w `docs/ARCHITECTURE_LOCK_RUNTIME_V2.md`; format specjalistycznego behavioral
skilla w `docs/SKILL_MD_V2.md`; hierarchia capabilities w `registry/capabilities.v2.yaml`.
Kontrakty są strict, typowane i wersjonowane. Compatibility layer syntetyzuje opis v2 dla starych
manifestów, ale nadaje mu jawny poziom `LEGACY_DESCRIPTOR` zamiast pozorować wykonywalność.

## Files Changed

Commit implementacyjny zmienia 58 plików: 7944 insertions i 1297 deletions. Główne grupy:

- `app/runtime_v2/` — kontrakty, resolver, compiler grafu, state machine, evidence i eval harness;
- `app/main.py` i `migrations/versions/20260808_0002_skill_runtime_v2.py` — API i trwałość;
- `skills/testing.strategy/` i `skills/audit.anti-shortcut/` — dwa native behavioral contracts;
- `tests/runtime_v2/` i `tests/fixtures/router_corpus_v2.json` — automated proof i corpus 232;
- `scripts/` — acceptance v2, router eval, behavioral eval i clean-room;
- `docs/`, `reports/`, adaptery i CI — truth labels, migracja i evidence artifacts.

## Implementation Summary

- `SkillContractV2`, `MissionContext`, `MissionMemoryPatch`, `SkillResult`, `TransitionContract`;
- capability tree pokrywające 27/27 skillsów;
- deterministyczny resolver z rankingiem i `ABSTAIN`;
- compiler DAG: dependency, companion, precedence, conflict, cycle, permission, prerequisite i
  impossible transition;
- centralna state machine z immutable hash-chain events;
- append-only evidence authority z nowym rekordem promocji, nie mutacją źródła;
- deterministyczne postcondition validators dla dwóch native checks;
- native flow `testing.strategy → audit.anti-shortcut`;
- `/api/v2/skills/resolve`, `/api/v2/missions/run`, `/api/v2/missions/{id}`;
- forward-only migracja `20260808_0002` z triggerami event/evidence;
- rollback API fail-closed oraz typowany internal receipt z niezależnym postcondition verifierem;
- adapter reports jawnie oznaczone `FILESYSTEM_PACKAGE_INSTALLATION`.

## Skill Runtime Flow

`natural-language intent → resolver/ABSTAIN → capability path → DAG compiler → permission gate →
skill executor → deterministic evidence verification → validated memory patch → transition resolver →
next skill/ASK_USER/approval/debug/retry/rollback/complete → append-only evidence`.

Caller nie steruje kolejnością. Runtime wybiera krawędź na podstawie grafu, `SkillResult`, stanu
misji, completion criteria i uprawnień.

## Resolver Results

Corpus ma 232 przypadki: positive, ambiguous, multiple-skill, negative, no-skill, conflict i
insufficient-context. Wynik repozytoryjny: top-1 1.0, top-k 1.0, invocation recall 1.0, false
invocation 0.0, abstention 1.0, determinism 1.0, conflict resolution 1.0. Corpus jest syntetyczny i
zbudowany wokół obecnego katalogu; wynik nie jest dowodem jakości produkcyjnej ani SOTA.

## Graph / Transition Results

Vertical slice tworzy graf `testing.strategy → audit.anti-shortcut`, wykonuje transitions
`NEXT_SKILL → COMPLETE` i zapisuje 9 hash-chain events. Fakt `testing.strategy.plan` z kontrolowanego
memory patch jest konsumowany przez drugi skill. Oddzielne testy pokrywają `ASK_USER`,
`REQUIRE_APPROVAL`, `DEBUG`, `ROLLBACK`, `RETRY`, `REPLAN`, `ABORT`, cycles, conflicts, missing
dependencies, prerequisites i impossible transitions.

## Evidence Semantics

Evidence ma kolejno authority:

1. `testing.strategy.complete` — `MECHANICALLY_VERIFIED`;
2. `audit.anti-shortcut.complete` — `MECHANICALLY_VERIFIED`;
3. nowy rekord źródłowego checka — `INDEPENDENTLY_VERIFIED`, z `source_evidence_id`, executorem
   `osa-native:testing.strategy:v2` i verifierem `osa-native:audit.anti-shortcut:v2`.

Self-awarded `INDEPENDENTLY_VERIFIED` jest obniżane. Sam hash artefaktu daje najwyżej
`ARTIFACT_PRESENT`; mechaniczna promocja wymaga znanego validatora postcondition, a niezależna
promocja tworzy nowy append-only rekord przez inną tożsamość verifiera.

## Tests Added

Dodano siedem plików testowych Runtime v2: contract, resolver/graph, memory/evidence, state machine,
API/persistence, eval harness i wspólne fixtures. Corpus routera ma 232 przypadki. Acceptance v2
tworzy jeden `check_id`, exact assertion, exact execution, artifact i commit SHA na każdy testcase.
Historyczne `80/80` jest oznaczone `INVALIDATED`.

## Validation Results

### Definition of Done evidence

| # | Wymaganie | Exact test / artifact | Wynik |
|---:|---|---|---:|
| 1 | Natural-language task bez `skill_id` | `tests.runtime_v2.test_api_v2::test_api_v2_resolve_run_persist_get_and_auth` | PASS |
| 2 | Resolver wybiera capability/skill | `tests.runtime_v2.test_catalog_resolver_graph::test_resolver_routes_abstains_negative_multi_and_is_deterministic` | PASS |
| 3 | Graph compiler tworzy workflow | `tests.runtime_v2.test_catalog_resolver_graph::test_graph_buduje_ordered_vertical_slice` | PASS |
| 4 | Runtime wykonuje dwa skille | `tests.runtime_v2.test_runtime_state_machine::test_runtime_vertical_slice_hash_chain_memory_transition_and_completion` | PASS |
| 5 | MissionContext przechodzi między nimi | ten sam test: fact `testing.strategy.plan` konsumowany przez audit | PASS |
| 6 | Pierwszy skill wpływa na transition | `tests.runtime_v2.test_runtime_state_machine::test_transition_intent_wplywa_na_wybor_gotowego_skilla` | PASS |
| 7 | `ASK_USER/BLOCKED` zamiast halucynacji | `tests.runtime_v2.test_runtime_state_machine::test_runtime_abstains_and_testing_skill_asks_user` | PASS |
| 8 | Permission gate | `tests.runtime_v2.test_api_v2::test_api_v2_permission_token_is_engine_verified` | PASS |
| 9 | Authority claimed vs independent | `tests.runtime_v2.test_memory_evidence::test_evidence_verifier_ignoruje_self_awarded_independent` | PASS |
| 10 | Completion wymaga criteria | vertical slice i odrzucenie niepełnego completion w state-machine tests | PASS |
| 11 | Debug/retry/rollback paths | `tests.runtime_v2.test_runtime_state_machine::test_replan_debug_abort_and_rollback_paths` | PASS |
| 12 | Automated full flow | `reports/acceptance-v2.json`, run `abfbe936-86d4-43b6-897e-37eeb11a919a` | 144/144 PASS |

### Commands i wyniki

| Command | Exit | Wynik |
|---|---:|---|
| `.venv/bin/python -m app.cli validate-registry` | 0 | 27 skillsów, 12 tools, checksum registry `0d78adde…` |
| `.venv/bin/ruff check .` | 0 | brak błędów |
| `.venv/bin/ruff format --check .` | 0 | 99 plików sformatowanych |
| `.venv/bin/mypy app scripts` | 0 | 20 source files, brak problemów |
| `.venv/bin/python -m compileall -q app tests migrations scripts` | 0 | PASS |
| `.venv/bin/pytest -q --junitxml=/tmp/osa-runtime-v2-final-all.junit.xml` | 0 | 147 tests, 0 failure/error/skipped |
| `.venv/bin/pytest tests --ignore=tests/acceptance --cov=app --cov-report=term-missing --cov-fail-under=95 -q` | 0 | 144 tests, coverage 95.70%, gate 95% |
| `.venv/bin/python scripts/run_acceptance.py` | 0 | 144/144 per-testcase evidence, commit-bound |
| `.venv/bin/python scripts/evaluate_router_v2.py --output reports/router-eval-v2.json` | 0 | 232 cases, wszystkie zapisane metryki 1.0 poza false invocation 0.0 |
| `.venv/bin/python scripts/run_behavioral_eval_v2.py tests/fixtures/behavioral_scenario_v2.json --output reports/behavioral-eval-v2.json --commit-sha 9f56e7633cdcb4ec8646a4833f536e3c8aae211c` | 0 | D=`COMPLETED`; A/B/C=`NOT_RUN` |
| `.venv/bin/python scripts/run_clean_room.py` | 0 | 14/14 kroków, czyste drzewo przed wykonaniem |

Pierwsze uruchomienie clean-room miało exit 1 przed buildem z powodu read-only globalnego cache pip.
Skrypt otrzymał `--no-cache-dir` i budowanie z kopii w katalogu tymczasowym; dwa kolejne pełne
uruchomienia zakończyły się exit 0 bez pozostawienia `build/` ani `*.egg-info` w repo.

## DRIFT

- Legacy `/api/v1/evidence` i scorecard zachowują starą nomenklaturę `VERIFIED`; dokumentacja jawnie
  zabrania utożsamiania jej z `INDEPENDENTLY_VERIFIED` v2.
- Stare checkpointy i `acceptance-80-of-80` pozostają historycznymi artefaktami, ale są jawnie
  oznaczone jako nieważne dla Runtime v2.
- 25 kontraktów legacy opisuje dystrybucję, podczas gdy dwa kontrakty native opisują wykonanie;
  status `LEGACY_DESCRIPTOR` uniemożliwia pomylenie tych poziomów.

## Remaining Risks

- 25/27 skillsów zachowuje status `LEGACY_DESCRIPTOR`; są dystrybuowalne, lecz Engine blokuje ich
  behavioral execution bez executora.
- A/B/C behavioral eval są executable przez zewnętrzne runnery, ale w tym raporcie mają `NOT_RUN`;
  porównawcza przewaga OSA v2 pozostaje `UNKNOWN`.
- Codex, Claude Code, Cursor, OSA Runtime i CLI mają tylko zweryfikowaną instalację filesystem;
  behavioral host integration pozostaje `UNKNOWN`.
- Produkcyjny adapter typed rollbacku nie jest podłączony. `/authorize` nie deklaruje operacji, a
  legacy `/execute` zwraca 409; skuteczność prawdziwego rollbacku pozostaje `UNKNOWN`.
- Snapshoty `WAITING_FOR_USER` i `WAITING_FOR_APPROVAL` są trwałe, ale osobny endpoint resume nie
  jest częścią tego vertical slice.
- Resolver jest deterministyczny i leksykalno-kontraktowy; nie ma jeszcze semantic retrieval dla
  większego ekosystemu.

## Rollback

Kod jest na lokalnym branchu `feat/skill-runtime-v2`; `main` i `origin/main` nie zostały zmienione.
Najprostszy recoverable rollback to usunięcie tego brancha albo revert commita implementacyjnego.
Migracja jest forward-only; po zastosowaniu jej do bazy recovery wymaga odtworzenia backupu do
osobnej instancji, nie `alembic downgrade`.

## Next Smallest Task

Dodać endpoint resume dla trwałych stanów `WAITING_FOR_USER` i `WAITING_FOR_APPROVAL`, z optimistic
lockingiem snapshotu i testem replay/stale execution ID. Nie migrować kolejnego skilla przed tym
kontraktem wznowienia.

## Final Verdict

**PARTIAL** — wymagany executable vertical slice i wszystkie 12 punktów Definition of Done są
mechanicznie zweryfikowane na commicie implementacyjnym. Pełne `VERIFIED` byłoby nieuprawnione bez
A/B/C, behavioral integration hostów, produkcyjnego rollback executora i migracji pozostałych
25 skillsów.
