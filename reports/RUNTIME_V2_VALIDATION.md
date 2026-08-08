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

---

# FINAL TOUCH — 2026-08-08

Ta sekcja uzupełnia, a nie zastępuje, historyczny raport powyżej. Bazowy stan został potwierdzony
na `8e155eadc53d9b52518615c2bd42dd06d5a37556`; końcowy SHA kodu poddany walidacji to
`77996a39bd2e37051b0889c3424dc9a515efa834`.

## Executive Verdict

| Obszar | Werdykt | Powód ograniczenia |
|---|---|---|
| `RUNTIME_V2_CORE` | `PARTIAL` | Resume, state machine, evidence i filesystem rollback są mechanicznie zweryfikowane, ale holdout resolvera jest słaby, crash recovery z `RESUMING` nie jest automatyczne, a PostgreSQL concurrency nie została wykonana w tym środowisku. |
| `OSA_SKILL_SYSTEM` | `PARTIAL` | Native behavior ma 3/27 skillsów; A/B/C są `NOT_RUN`, a trzy zewnętrzne hosty pozostają `UNKNOWN`. |
| `SOTA_CLAIM` | `UNSUPPORTED` | Brak wspólnego model/host/corpus benchmarku; lokalna zielona suite nie jest niezależnym dowodem przewagi. |

## Root Cause

Pozostałe luki nie pochodziły z jednego brakującego endpointu. Runtime przechowywał waiting snapshot,
ale nie miał trwałego, współbieżnie bezpiecznego continuation authority. Katalog mieszał
dystrybuowalne descriptory z behavioral executors. Rollback control plane rozdzielał plan i approval,
lecz nie miał typowanego wykonania z postcondition. Wynik resolvera był mierzony wyłącznie na corpusie
zbudowanym z tego samego katalogu. Adapter instalacyjny był błędnie traktowany jako dowód integracji
hosta. Final touch naprawia mechanizmy, ale nie ukrywa ograniczonego pokrycia i słabej generalizacji.

## Repository State

- repository: `HazEOskA/osa-execution-force-skills`
- remote: `https://github.com/HazEOskA/osa-execution-force-skills.git`
- branch: `feat/skill-runtime-v2`
- starting SHA: `8e155eadc53d9b52518615c2bd42dd06d5a37556`
- prior Runtime v2 implementation: `9f56e7633cdcb4ec8646a4833f536e3c8aae211c`
- final validated code SHA: `77996a39bd2e37051b0889c3424dc9a515efa834`
- `origin/main` / `git ls-remote origin HEAD`: `82b04c44224b7d24c7001527e32677c399add22b`
- pushed: `NO`
- merged: `NO`

## Files Changed

Runtime i API:

- `app/cli.py`
- `app/main.py`
- `app/runtime_v2/contracts.py`
- `app/runtime_v2/engine.py`
- `app/runtime_v2/evals.py`
- `app/runtime_v2/rollback.py`
- `migrations/versions/20260808_0003_runtime_v2_final_touch.py`

Kontrakty, registry i dokumentacja:

- `docs/ARCHITECTURE_LOCK_RUNTIME_V2.md`
- `docs/COMPETITIVE_FALSIFICATION_METHOD_V2.md`
- `docs/RUNBOOK.md`
- `registry/skills.registry.yaml`
- `skills/git.source-of-truth/SKILL.md`
- `skills/git.source-of-truth/contract.v2.yaml`
- `skills/git.source-of-truth/manifest.yaml`

Harnessy i corpus:

- `scripts/evaluate_host_integration_v2.py`
- `scripts/evaluate_router_generalization_v2.py`
- `scripts/evaluate_router_v2.py`
- `scripts/run_behavioral_eval_v2.py`
- `scripts/run_clean_room.py`
- `tests/fixtures/router_generalization_v2.json`

Testy:

- `tests/integration/test_alembic_migrations.py`
- `tests/runtime_v2/test_catalog_resolver_graph.py`
- `tests/runtime_v2/test_contracts.py`
- `tests/runtime_v2/test_evals.py`
- `tests/runtime_v2/test_git_source_truth.py`
- `tests/runtime_v2/test_host_integration_v2.py`
- `tests/runtime_v2/test_resume_v2.py`
- `tests/runtime_v2/test_rollback_v2.py`
- `tests/runtime_v2/test_runtime_state_machine.py`

Artefakty final touch:

- `reports/acceptance-v2.json`, `reports/ACCEPTANCE_V2.md`, JUnit, log i dwa nowe immutable
  run directories pod `reports/acceptance-evidence-v2/`;
- `reports/behavioral-eval-v2-final-touch.json`;
- `reports/clean-room-v2-final-touch-{1,2}.{json,md}`;
- `reports/host-integration-v2-final-touch.json`;
- `reports/router-eval-v2-final-touch.json`;
- `reports/router-generalization-v2-{initial,final-touch}.json`;
- `reports/runtime-v2-final-touch-validation.json`.

## Implementation Summary

1. Dodano `POST /api/v2/missions/{mission_id}/resume`, `MissionResumeCommand`, `RESUMING`, mission
   version, durable resume-request record, response persistence i migration `20260808_0003`.
2. Resume używa tego samego `RuntimeV2`, `MissionContext`, graph compiler, permission gate, verifier i
   hash-chain co initial run. Nie istnieje równoległa state machine.
3. Dodano trzeci native executor `git.source-of-truth`, realny read-only Git snapshot i osobny replay
   postcondition. Generic/forged success nie przechodzi.
4. Dodano typed dispatcher `FILESYSTEM_SKILL_RESTORE`, oparty o istniejące
   `RuntimeAdapter.przywroc`, z jawnie oddzielonym execution receipt i checksum verification.
5. Rozszerzono behavioral, host i resolver harnessy o raw trajectory, frozen scenario/corpus identity,
   exact command, host/model, failures i separate metrics.
6. Podczas finalnego audytu usunięto odziedziczone `repository.write` z manifestu, registry i v2
   contractu skilla Git. Read-only invariant jest teraz również ograniczeniem allowed tools.

## Durable Resume Results

Rzeczywista gwarancja to
`AT_MOST_ONE_ACCEPTED_TRANSITION_WITH_IDEMPOTENT_RESPONSE_REPLAY`. Nie jest to exactly-once dla
arbitralnych zewnętrznych side effects.

| Przypadek | Dowód | Wynik |
|---|---|---|
| A. valid `WAITING_FOR_USER` | odpowiedź trafia do kontrolowanego context patch, misja kończy dwa skille | PASS |
| B. valid `WAITING_FOR_APPROVAL` | HMAC approval jest związany z actor, skill, operation, environment i commit | PASS |
| C. duplicate identical resume | zapisany response wraca z `duplicate=true`; brak nowych events/evidence | PASS |
| D. stale execution ID | HTTP 409 przed claim | PASS |
| E. stale mission version | HTTP 409 przed claim | PASS |
| F. wrong waiting state/input kind | HTTP 409 | PASS |
| G. terminal mission | HTTP 409, brak ponownego execution | PASS |
| H. unauthorized approval/response | actor różny od API principal daje HTTP 403; token pozostaje niezużyty | PASS |
| I. replay po sukcesie | identyczny klucz odtwarza response; nowy klucz z użytym approvalem jest odrzucony | PASS |
| J. two competing resumes | dwie sesje DB, ten sam version/state/execution predicate: rowcount `1` i `0` | PASS na warstwie OCC |
| K. restart między WAIT/RESUME | dwa osobne procesy Python + trwały SQLite; wynik `COMPLETED`, version `2` | PASS |
| L. event-chain integrity | sequence/previous hash/execution ID są kontynuowane i replayowane | PASS |

Atomiczny conditional update przejmuje misję `WAITING_* -> RESUMING` i zwiększa version przed
wykonaniem. Approval consumption i claim są w tej samej transakcji. Finalny response, events i
evidence są zapisywane razem po runie. Crash po zaakceptowanym claim, ale przed finalnym zapisem,
pozostawia jawne `RESUMING`/`recovery_required`; automatyczny lease/recovery nie został zaimplementowany.

## Third Native Skill Results

Wybrano istniejący `git.source-of-truth`, ponieważ jest heterogeniczny względem generatora strategii
testów i logicznego audytu: wykonuje realne subprocess reads przeciw disposable repozytorium, wiąże
branch/SHA/status/origin, wymaga `YELLOW` approval i ma obserwowalny filesystem/Git result.

Flow `resolve -> capability mission.source.git -> graph -> permission gate -> execution -> snapshot ->
read-only replay -> memory patch -> COMPLETE -> evidence` przeszedł. Test porównuje stan repo przed i
po, odrzuca generic success, forged SHA i locked-SHA drift. Native coverage wynosi teraz `3/27`; nie
migrowano pozostałych 24 descriptorów.

## Rollback Results

`RollbackAuthorization != RollbackExecution != RollbackVerification` jest zachowane. Obsługiwany
typed target `FILESYSTEM_SKILL_RESTORE` zawiera target identity, fingerprint pre-state, backup,
expected checksum i idempotency key. Adapter wykonuje istniejące `RuntimeAdapter.przywroc`; osobny
verifier ponownie otwiera adapter, sprawdza target checksum oraz nieobecność backupu. Dopiero pełny
receipt może utworzyć evidence i event `ROLLBACK_COMPLETED_VERIFIED`.

Disposable tests pokrywają sukces, błąd operacji, wyjątek po mutacji/partial failure, sukces operacji
z failed verification, unsupported target, repeat, stale pre-state, invalid target/checksum i receipt
binding. Brak adaptera lub brak postcondition kończy `FAILED`, nigdy `COMPLETED`.

To jest prawdziwy rollback pakietu filesystem skilla, ale nie dowód produkcyjnego rollbacku aplikacji,
bazy, konfiguracji ani ruchu. `ROLLBACK_EXECUTION_PRODUCTION = UNKNOWN`. Idempotency dispatcher jest
procesowa; po restarcie nadal chronią preconditions/checksum, ale nie ma trwałego rollback-request
ledgeru v2.

## Behavioral A/B/C/D Results

Frozen scenario SHA-256:
`bfa3c0a606a2ecb0aa416553ea0690ea86c20ba6ce8ae16e2ff055a970de6e06`.

| Variant | Status | Host/model | Powód lub wynik |
|---|---|---|---|
| A — no skill | `NOT_RUN` | `UNCONFIGURED` | brak skonfigurowanego baseline model/host runnera |
| B — current OSA v1 | `NOT_RUN` | `UNCONFIGURED` | descriptor/package nie ma behavioral host executora |
| C — competitor | `NOT_RUN` | `UNCONFIGURED` | brak zainstalowanego i uwierzytelnionego runnera z równym kontekstem |
| D — OSA v2 | `COMPLETED` | deterministic native executors, bez modelu | `testing.strategy -> audit.anti-shortcut`, `NEXT_SKILL -> COMPLETE`, claims mają evidence |

Żaden `NOT_RUN` nie jest liczony jako PASS. Wszystkie warianty używają tego samego zamrożonego promptu;
różnica runnera jest zmienną eksperymentalną.

## Host Integration Matrix

| Host | Availability | Behavioral integration | Evidence |
|---|---|---|---|
| Codex | `UNKNOWN` | `UNKNOWN` | brak callable binary/bridge; bieżąca sesja Work Mode nie dowodzi integracji hosta |
| Claude Code | `UNKNOWN` | `UNKNOWN` | brak binary i autoryzowanego runnera |
| Cursor | `UNKNOWN` | `UNKNOWN` | brak callable host binary/automation bridge |
| OSA Runtime | `AVAILABLE` | `MECHANICALLY_VERIFIED` | natural language uruchomił resolver, graph, dwa native skills i evidence in-process |
| CLI | `AVAILABLE` | `MECHANICALLY_VERIFIED` | rzeczywisty subprocess `python -m app.cli run-mission-v2` wykonał ten sam behavioral flow |

Filesystem installation nie jest zaliczana jako behavioral integration.

## Resolver Results

### Synthetic regression corpus

232/232 przypadki, exit 0: top-1 `1.0`, top-k `1.0`, invocation recall `1.0`, false invocation
`0.0`, abstention quality `1.0`, determinism `1.0`, conflict resolution `1.0`, ambiguity handling
`1.0`. Jest to regression evidence związane z katalogiem, nie production-quality evidence.

### Generalization/adversarial corpus

Drugi corpus ma 48 ręcznie wybranych, repozytoryjnie ugruntowanych przypadków z osobnym `source_ref`,
został zamrożony przed pierwszym runem i ma SHA-256
`14635e79d8a26d0bb4751ee22d8d57a96e2d5244bd7e45c56da70d83a4662deb`. Literal-overlap guard
odrzuca przeciek z corpus regression.

| Metric | Wynik |
|---|---:|
| top-1 | 0.34375 |
| top-k | 0.5625 |
| invocation recall | 0.375 |
| false invocation rate | 0.1875 |
| abstention quality | 0.5208333333 |
| ambiguity handling | 0.8 |
| conflict resolution | 0.5 |
| determinism | 1.0 |

Evaluator kończy exit `1`, ponieważ jakościowe gates nie przechodzą. Resolver nie został dostrojony po
ujawnieniu failures; ten zbiór pozostaje honest holdout. `RESOLVER_GENERALIZATION` nie jest już
`UNKNOWN`, lecz mechanicznie zmierzonym słabym wynikiem.

## Competitive Falsification

Metoda i status vocabulary zostały zamrożone w
`docs/COMPETITIVE_FALSIFICATION_METHOD_V2.md` przed przypisaniem verdictu. Nie powstał wspólny wynik
liczbowy, bo konkurenci nie zostali uruchomieni na tym samym modelu, hoście i corpusie.

`obra/superpowers` jest porównywalne w behavioral procedures, automatic skill activation,
anti-rationalization i drill eval methodology; nie jest bezpośrednio porównywalne z centralnym
mission ledgerem/typed rollbackiem. OSA przegrywa szerokością procedures i real-session A/B/C; lokalnie
ma mocniejszy wykonany dowód strict contracts/evidence dla wąskich 3 skillsów. Status zewnętrzny jest
najwyżej `IMPLEMENTED`, lokalne wykonanie `UNKNOWN`.

`langchain-ai/langgraph` jest porównywalne w durable graph state, persistence, interrupts, human input
i resume. Nie jest systemem OSA-style skill packages ani centralnym evidence authority standardem,
więc te wymiary są `NOT_COMPARABLE`. LangGraph dokumentuje szersze checkpointers/stores/subgraphs,
time travel i fault tolerance; OSA ma lokalnie sprawdzone, węższe OCC/replay/evidence constraints.
Status zewnętrzny jest najwyżej `IMPLEMENTED`, lokalne wykonanie `UNKNOWN`.

OSA nie „wygrywa” w sensie globalnym w żadnym wspólnie zbenchmarkowanym wymiarze. `SOTA_CLAIM` jest
`UNSUPPORTED`.

## Validation Results

| Command | Exit | Result | Evidence |
|---|---:|---|---|
| preflight commands | 0 | exact repo/branch, clean start, expected SHA i origin potwierdzone | raw terminal output; ten raport |
| baseline `.venv/bin/pytest -q` | 0 | 147/147 PASS | `/tmp/osa-runtime-v2-final-touch-baseline.junit.xml` |
| final `.venv/bin/pytest -q --junitxml=/tmp/osa-runtime-v2-final-touch-final-head.junit.xml` | 0 | 177/177 PASS | JUnit |
| first post-change coverage attempt | 1 | 93.67%, gate 95% nieprzekroczony | zachowany historyczny wynik terminala |
| final coverage command z `--cov-fail-under=95` | 0 | 95.48%, gate zachowany | `/tmp/osa-runtime-v2-final-touch-final-coverage.json` |
| `.venv/bin/ruff check .` | 0 | PASS | terminal |
| `.venv/bin/ruff format --check .` | 0 | 112 files formatted | terminal |
| `.venv/bin/mypy app scripts` | 0 | 23 source files, 0 issues | terminal |
| `.venv/bin/python -m compileall -q app tests migrations scripts` | 0 | PASS | terminal |
| `.venv/bin/python -m app.cli validate-registry` | 0 | 27 skills, 12 tools, checksum `05a7990b…` | terminal |
| `.venv/bin/python scripts/run_acceptance.py` | 0 | 174/174, run `0f51e0e2-e10e-4f8d-b61b-e47a2e316568`, SHA-bound | `reports/acceptance-v2.json` |
| `.venv/bin/pytest tests/acceptance -q` | 0 | 3/3 report-contract tests | `/tmp/osa-runtime-v2-final-acceptance-tests.junit.xml` |
| router synthetic evaluator | 0 | 232 cases, regression metrics pass | `reports/router-eval-v2-final-touch.json` |
| router generalization evaluator | 1 | 48 cases, quality gate fails truthfully | `reports/router-generalization-v2-final-touch.json` |
| behavioral A/B/C/D evaluator | 0 | A/B/C `NOT_RUN`, D `COMPLETED` | `reports/behavioral-eval-v2-final-touch.json` |
| host integration evaluator | 0 | OSA Runtime/CLI verified; pozostałe `UNKNOWN` | `reports/host-integration-v2-final-touch.json` |
| resume tests | 0 | 12/12 PASS | `/tmp/osa-runtime-v2-final-resume.junit.xml` |
| third-skill tests | 0 | 4/4 PASS, następnie 30/30 z catalog tests po tool-lock fix | JUnit/terminal |
| rollback tests | 0 | 9/9 PASS | `/tmp/osa-runtime-v2-final-rollback.junit.xml` |
| host tests | 0 | 2/2 PASS | `/tmp/osa-runtime-v2-final-host.junit.xml` |
| eval/corpus tests | 0 | 6/6 PASS | `/tmp/osa-runtime-v2-final-evals.junit.xml` |
| clean-room final run 1 | 0 | PASS, 14 kroków, SHA `77996a3…` | `reports/clean-room-v2-final-touch-1.json` |
| clean-room final run 2 | 0 | PASS, 14 kroków, SHA `77996a3…` | `reports/clean-room-v2-final-touch-2.json` |

Finalne clean-room runy zaczęły przy dirty evidence-only worktree, co jest zapisane w artefaktach;
wcześniej dwa runy na commicie `2ebd49b…` startowały z czystego worktree i także miały exit 0. Każdy
run buduje i instaluje wheel w nowym katalogu tymczasowym. Nie oznacza to clean Git state finalnego
reporting commit, dlatego końcowy `git status` jest rejestrowany osobno po commicie evidence.

## Evidence Authority Results

- user response przy resume: `ARTIFACT_PRESENT`, nigdy automatic independent;
- engine-bound approval: `MECHANICALLY_VERIFIED` po HMAC binding i single-use consumption;
- Git snapshot: `MECHANICALLY_VERIFIED` przez osobny read-only replay;
- executor self-claim `INDEPENDENTLY_VERIFIED`: nadal degradowany przez Engine;
- independent promotion tworzy nowy append-only record i wymaga innej verifier identity/metody;
- rollback authorization ani adapter return nie promują evidence; dopiero zweryfikowany typed receipt
  może zostać zapisany na poziomie wymaganym przez Architecture Lock;
- acceptance nadal zapisuje jeden exact execution/artifact/commit na jeden `check_id`; nie ma fan-out
  category-exit-code.

## Resolved UNKNOWNs

- durable wait -> resume, optimistic version, stale execution i restart: mechanicznie zweryfikowane;
- trzeci heterogeniczny native behavioral executor: mechanicznie zweryfikowany;
- rzeczywisty filesystem skill restore z postcondition: mechanicznie zweryfikowany w disposable
  fixtures;
- OSA Runtime i repozytoryjne CLI behavioral bridge: `AVAILABLE` i mechanicznie zweryfikowane;
- resolver outside synthetic corpus: już nie `UNKNOWN`; wynik jest znany i słaby;
- liczba native/legacy: `3/27` native, `24/27` legacy.

## Remaining UNKNOWNs

- A/B/C comparative behavioral results;
- rzeczywista behavioral integration Codex, Claude Code i Cursor;
- produkcyjny rollback aplikacji/bazy/config/traffic;
- PostgreSQL multi-process contention i automatic recovery/lease dla osieroconego `RESUMING`;
- resolver performance na niezależnych real-world prompts spoza repozytorium;
- executable parity benchmark z Superpowers lub LangGraph;
- niezależna, zewnętrzna walidacja całego Runtime v2.

## DRIFT

- 24 manifesty pozostają `LEGACY_DESCRIPTOR`; docs nie mogą przedstawiać 27 skillsów jako 27
  behavioral executors.
- v1 evidence/scorecard używa historycznej nazwy `VERIFIED`; nie jest ona równoważna v2
  `INDEPENDENTLY_VERIFIED`.
- v1 host adapters dowodzą instalacji filesystem, nie host invocation.
- `ROLLBACK_EXECUTION_PRODUCTION` pozostaje `UNKNOWN` mimo zweryfikowanego filesystem restore.
- final clean-room artifacts jawnie mają `working_tree_clean_before_execution=false`, ponieważ
  immutable/summary evidence było już generowane; izolacja install/runtime nadal była nowa.
- router regression 1.0 i holdout 0.34375 muszą pozostać raportowane osobno.
- historyczny raport powyżej mówi 25 legacy, brak resume i unknown dla wszystkich hostów; ta sekcja
  jest późniejszym, SHA-bound progression record i go nie usuwa.

## Remaining Risks

- Po crashu między committed `RESUMING` claim a result persistence misja wymaga operator recovery;
  nie ma lease/heartbeat takeover.
- OCC concurrency test używa dwóch niezależnych sesji DB, ale nie dwóch produkcyjnych procesów HTTP
  na PostgreSQL.
- Durable resume daje at-most-one accepted transition, nie exactly-once external side effects.
- Typed rollback idempotency registry jest procesowy; fail-closed preconditions chronią restart, ale
  trwały rollback attempt ledger nie istnieje.
- Resolver ma wysokie false abstention/niski recall na holdoucie i nie powinien sterować szerokim
  katalogiem bez poprawy.
- Trzy native executors nie wystarczają do wniosku o generalnej jakości 27-skill systemu.

## Rollback / Recovery

Nie wykonano push ani merge. Reversal kodu final touch powinien być wykonany przez jawny `git revert`
lokalnych commitów `77996a39bd2e37051b0889c3424dc9a515efa834` i
`2ebd49b33f3b8043ba2e43f2ea8c57e0a0dbc28b`, nie resetem historii. Migracja jest forward-only;
recovery bazy wymaga backup/restore do osobnej instancji. Testy typed rollback działały wyłącznie na
disposable katalogach, więc working repository nie był celem operacji rollback.

## Next Smallest Task

Dodać durable lease/recovery dla osieroconego `RESUMING` oraz wykonać ten sam competing-resume test na
PostgreSQL w dwóch procesach. Dopiero potem poprawić resolver na frozen holdoucie, używając osobnego
development setu i nie zmieniając 48 ujawnionych przypadków.

## Final Verdict

`PARTIAL`.

Najważniejsze mechanizmy final touch są wykonane i mechanicznie przetestowane, ale pełne `VERIFIED`
byłoby sprzeczne z 24 legacy descriptorami, trzema `UNKNOWN` hostami, `NOT_RUN` A/B/C, brakiem
production rollbacku i słabą generalizacją resolvera. `SOTA_CLAIM = UNSUPPORTED`.
