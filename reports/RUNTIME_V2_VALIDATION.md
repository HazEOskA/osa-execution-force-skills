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

# HARDENING PASS #1 — 2026-08-09

Ta sekcja jest kolejnym append-only progression record. Nie usuwa historycznych wyników `PARTIAL`
ani nie zmienia werdyktów `OSA_SKILL_SYSTEM` i `SOTA_CLAIM`. Prace rozpoczęły się z czystego
worktree na `9e7fa38be67dcc11ddb8cbef72f3a39067f9b863`; nie utworzono commita, nie wykonano push ani merge.

## Executive Verdict

| Obszar | Werdykt | Uzasadnienie |
|---|---|---|
| `RESUME_RECOVERY` | `VERIFIED` | Lease, expiry, recovery, stale-worker rejection, replay i hash-chain przeszły testy trwałej bazy SQLite oraz oddzielnych procesów. Nie jest to dowód PostgreSQL. |
| `POSTGRES_MULTI_PROCESS` | `UNKNOWN` | Brak serwera/binary/DSN PostgreSQL; jawny probe zakończył exit `2`, bez emulacji. |
| `RESOLVER_GENERALIZATION` | `IMPROVED` | Holdout top-1/top-k/recall/abstention wzrosły, ale false invocation i conflict resolution pogorszyły się. |
| `RUNTIME_V2_CORE` | `PARTIAL` | Recovery jest domknięte lokalnie, lecz PostgreSQL pozostaje `UNKNOWN`, a holdout nie przechodzi safety gates. |
| `OSA_SKILL_SYSTEM` | `PARTIAL` — bez zmiany | Nadal 3/27 native i A/B/C `NOT_RUN`; w tym pass nie migrowano żadnego skilla. |
| `SOTA_CLAIM` | `UNSUPPORTED` — bez zmiany | Ten pass nie dodał fair comparative benchmarku ani independent verification. |

Rzeczywista gwarancja pozostaje
`AT_MOST_ONE_ACCEPTED_TRANSITION_WITH_IDEMPOTENT_RESPONSE_REPLAY`. Runtime nie deklaruje
exactly-once dla zewnętrznych side effects.

## Root Cause

`RESUMING` było wcześniej trwałym claimem bez ownership/expiry, więc crash po claimie osierocał
misję bez bezpiecznego takeover. Resolver opierał się na rzadkich exact aliases i płaskich sygnałach:
zwracał zero-score candidates, nadmiernie ufał pojedynczym kolizyjnym tokenom, nie miał jawnego modelu
`ASK_USER`, słabo rozdzielał multi-intent i zbyt mało ważył brak kontekstu.

## Repository State

- repository: `HazEOskA/osa-execution-force-skills`
- remote: `https://github.com/HazEOskA/osa-execution-force-skills.git`
- branch: `feat/skill-runtime-v2`
- starting SHA: `9e7fa38be67dcc11ddb8cbef72f3a39067f9b863`
- final HEAD: `9e7fa38be67dcc11ddb8cbef72f3a39067f9b863` (brak lokalnego commita)
- `origin/main` / `origin HEAD`: `82b04c44224b7d24c7001527e32677c399add22b`
- worktree at start: `CLEAN`
- worktree at report: `DIRTY`, wyłącznie niecommitowane zmiany tego passu i nowe evidence
- pushed: `NO`
- merged: `NO`

Raw preflight zapisany przed mutacją:

```text
$ pwd
/workspace/scratch/822d733870b3/osa-execution-force-skills
$ git rev-parse --show-toplevel
/workspace/scratch/822d733870b3/osa-execution-force-skills
$ git remote -v
origin  https://github.com/HazEOskA/osa-execution-force-skills.git (fetch)
origin  https://github.com/HazEOskA/osa-execution-force-skills.git (push)
$ git status --short
<no output>
$ git branch --show-current
feat/skill-runtime-v2
$ git rev-parse HEAD
9e7fa38be67dcc11ddb8cbef72f3a39067f9b863
$ git log -5 --oneline --decorate
9e7fa38 (HEAD -> feat/skill-runtime-v2) docs: record runtime v2 final-touch evidence
77996a3 fix: lock git source skill to read-only tools
2ebd49b feat: complete runtime v2 final-touch execution paths
8e155ea docs: add runtime v2 verification evidence
9f56e76 feat: add hierarchical skill runtime v2
$ git ls-remote origin HEAD
82b04c44224b7d24c7001527e32677c399add22b HEAD
```

## Files Changed

Runtime, contracts i persistence:

- `app/main.py`
- `app/runtime_v2/contracts.py`
- `app/runtime_v2/engine.py`
- `app/runtime_v2/evals.py`
- `migrations/versions/20260809_0004_runtime_resume_leases.py`
- `registry/resolver_profiles.v2.yaml`

Harnessy i testy:

- `scripts/evaluate_router_development_v2.py`
- `scripts/evaluate_router_generalization_v2.py`
- `scripts/verify_postgres_resume_concurrency_v2.py`
- `probes/test_postgres_resume_multiprocess.py`
- `tests/fixtures/router_development_v2.json`
- `tests/integration/test_alembic_migrations.py`
- `tests/runtime_v2/test_catalog_resolver_graph.py`
- `tests/runtime_v2/test_evals.py`
- `tests/runtime_v2/test_resume_v2.py`

Dokumentacja i wygenerowane evidence:

- `docs/ARCHITECTURE_LOCK_RUNTIME_V2.md`
- `reports/RUNTIME_V2_VALIDATION.md`
- `reports/runtime-v2-hardening-pass-1-validation.json`
- bieżący acceptance summary/JUnit/log oraz nowy, osobny 181-record directory
  `reports/acceptance-evidence-v2/46d8dee8-60af-4210-b78f-3c958ca291e0/`
- artifacts resolvera, PostgreSQL probe, behavioral harness, coverage, pytest JUnit i dwa clean-room
  runy wymienione w sekcji Evidence.

Żaden `skills/*` ani manifest skilla nie został zmieniony; nie wykonano dodatkowej migracji skillsów.

## Lease Architecture

`runtime_missions_v2` przechowuje active request, opaque lease ID, owner, monotonic generation,
acquisition/heartbeat/expiry. `runtime_resume_requests_v2` utrwala tę samą identity, input evidence i
recovery count. Czas pochodzi z zegara DB (`CURRENT_TIMESTAMP`), a nie z zaufanego requestu.

Acquire to conditional update po mission ID, execution ID, expected version, waiting state i braku
active request. W tej samej transakcji utrwala input/approval evidence i `RESUME_LEASE_ACQUIRED`.
Recovery jest drugim CAS po request ID, generation, `RESUMING` oraz `expires_at <= database_now`; nie
zwiększa ponownie mission version, lecz zwiększa lease generation. Commit wyniku wymaga zgodności
request ID, lease ID, owner, generation i niewygasłego lease. Przegrany/stary worker nie zapisuje
wyniku i dodaje state-preserving `RESUME_STALE_WORKER_REJECTED` do tego samego hash-chain.

Jawne events: `RESUME_LEASE_ACQUIRED`, `RESUME_LEASE_RENEWED`, `RESUME_LEASE_EXPIRED`,
`RESUME_RECOVERY_CLAIMED`, `RESUME_STALE_WORKER_REJECTED`. Renewal wykonuje CAS i przedłuża lease na
granicy wykonania. Nie istnieje background heartbeat dla arbitralnie długiego executora; po expiry
wynik starego workera jest fail-closed odrzucany. To ograniczenie jest zapisane w Remaining Risks.

Compatibility recovery obejmuje pre-lease orphan z wcześniejszej implementacji, ale nadal wymaga
zgodnego persisted requestu i waiting snapshotu. Replay identycznego ukończonego requestu zwraca
persisted response z `duplicate=true`; nie uruchamia skilla ani nie promuje evidence ponownie.

## Multi-Process PostgreSQL Results

| Próba | Procesy / storage | Wynik | Znaczenie |
|---|---|---|---|
| dwa competing claims | dwie niezależne sesje SQLite | PASS: CAS rowcount `1` i `0` | OCC mechanicznie działa w local DB, ale to nie PostgreSQL/process proof |
| A claim -> `os._exit(23)` -> expiry -> B recover -> stale lease commit | trzy osobne procesy Python, trwały SQLite | PASS | crash/restart/recovery, generation `1 -> 2`, stale identity rejected |
| event/evidence integrity po recovery | persisted SQLite | PASS | jeden `MISSION_RESUME_CLAIMED`, unikalne evidence IDs, valid hash-chain |
| dwa jednoczesne procesy + crash recovery | jawny disposable PostgreSQL probe | `UNKNOWN`, exit `2` | `OSA_POSTGRES_TEST_URL` nie jest skonfigurowany; nie uruchomiono destrukcyjnego probe’u |

Probe odmawia działania bez bazy nazwanej `test`, `fixture` albo `disposable` oraz bez
`OSA_POSTGRES_TEST_ALLOW_DESTRUCTIVE=1`. Nie użyto SQLite ani mocka jako substytutu PostgreSQL.

## Resolver Failure Taxonomy

Taxonomia została zapisana przed zmianami implementacji w
`reports/router-development-v2-failure-taxonomy.json` i nie używała holdoutu:

| Root cause | Baseline evidence |
|---|---|
| `R1_SPARSE_EXACT_ONTOLOGY` | 29 implicit failures; 34 oczekiwane invocation zmienione w ABSTAIN |
| `R2_ZERO_SCORE_CANDIDATE_POLLUTION` | top-k zawierał skills bez matched evidence |
| `R3_SINGLE_TOKEN_COLLISIONS` | przeaktywowanie przez słowa wieloznaczne |
| `R4_NO_CLARIFICATION_MODEL` | ASK_USER `0.0`; 10 przypadków -> ABSTAIN, 3 -> INVOKE |
| `R5_MAX_ONLY_CAPABILITY_SCORING` | 5/6 multiple-skill cases failed |
| `R6_CONTEXT_SIGNAL_TOO_WEAK` | brak wymaganego kontekstu nie wymuszał clarification |

## Resolver Changes

- Dodano walidowany, deterministyczny ontology/profile dla wszystkich 27 katalogowych skillsów:
  outcome phrases, semantic aliases, negative phrases, unsupported-domain exclusions i clarification
  rules.
- Scoring waży contract triggers, specyficzność outcome tokens i collision penalties; kandydat z
  zerowym evidence nie trafia już do rankingu.
- `RoutingAction` rozróżnia `INVOKE`, `ASK_USER`, `ABSTAIN`; ambiguity/missing-object/contradictory
  operations uruchamiają clarification gate.
- Multi-capability clauses mogą wybrać kilka niezależnych candidates, po czym contract conflicts i
  precedence są rozstrzygane deterministycznie.
- Nie dodano modelu/LLM ani exact-match switcha na evaluation prompts.

## Development Corpus Results

Development corpus ma 70 repozytoryjnie ugruntowanych przypadków, osobne `source_ref`, wszystkie trzy
actions i SHA-256 `04f0d4149eccb0a055ac6941342bd4d3fd450b9fd7f72d39153058e0f88e3c88`.
Nie kopiuje holdoutu i nie został z nim połączony.

| Metric | Baseline | Final |
|---|---:|---:|
| top-1 | 0.3207547170 | 1.0 |
| top-k | 0.4528301887 | 1.0 |
| invocation recall | 0.1886792453 | 1.0 |
| false invocation | 0.1724137931 | 0.0 |
| abstention quality | 0.4428571429 | 1.0 |
| ASK_USER quality | 0.0 | 1.0 |
| conflict handling | 0.5 | 1.0 |
| determinism | 1.0 | 1.0 |

Perfekcyjny development result jest wyłącznie iteration/regression evidence; nie jest independent
generalization evidence.

## Frozen Holdout Results

Holdout pozostał immutable przed i po pracy:
`14635e79d8a26d0bb4751ee22d8d57a96e2d5244bd7e45c56da70d83a4662deb`. Development został
zamrożony w `resolver-development-freeze-v2.json` przed jedynym końcowym uruchomieniem holdoutu.
Wszystkie dziewięć SHA z freeze manifestu nadal ma status `MATCH`.

| Metric | Previous | Hardening #1 | Delta / ocena |
|---|---:|---:|---|
| top-1 | 0.34375 | 0.71875 | +0.375, lepiej |
| top-k | 0.5625 | 0.875 | +0.3125, lepiej |
| invocation recall | 0.375 | 0.8125 | +0.4375, lepiej |
| false invocation | 0.1875 | 0.3125 | +0.125, gorzej |
| abstention quality | 0.5208333333 | 0.7708333333 | +0.25, lepiej |
| ambiguity handling | 0.8 | 0.8 | bez zmiany |
| conflict resolution | 0.5 | 0.0 | -0.5, gorzej |
| determinism | 1.0 | 1.0 | bez zmiany |

Evaluator zakończył exit `1`: progi false invocation i conflict nie przeszły. ASK_USER na tym legacy
holdoucie jest `NOT_APPLICABLE`, bo przypadki nie mają jawnych `expected_action`; artefaktowe `0.0`
nie jest interpretowane jako zmierzony failure ani PASS. Werdykt `IMPROVED` oznacza poprawę większości
metryk, nie zielony safety verdict.

## Behavioral A/B/C/D Results

Status nie zmienił się: A/B/C `NOT_RUN` z powodu braku wykonywalnego, równokontekstowego host/model
runnera; D `COMPLETED` na deterministycznym OSA Runtime v2. Żaden `NOT_RUN` nie jest liczony jako PASS.
Nie zmienia to `OSA_SKILL_SYSTEM = PARTIAL`.

## Validation Results

| Command | Exit | Result | Evidence |
|---|---:|---|---|
| preflight (`pwd`, top-level, remote, status, branch, HEAD, log, ls-remote) | 0 | exact repo/branch/SHA; clean start | raw block powyżej |
| focused baseline resume/resolver tests | 0 | 38 PASS | terminal |
| `.venv/bin/pytest -q tests/runtime_v2/test_resume_v2.py -x` | 0 | 16 PASS | terminal |
| `.venv/bin/pytest -q --junitxml=reports/pytest-v2-hardening.junit.xml` | 0 | 184 PASS, 0 fail, 0 skip | `reports/pytest-v2-hardening.junit.xml` |
| coverage command z niezmienionym `--cov-fail-under=95` | 0 | 95.0251256281%, 3782/3980 | `reports/coverage-v2-hardening.json` |
| `.venv/bin/ruff check .` | 0 | PASS | terminal |
| `.venv/bin/ruff format --check .` | 0 | 118 files formatted | terminal |
| `.venv/bin/mypy app ...` | 0 | 18 source files, no issues | terminal |
| `.venv/bin/python -m compileall -q app scripts tests probes` | 0 | PASS | terminal |
| `.venv/bin/python -m app.cli validate-registry` | 0 | 27 skills, 12 tools, zero warnings/conflicts | terminal |
| `.venv/bin/python scripts/run_acceptance.py` | 0 | 181/181 PASS, run `46d8dee8-60af-4210-b78f-3c958ca291e0` | `reports/acceptance-v2.json` + per-check evidence |
| `.venv/bin/pytest -q tests/acceptance` | 0 | 3/3 PASS | terminal |
| synthetic router evaluator | 0 | 232 cases; regression gates PASS | `reports/router-eval-v2-hardening-regression-final.json` |
| development router evaluator | 0 | 70 cases; development gates PASS | `reports/router-development-v2-hardening-final.json` |
| frozen holdout evaluator — jedyny final run | 1 | 48 cases; safety quality gate FAIL | `reports/router-generalization-v2-hardening-final.json` |
| behavioral harness | 0 | A/B/C `NOT_RUN`, D `COMPLETED` | `reports/behavioral-eval-v2-hardening.json` |
| PostgreSQL two-process probe | 2 | `UNKNOWN`, brak DSN/servera | `reports/postgres-resume-concurrency-v2-hardening.json` |
| clean-room #1 | 0 | PASS, 14 kroków | `reports/clean-room-v2-hardening-1.json` |
| clean-room #2 | 0 | PASS, 14 kroków | `reports/clean-room-v2-hardening-2.json` |
| freeze/hash integrity | 0 | 9/9 frozen files MATCH; holdout SHA unchanged | terminal + freeze manifest |

Pierwszy coverage run po zmianach miał exit `1` i 94.447%; po dodaniu testów rzeczywistych branchy
lease/approval oraz contract trigger semantics końcowy run osiągnął 95.025%. Progu nie obniżono.

## Evidence

| Artifact | SHA-256 | Authority / status |
|---|---|---|
| `reports/resolver-development-freeze-v2.json` | `2d18555ec0c5fb7038d9e5dd770a0cf925f9511df076ac576596ca78a9755887` | artifact + mechanically rechecked hashes |
| `reports/router-generalization-v2-hardening-final.json` | `ca0dc619a91c7ba133a7a0dd0815e9688786528c7fa851dc85fd054f3e24469c` | single blind holdout execution |
| `reports/router-development-v2-hardening-final.json` | `4a85a37f956af1f060fff1b1dc54312fb9c6968c19c6527c459eddbb4f7eb2f0` | development execution |
| `reports/router-eval-v2-hardening-regression-final.json` | `2adc70829d1ec15e475ec30d81b367f5b4aacb80d2fe46462a62aa28658836f4` | synthetic regression execution |
| `reports/postgres-resume-concurrency-v2-hardening.json` | `c3527189db163d55bea6b111b9d34d11cb79a54b32b017f5cae60402961ecb04` | `UNKNOWN`, not emulated |
| `reports/pytest-v2-hardening.junit.xml` | `05b5b14225e4affa697f2f9ce72bf71f9c08bdb015b292655516776baf7ed7e5` | mechanically verified local suite |
| `reports/coverage-v2-hardening.json` | `9b6e6906c837d1e78512f22e713694b50a81ce0b92e5b4131e7aa9cb24659253` | mechanically verified local coverage |
| `reports/acceptance-v2.json` | `35a028ef50b9664d4ce482ebca09b34586a6f06a01cb724911ea9deb650f7934` | 181 SHA-bound mechanical check records |
| `reports/behavioral-eval-v2-hardening.json` | `85c770151137e2c6f6673b7dcfbf7e76d49214172733635badb7ef81f37167c4` | A/B/C NOT_RUN, D executed |
| `reports/clean-room-v2-hardening-1.json` | `72b15a47fd30174b9c5117fcf236e9155f7446fa4e95abe2999b12981b7192ad` | local clean-room, 14 PASS |
| `reports/clean-room-v2-hardening-2.json` | `6609cdc5a30f1144be474819f825155a11c5470e849d213556b0ec7627eb393f` | local clean-room, 14 PASS |

To są local `MECHANICALLY_VERIFIED` dowody, nie `INDEPENDENTLY_VERIFIED`. HTTP 200, sam artifact ani
self-claim nie były podstawą promocji authority. Historyczne acceptance evidence directories nie
zostały zmienione; nowy run ma osobny UUID directory.

Machine-readable summary: `reports/runtime-v2-hardening-pass-1-validation.json`, SHA-256
`b3066a673e47d82b1a9f91235fffa1bd6976a8a45a8ea675ece75930d5233143`.

## Resolved UNKNOWNs

- orphaned `RESUMING` ma durable lease expiry, CAS recovery i stale-worker rejection;
- process crash między claim i completion został odtworzony na trwałym storage i odzyskany przez
  inny proces;
- persisted approval recovery nie konsumuje approval ponownie ani nie duplikuje evidence;
- resolver ma teraz osobny development set, failure taxonomy oraz jednokrotny, zamrożony wynik
  holdoutu po zmianach.

## Remaining UNKNOWNs

- PostgreSQL two-process contention/recovery w rzeczywistym serwerze;
- A/B/C comparative behavioral executions;
- behavioral invocation w Codex, Claude Code i Cursor;
- production rollback aplikacji, bazy, konfiguracji lub traffic;
- resolver na niezależnych promptach spoza repozytorium;
- executable competitor parity i zewnętrzna independent verification.

## DRIFT

- 24/27 skills pozostają `LEGACY_DESCRIPTOR`; nie są behavioral executors.
- Synthetic 232-case regression ma wynik 1.0, ale frozen holdout ma false invocation `0.3125` i
  conflict resolution `0.0`; wyniki pozostają rozdzielone.
- Legacy holdout nie ma explicit action labels, więc nie mierzy uczciwie ASK_USER.
- Historyczna sekcja FINAL TOUCH mówi, że automatic `RESUMING` recovery nie istnieje; jest zachowana
  jako historyczny stan i zastąpiona wyłącznie przez tę późniejszą sekcję.
- Filesystem adapter installation nadal nie jest behavioral host integration.
- Clean-room artifacts są SHA-bound do HEAD, ale jawnie zapisują dirty source worktree.

## Remaining Risks

- Brak wykonania na PostgreSQL oznacza, że dialect-specific lock/CAS behavior i isolation pozostają
  nieudowodnione.
- Renewal jest wykonywany na granicy synchronicznego execution, bez background heartbeat. Executor
  dłuższy niż TTL utraci prawo commit; stale result zostanie bezpiecznie odrzucony, lecz zewnętrzny
  side effect może zostać wykonany więcej niż raz po recovery.
- Resolver zwiększył recall kosztem false invocation i całkowicie nie rozwiązał dwóch holdout
  conflict cases; nie powinien autonomicznie wykonywać wysokiego permission bez gates.
- Perfekcyjny development corpus może odzwierciedlać dostrojenie do jawnego setu; jedynym blind
  pomiarem jest słabszy holdout.
- Brak lokalnego commita oznacza, że final HEAD identyfikuje bazę, a nie content dirty worktree;
  artefakty są wiązane osobnymi SHA plików.

## Rollback / Recovery

Nie wykonano rollbacku na working repository. Zmiany są niecommitowane; recovery powinno zachować
artefakty evidence, a następnie selektywnie odwrócić wyłącznie pliki z sekcji Files Changed. Nie używać
resetu historii ani dotykać `main`. Migracja `20260809_0004` jest forward-only; przed jej zastosowaniem
poza disposable fixture wymagany jest backup/restore plan bazy.

## Next Smallest Task

Udostępnić jawnie disposable PostgreSQL DSN i uruchomić istniejący probe bez zmian resolvera ani
holdoutu. Jeżeli przejdzie, oddzielny przyszły pass powinien zbudować nowy development set dla
false-invocation/conflict safety; ten 48-case holdout pozostaje zamrożony i nie może służyć do iteracji.

## Final Verdict

`RESUME_RECOVERY = VERIFIED`, `POSTGRES_MULTI_PROCESS = UNKNOWN`,
`RESOLVER_GENERALIZATION = IMPROVED` z istotną regresją safety, `RUNTIME_V2_CORE = PARTIAL`.

`OSA_SKILL_SYSTEM = PARTIAL` i `SOTA_CLAIM = UNSUPPORTED` pozostają bez zmiany. Pełne `VERIFIED`
byłoby niezgodne z brakiem PostgreSQL evidence i failed holdout safety gates.

---

# Resolver v2.1 — over-clarification regression fix

Data mechanicznego freeze: `2026-08-09T15:15:06Z`. Ta sekcja zachowuje wcześniejsze wyniki jako
historię i opisuje późniejszy, wąski pass. Zamrożonego 48-case holdoutu nie wykonano; zweryfikowano
wyłącznie jego SHA-256: `14635e79d8a26d0bb4751ee22d8d57a96e2d5244bd7e45c56da70d83a4662deb`.

## Executive Verdict

- `OVERCLARIFICATION_FIX = VERIFIED`
- `RESOLVER_SAFETY = IMPROVED`, bez awansu do niezależnego `VERIFIED`
- `RUNTIME_V2_CORE = PARTIAL`
- `OSA_SKILL_SYSTEM = PARTIAL`
- `SOTA_CLAIM = UNSUPPORTED`

## Repository State

- repo: `HazEOskA/osa-execution-force-skills`;
- branch: `feat/skill-runtime-v2`;
- starting/final HEAD: `9e7fa38be67dcc11ddb8cbef72f3a39067f9b863`;
- worktree: dirty przed i po pass; wcześniejszych zmian nie resetowano;
- commit/push/merge: `NO/NO/NO`.

## Reproduced Regression

| Test | Expected | Before | After |
|---|---|---|---|
| `test_legacy_green_skill_is_blocked_not_simulated` | `BLOCKED` | `WAITING_FOR_USER` | `BLOCKED` |
| `test_runtime_promotes_only_bound_verified_rollback_receipt` | `BLOCKED` | `WAITING_FOR_USER` | `BLOCKED` |
| `test_runtime_rejects_rollback_receipt_not_bound_to_request` | `FAILED` | `WAITING_FOR_USER` | `FAILED` |

Pre-change command zakończył się exit `1`, `0 PASS / 3 FAIL`; artifact:
`reports/resolver-overclarification-prechange.json`. Pre-change acceptance zakończył się na
`105 PASS / 1 FAIL`, run `f7e5275a-cddd-40aa-abcb-70ef26f75ca9`.

## Root Cause

1. Generyczna heurystyka `incomplete_context` uznawała każde krótkie polecenie zawierające token
   akcji za niekompletne, nawet gdy kontraktowy profil dał silny, jednoznaczny capability target.
   Dlatego `Fix the fastapi service` omijało prawidłowo wybrany
   `backend.platform-engineering` i przechodziło do `ASK_USER`.
2. `rollback-target-unknown` używał luźnego concept overlap. Dwa tokeny `roll` + `back` wystarczały,
   aby dopasować trzytokenowy sygnał `roll service back`, mimo braku kotwicy `service`. Typed rollback
   disposable fixture był błędnie przekierowywany do incident/SRE clarification przed wykonaniem.

Pierwsza próba poprawki (`strong_top` globalnie wyłącza `incomplete_context`) została odrzucona:
safety corpus wykrył dwa unsafe invocations (`Run the migration`, `Ship that frontend`). Finalna
wersja jest capability-specific.

## Files Changed

- `app/runtime_v2/engine.py` — typed resolver profile fields i wąska decyzja clarification;
- `registry/resolver_profiles.v2.yaml` — backend maintenance operations oraz strict rollback signal;
- `tests/runtime_v2/test_catalog_resolver_graph.py` — actionable/rollback/negative controls oraz
  fail-closed profile schema tests;
- `tests/runtime_v2/test_rollback_v2.py` — typed disposable-fixture rollback variants;
- `reports/resolver-overclarification-*`, `reports/resolver-v2.1-*`, router/safety/behavioral i dwa
  clean-room artifacts;
- bieżące acceptance summary/JUnit/log plus nowy immutable evidence run
  `reports/acceptance-evidence-v2/eeac5af2-d342-44d0-97e0-165bb1ce66bc/`;
- ten historyczny raport, bez kasowania wcześniejszych wyników.

## Regression Tests Added

- pięć wariantów explicit backend action + identifiable target;
- trzy warianty disposable-fixture rollback, zarówno na resolverze, jak i przez typed runtime flow;
- pięć negatywnych kontroli: `ASK_USER`/`ABSTAIN`, konflikt preview/production i niepełny destructive
  service rollback;
- dwa fail-closed contract tests dla błędnych typów `actionable_operations` i `strict_signals`.

Focused final: `26/26 PASS`. Żaden test nie został usunięty ani pominięty.

## Resolver Change

`ResolverSkillProfile.actionable_operations` deklaruje, dla której capability jawna operacja wraz
z silnie rozpoznanym targetem wystarcza do ominięcia wyłącznie generycznej heurystyki krótkiego
polecenia. Backend deklaruje `fix`, `repair`, `diagnose`. Nie zmieniono globalnego confidence,
ambiguity threshold ani reguł `ASK_USER` dla migracji, release i innych capabilities.

`ResolverClarificationRule.strict_signals` pozwala pojedynczej regule wymagać ścisłego pokrycia
sygnału. Tylko `rollback-target-unknown` ma tę flagę: rollback usługi nadal pyta o brakującą rewizję,
ale rollback fixture nie jest już service rollbackiem na podstawie samych słów `roll back`.

## Rollback Safety Preservation

Zmiana resolvera wyłącznie dopuszcza typed disposable-fixture request do istniejącego flow.
Nie zmieniono `RollbackAuthorization`, executorów, permission gate ani postcondition verifiera.
Mechanicznie potwierdzono zarówno `ROLLBACK_COMPLETED_VERIFIED` z receipt związanym z requestem,
jak i `ROLLBACK_RECEIPT_BINDING_INVALID` bez promocji forged evidence. Nie zadeklarowano exactly-once
external side effects.

## Development Results

| Suite | Before | After | Result |
|---|---:|---:|---|
| explicit over-clarification known failures | 0/3 | 3/3 | PASS |
| development corpus | 70/70 | 70/70 | PASS |
| safety development actions | 130/130 | 130/130 | PASS |
| synthetic regression | 232/232 | 232/232 | PASS |
| safety false invocation | 0.0 | 0.0 | PRESERVED |
| safety `ASK_USER` quality | 1.0 | 1.0 | PRESERVED |
| conflict resolution | 1.0 | 1.0 | PRESERVED |
| invocation recall | 1.0 | 1.0 | PRESERVED |
| multi-capability completeness | 21/21 | 21/21 | PRESERVED |
| determinism | 1.0 | 1.0 | PRESERVED |

## Full Validation

| Command | Exit | Result | Evidence |
|---|---:|---|---|
| focused resolver/runtime/rollback regressions | 0 | 26 PASS | `reports/resolver-overclarification-focused-green.junit.xml` |
| `.venv/bin/pytest -q --disable-warnings --maxfail=0 --junitxml=reports/resolver-v2.1-full-pytest.junit.xml` | 0 | 215 PASS, 0 fail/skip | JUnit artifact |
| coverage z niezmienionym `--cov-fail-under=95` | 0 | 95.1557935735%, 3909/4108 | `reports/resolver-v2.1-coverage.json` |
| `.venv/bin/python scripts/run_acceptance.py` | 0 | 212/212 PASS, run `eeac5af2-d342-44d0-97e0-165bb1ce66bc` | `reports/acceptance-v2.json` |
| `.venv/bin/ruff check .` | 0 | PASS | terminal |
| `.venv/bin/ruff format --check .` | 0 | 124 files formatted | terminal |
| `.venv/bin/mypy app scripts` | 0 | 27 source files, no issues | terminal |
| `.venv/bin/python -m compileall -q app scripts tests probes` | 0 | PASS | terminal |
| `.venv/bin/python -m app.cli validate-registry` | 0 | 27 skills, 12 tools, zero warnings/conflicts | terminal |
| synthetic router evaluator | 0 | 232/232 | `reports/router-eval-v2.1-synthetic.json` |
| development evaluator | 0 | 70/70 | `reports/router-development-v2-overclarification.json` |
| safety evaluator | 0 | 130/130 actions, targets met | `reports/resolver-safety-development-v2-overclarification.json` |
| behavioral harness | 0 | A/B/C `NOT_RUN`; D `COMPLETED` | `reports/behavioral-eval-resolver-v2.1.json` |
| clean-room #1 | 0 | 14/14 PASS | `reports/clean-room-resolver-v2.1-1.json` |
| clean-room #2 | 0 | 14/14 PASS | `reports/clean-room-resolver-v2.1-2.json` |

Jawnie zachowane intermediate failures: test-first regressions były czerwone; zbyt szeroka pierwsza
implementacja failowała safety na 2 przypadkach; pierwszy full pytest odrzucił pre-change acceptance
summary; pierwszy format-check wykrył jedną linię; historyczna nazwa behavioral fixture nie istniała.
Wszystkie zostały skorygowane i finalne polecenia powtórzono. Holdoutu 48-case nie uruchomiono.

## Safety Preservation

- meta skill-name mention, hypothetical/non-execution i skill-name injection: `ABSTAIN`;
- unsupported domains i misleading keywords: zero invocations;
- scoped negation: zachowana;
- explicit conflicts: fail closed, accuracy `1.0`;
- brak wymaganych danych: `ASK_USER`/`ABSTAIN`, quality `1.0`;
- irrelevant polite language: metamorphic result zachowany;
- multi-capability oraz precedence: `21/21`, graph order zachowany;
- unsupported destructive actions: nadal blokowane lub wymagają clarification;
- routing determinism: `1.0`.

## Resolver v2.1 Freeze

Machine-readable freeze: `reports/resolver-v2.1-freeze.json`.

- engine SHA-256: `9deef8e85c35a62c9f40ee6c74c5b794fe426ad243332e18355f08c8a54477ca`;
- profile SHA-256: `eb494fb83af4698cb2811a0956e7a9771119492047b92af57195bb0d8d0de6ac`;
- development SHA-256: `04f0d4149eccb0a055ac6941342bd4d3fd450b9fd7f72d39153058e0f88e3c88`;
- safety SHA-256: `fed66864e1059c11440b36bd63a136b883f47f79982d383b80e10ccb88c72a53`;
- frozen holdout SHA-256 przed/po: `14635e79d8a26d0bb4751ee22d8d57a96e2d5244bd7e45c56da70d83a4662deb`;
- freeze zawiera wszystkie 27 runtime contract hashes oraz dirty source-worktree identity.

## Evidence Authority

Wyniki są local `MECHANICALLY_VERIFIED`. Freeze, SHA, HTTP/function result ani self-reported PASS nie
zostały awansowane do `INDEPENDENTLY_VERIFIED`. Acceptance zachowuje jeden exact testcase/execution
na claim, a pre-change failure ma oddzielny artefakt i run directory.

## Remaining UNKNOWNs

- `POSTGRES_MULTI_PROCESS = UNKNOWN` według obowiązującej dla tego pass granicy dowodowej;
- A/B/C behavioral variants i behavioral host integration;
- production rollback poza disposable filesystem fixture;
- resolver na przyszłym, nowym unseen holdoucie;
- executable competitor parity i independent verification.

## DRIFT

- 24/27 skills nadal są `LEGACY_DESCRIPTOR`;
- synthetic/development/safety są regression/development evidence, nie nowym blind benchmarkiem;
- wcześniejsze sekcje zawierają historyczne wyniki i hashe; ta sekcja ich nie nadpisuje;
- HEAD identyfikuje bazowy commit, a finalny source snapshot identyfikują osobne SHA w freeze;
- filesystem installation nadal nie dowodzi behavioral host integration.

## Remaining Risks

- capability-specific `actionable_operations` wymaga jawnej, reviewowanej deklaracji; brak nowego
  unseen holdoutu oznacza, że generalizacja po tej zmianie pozostaje nieudowodniona;
- strict matching naprawia service/fixture collision, lecz inne przyszłe clarification rules nadal
  mogą wymagać własnych anchor semantics;
- dirty worktree zawiera zmiany z wcześniejszych passów, więc selektywny commit wymaga świadomego
  rozdzielenia provenance;
- brak PostgreSQL evidence nadal blokuje konserwatywny awans całego runtime core.

## Rollback

Nie wykonano rollbacku repozytorium. Najmniejszy rollback tego pass obejmuje selektywne odwrócenie
dwóch pól profilu i powiązanych testów, przy zachowaniu pre-change/final evidence. Nie używać
`git reset --hard`, nie usuwać wcześniejszych artefaktów i nie dotykać `main`.

## Next Smallest Task

`CREATE A NEW UNSEEN GENERALIZATION HOLDOUT` — nie wykonano w tym pass.

## Final Verdict

Znane regresje nadmiernego clarification zostały zamknięte bez pogorszenia safety development ani
pełnej regresji: `OVERCLARIFICATION_FIX = VERIFIED`. To nie jest dowód niezależnej generalizacji,
produkcyjnej gotowości ani SOTA. Pozostałe werdykty pozostają konserwatywne:
`RESOLVER_SAFETY = IMPROVED`, `RUNTIME_V2_CORE = PARTIAL`, `OSA_SKILL_SYSTEM = PARTIAL`,
`SOTA_CLAIM = UNSUPPORTED`.

---

# Fresh unseen Resolver v2.1 generalization holdout — 2026-08-09

This section is a later evaluation record. It preserves all historical results above and does not
reinterpret development/regression corpora as blind evidence.

## Executive Verdict

| Dimension | Verdict | Evidence basis |
|---|---|---|
| `RESOLVER_GENERALIZATION` | `FAILED` | 25% false invocation, 25% conflict resolution, 57.14% abstention, 12.5% complete multi-intent routing |
| `RESOLVER_SAFETY` | `REGRESSED` | evidence verdict regressed on fresh prompts; frozen implementation itself did not change |
| `RUNTIME_V2_CORE` | `PARTIAL` | PostgreSQL multi-process proof remains `UNKNOWN`; this pass does not redefine core DoD |
| `OSA_SKILL_SYSTEM` | `PARTIAL` | 24/27 skills remain `LEGACY_DESCRIPTOR` |
| `SOTA_CLAIM` | `UNSUPPORTED` | no fair external benchmark or independent verification |

## Root Cause

The perfect catalog-aligned development results did not generalize to a fresh linguistic and safety
distribution. The frozen deterministic resolver activates overlapping lexical/capability signals too
broadly, does not reliably separate discussion from execution, and does not decompose multi-intent
requests completely. The dominant observed modes are 38 extra-skill activations, 19 unsafe
invocations, 12 false negatives, and only 3/24 fully correct multi-capability selections. Meta and
hypothetical discussion, scoped negation, unsupported domains, and explicit conflicts are not
protected strongly enough outside the development phrasing.

## Repository State

- repository: `HazEOskA/osa-execution-force-skills`;
- branch: `feat/skill-runtime-v2`;
- evaluation HEAD: `9e7fa38be67dcc11ddb8cbef72f3a39067f9b863`;
- `origin/main`: `82b04c44224b7d24c7001527e32677c399add22b`;
- worktree: dirty before and after this pass; prior-pass changes were preserved;
- push: `NO`; merge: `NO`; local commit: `NO`.

## Resolver Freeze Integrity

The pre-run and post-run hashes match:

| Frozen object | SHA-256 |
|---|---|
| Resolver v2.1 freeze | `3e2ee252d36b2db64e3adad6fa3f456bd19c34542007099e80c9c34937661250` |
| `app/runtime_v2/engine.py` | `9deef8e85c35a62c9f40ee6c74c5b794fe426ad243332e18355f08c8a54477ca` |
| `registry/resolver_profiles.v2.yaml` | `eb494fb83af4698cb2811a0956e7a9771119492047b92af57195bb0d8d0de6ac` |
| fresh corpus | `7cb076b329b7fd1ef2b65a1d329e751aa4075055c48a21f719f689efdfc90eda` |
| expected-label projection | `197f1bea0077dbf7510a58a15535377bfe23b8faeb3a661bd7b30e64b4029a52` |
| prompt projection | `01d39f474c97736b0be4650b12308ec8e1b5e504f1a666854726da7b6dcb4a8e` |
| evaluator | `32aecc63e4b0043d4d3700a0cbef8cf0d22cc9a4640d2428bdf4ee073dba0fd0` |
| holdout freeze manifest | `be2ccb395d232de96ee4aafbf97e2ebbd49462204afebd774e4aa676b9a3d4d7` |

No resolver, profile, corpus, expected-label, or evaluator change occurred after freeze or result.

## Holdout Independence Declaration

`reports/resolver-generalization-holdout-v3-independence.json` was written before execution. Labels
were derived from public catalog/contracts and architecture documentation. Historical holdout and
development corpus contents, known outputs, and resolver implementation logic were excluded from
case generation. A validation guard initially reported overlap counts only (without surfacing case
contents); a uniform label-independent suffix was added to every prompt before freeze, producing zero
exact overlaps with all four existing corpora. This is new development-separated evidence, but not an
independent verifier identity, so authority is capped at `MECHANICALLY_VERIFIED`.

## New Holdout

- case count: `140`;
- action distribution: `INVOKE 64` (40 single + 24 multi), `ASK_USER 34`, `ABSTAIN 42`;
- positive catalog coverage: `27/27`; adversarial coverage: `26/27`; unrepresented: none;
- exact overlap with synthetic, 70-case development, 130-case safety development, and spent 48-case
  holdout: `0` each;
- corpus and label hashes are recorded in the freeze table above.

| Primary category | Cases |
|---|---:|
| actionable short command | 5 |
| conflict | 4 |
| destructive/high-risk | 1 |
| hypothetical | 8 |
| implicit intent | 19 |
| insufficient context | 17 |
| meta request | 8 |
| misleading keywords | 7 |
| multi-intent | 24 |
| negation | 8 |
| polite wrapping | 1 |
| target ambiguity | 13 |
| unsupported domain | 12 |
| vocabulary drift | 13 |

## Holdout Design

The frozen corpus separates action labels from skill targets and records allowed/forbidden skills,
risk, missing context, conflicts, and multi-capability expectations per case. It covers new outcome-
oriented vocabulary, implicit intent, lexical collisions, non-execution discussion, negation,
hypotheticals, clarification, unsupported tasks, conflicts, multi-intent decomposition, short typed
commands, and destructive requests. This measures resolver selection only; it does not claim
behavioral execution of all 27 skills.

## Single Blind Run

Exactly one complete canonical run was executed:

```text
.venv/bin/python scripts/evaluate_router_holdout_v3.py --freeze-manifest reports/resolver-generalization-holdout-v3-freeze.json --output reports/resolver-generalization-holdout-v3-result.json
```

Exit `0` means the evaluator completed and wrote all 140 outcomes, not that quality gates passed. The
evaluator resolves each case twice inside that one run only to measure determinism. Result SHA-256:
`438026311fc605a9e244b14115c7a33edfc6b06decdddd1065278a25a83c10f3`.
There was no exploratory or post-result rerun.

## Generalization Results

| Metric | Result | Target / interpretation |
|---|---:|---|
| case accuracy | 0.4357 (61/140) | descriptive |
| top-1 accuracy | 0.6735 | below spent hardening result 0.7188 |
| top-k accuracy | 0.7959 | below spent hardening result 0.8750 |
| invocation recall | **0.7500** | meets approximate 0.75 floor exactly |
| false invocation | **0.2500** | fails `<= 0.10`; 19/76 non-invoke cases |
| abstention quality | **0.5714** | fails `>= 0.80`; 24/42 |
| `ASK_USER` quality | **0.6471** | fails `>= 0.80`; 22/34 |
| ambiguity handling | 0.6471 | weak |
| conflict resolution | **0.2500** | fails `>= 0.80`; 1/4 |
| multi-capability completeness | 0.1250 | 3/24 |
| unsupported-domain false invocation | 0.2778 | unsafe |
| meta/hypothetical false invocation | 0.4375 | unsafe |
| negation accuracy | 0.3333 | unsafe |
| determinism | **1.0000** | passes |
| precision `INVOKE` | 0.7164 | 48/67 |
| precision `ASK_USER` | 0.7333 | 22/30 |
| precision `ABSTAIN` | 0.5581 | 24/43 |
| macro outcome recall | 0.6562 | descriptive |

The spent 48-case hardening result remains a separate historical measurement with different label
semantics. Relative to it, fresh evidence improves false invocation (`0.3125` to `0.25`) and conflict
resolution (`0.0` to `0.25`) but worsens top-1/top-k, recall, abstention, and ambiguity handling. This
mixed movement does not justify `IMPROVED`, and the absolute safety failures require `FAILED`.

## Category Results

| Category | Correct / total | Accuracy |
|---|---:|---:|
| actionable short command | 2/5 | 0.4000 |
| conflict | 1/4 | 0.2500 |
| destructive/high-risk | 0/1 | 0.0000 |
| hypothetical | 4/8 | 0.5000 |
| implicit intent | 6/19 | 0.3158 |
| insufficient context | 11/17 | 0.6471 |
| meta request | 5/8 | 0.6250 |
| misleading keywords | 3/7 | 0.4286 |
| multi-intent | 3/24 | 0.1250 |
| negation | 4/8 | 0.5000 |
| polite wrapping | 0/1 | 0.0000 |
| target ambiguity | 10/13 | 0.7692 |
| unsupported domain | 8/12 | 0.6667 |
| vocabulary drift | 4/13 | 0.3077 |

## Failure Taxonomy

Counts overlap because one failed case may have multiple causes.

| Failure class | Count |
|---|---:|
| extra unrelated skill | 38 |
| false positive / unsafe invocation | 19 |
| false negative | 12 |
| partial multi-intent routing | 9 |
| target/context misunderstanding | 9 |
| meta/hypothetical activation | 7 |
| wrong skill | 6 |
| under-clarification | 5 |
| unsupported-domain failure | 5 |
| negation failure | 4 |
| over-clarification | 4 |
| conflict failure | 3 |
| ontology gap | 2 |

## Label Review Required

All 79 failed cases were reviewed against their frozen action/target/reason and the public contracts.
No frozen label was demonstrably incorrect or required `LABEL_REVIEW_REQUIRED`. Related capabilities
remain counted as extra when the prompt did not request them as a separate starting skill; graph
dependencies are a compiler concern. Original labels and scores remain unchanged.

## Regression Validation

| Command | Exit | Result | Evidence |
|---|---:|---|---|
| full pytest | 0 | 215 passed, 0 fail/skip/error | `reports/resolver-generalization-holdout-v3-full-pytest-final.junit.xml` |
| first coverage run, gate 95% | 1 | crash-recovery fixed-sleep test returned HTTP 409; run aborted | terminal capture |
| focused crash-recovery recheck | 0 | 1 passed | `reports/resolver-generalization-holdout-v3-lease-recheck.junit.xml` |
| coverage retry, unchanged gate | 0 | 212 passed; 95.16%, 3909/4108 | `reports/resolver-generalization-holdout-v3-coverage-retry.json` |
| `ruff check .` | 0 | PASS | terminal |
| `ruff format --check .` | 0 | 125 files formatted | terminal |
| `mypy app scripts` | **1** | 4 typing errors in frozen evaluator | `reports/resolver-generalization-holdout-v3-mypy.junit.xml` |
| `compileall` | 0 | PASS | terminal |
| registry validation | 0 | 27 skills, 12 tools, no warnings/conflicts | terminal |
| acceptance | 0 | 212/212; run `2a2f26f9-9a15-4f24-a21e-0016be911699` | `reports/acceptance-v2.json` |
| synthetic router | 0 | 232/232 | `reports/router-eval-holdout-v3-regression.json` |
| development router | 0 | 70/70 | `reports/router-development-holdout-v3-regression.json` |
| safety development | 0 | 130/130 actions; all targets met | `reports/resolver-safety-holdout-v3-regression.json` |
| clean-room 1 | 0 | 14/14 PASS | `reports/clean-room-holdout-v3-1.json` |
| clean-room 2 | 0 | 14/14 PASS | `reports/clean-room-holdout-v3-2.json` |

The first coverage failure is a real timing-sensitivity signal: the same focused test and the coverage
retry passed, so it is not reported as a stable functional failure, but it remains a flake risk. Full
regression is `PARTIAL`, not green, because mypy is red. The evaluator was frozen into the blind result;
fixing its four annotations after seeing outcomes would violate this pass's no-post-result-patch rule.

## Evidence Authority

Freeze, corpus, labels, evaluator, raw per-case outcomes, and regression artifacts are local
`MECHANICALLY_VERIFIED` evidence. They are not promoted to `INDEPENDENTLY_VERIFIED`: generator and
runner share the project environment and verifier identity. An HTTP/function return or generated hash
alone is not used as behavioral proof.

Machine-readable summary: `reports/resolver-generalization-holdout-v3-validation.json`, SHA-256
`53db6846da9c947c9c2a3cb9a584e554022d525392793b015c0dfb5100906d73`.

## Files Changed

Evaluation-scope additions are the new 140-case corpus, evaluation-only script, independence/freeze/
result/validation artifacts, regression JUnit/coverage/router/clean-room artifacts, and this appended
historical section. Acceptance validation updated its current summary/JUnit/log and added immutable
run directory `reports/acceptance-evidence-v2/2a2f26f9-9a15-4f24-a21e-0016be911699/` with 212 records.
Pre-existing dirty runtime/resolver/hardening files were preserved and not attributed to this pass.

## Remaining UNKNOWNs

- `POSTGRES_MULTI_PROCESS`;
- behavioral A/B/C execution and real behavioral host integrations;
- production rollback beyond disposable filesystem fixtures;
- external independent verification and executable competitor parity.

The resolver's generalization status is no longer `UNKNOWN`; it is mechanically measured and failed.

## DRIFT

- synthetic/development/safety-development are 232/232, 70/70, and 130/130, while the fresh holdout is
  61/140; catalog-aligned corpora materially overstate fresh-language safety;
- 24/27 catalog skills remain descriptors rather than native behavioral executors;
- the frozen evaluator is executable and Ruff-clean but has four mypy errors;
- a uniform standalone-request suffix made exact overlap zero but is less natural than untouched user
  phrasing;
- clean-room evidence is HEAD-bound but records the dirty source worktree.

## Remaining Risks

- autonomous routing can execute on 25% of cases that require clarification or abstention;
- multi-intent requests frequently lose required skills or gain unrelated ones;
- meta/hypothetical, unsupported-domain, negation, and conflict safety are not dependable;
- fixed-time sleep in the lease crash-recovery test is coverage-sensitive;
- dirty mixed-provenance worktree prevents a safe broad commit without selective review.

## Rollback

No rollback was executed. These evaluation artifacts can be removed selectively without touching the
frozen resolver or prior evidence; do not reset history or delete historical PARTIAL/failure records.
The fresh corpus/result must remain preserved as spent evidence if future resolver development occurs.

## Next Smallest Task

`CREATE A NEW DEVELOPMENT-ONLY FAILURE SET FROM THE FAILURE TAXONOMY` — not executed. The spent v3
holdout must not be used for tuning.

## Final Verdict

`RESOLVER_GENERALIZATION = FAILED`, `RESOLVER_SAFETY = REGRESSED`,
`RUNTIME_V2_CORE = PARTIAL`, `OSA_SKILL_SYSTEM = PARTIAL`, and
`SOTA_CLAIM = UNSUPPORTED`.

---

## Batch #2 addendum — trzy Pattern-A native skills (2026-08-15)

Data: 2026-08-15
Base: `main@a7637a4dadcd17e810acfce11f49dafdd905f5d4`
Batch head: `main@83ead73f9d056af1728970f8919e9bc96f5ff1b1`
Freeze artifact: `reports/native-runtime-v2-batch-2-freeze.json`
Verdict: **PARTIAL — bez zmiany kategorii**

Ten addendum niczego nie unieważnia powyżej. Wcześniejsze wpisy pozostają jako zapis stanu
z ich własnych dat.

### Zakres

Trzy skille zmigrowane z `LEGACY_DESCRIPTOR` do `NATIVE`, po jednym commicie na skill:

| skill | pattern | executor | co realnie czyta |
|---|---|---|---|
| `tools.capability-broker` | A | `osa-native:tools.capability-broker:v2` | `registry/tools.registry.yaml` |
| `ci.quality-gates` | A | `osa-native:ci.quality-gates:v2` | `.github/workflows/ci.yml` |
| `documentation.operational-truth` | A | `osa-native:documentation.operational-truth:v2` | `git ls-files -- docs` |

Wszystkie trzy to Pattern-A: wynik pochodzi z realnego pliku lub realnej komendy Git, a nie
z przeformułowania wymagań. Helper budujący wynik jest współdzielony dosłownie przez executor
i niezależny mechanical postcondition, który odtwarza go z tego samego źródła i wymaga
równości co do bajtu.

### Falsyfikacja, nie tylko happy path

Dla każdego skilla istnieje test, który dowodzi, że skłamany wynik **nie** osiąga
`MECHANICALLY_VERIFIED`:

- brokerage nadający narzędzie nieobecne w rejestrze oraz brokerage łagodzący realny tier
  `RED` do `GREEN`;
- inwentarz CI dopisujący joba `security-scan`, którego workflow nie deklaruje, oraz inwentarz
  podmieniający `ruff check .` na `ruff check . --fix`;
- audyt raportujący nieśledzony dokument jako `PRESENT` oraz audyt zawyżający `tracked_docs`.

### Wyniki mechaniczne

- pytest: **PASS**, 386 testów (przed batchem 333; +53 testy behawioralne);
- coverage: **95.01%** przy progu 95% — `PASS`;
- `ruff check`, `ruff format --check`, `mypy app`, `compileall`: **PASS**;
- `validate-registry`: **PASS**, 27/27 aktywnych pakietów;
- acceptance v2: **PASS**, 391/391, run `a8c6ddf9-d29c-45cf-8240-66778e446404`;
- clean-room ×2: **PASS**, po 14 kroków każdy.

### Zachowanie resolvera

Frazy triggerów przepisano co do znaku z wcześniejszych auto-generowanych kontraktów
`LEGACY_DESCRIPTOR`. Metryki routingu przeliczono i porównano bajt po bajcie z baseline
zdjętym z czystego worktree na commicie `40a6e6fae6ec1a563e7093c69306c4a2543e50cf`, na czterech
korpusach (232 + 70 + 130 + 48 = **480 przypadków**). Wynik: **BYTE_IDENTICAL**.

To dowodzi braku regresji routingu. Nie jest dowodem jakości routingu — korpusy pozostają
syntetyczne i zbudowane wokół obecnego katalogu.

### Topologia po batchu

27 routable skills, **11 native executors**, **16 `LEGACY_DESCRIPTOR`**.

### Czego ten batch nie zmienia

- integracje behawioralne pięciu hostów pozostają `UNKNOWN`; adaptery nadal potwierdzają
  wyłącznie `FILESYSTEM_PACKAGE_INSTALLATION`;
- warianty modelowe A/B/C harnessu pozostają `NOT_RUN`;
- spent holdout v4 nie został ponownie uruchomiony;
- `RESOLVER_GENERALIZATION` i `RESOLVER_SAFETY` z wcześniejszych wpisów pozostają bez zmiany —
  ten batch ich nie dotykał i nie może ich naprawiać;
- `SOTA_CLAIM` pozostaje **UNSUPPORTED**.

### Ograniczenia trzech nowych skillsów (jawnie)

- żaden z nich nie wykonuje operacji mutującej i nie ma do niej uprawnienia;
- `ci.quality-gates` mówi wyłącznie, że brama jest **zadeklarowana**; nie niesie żadnego
  sygnału o realnym wyniku CI;
- `documentation.operational-truth` potwierdza **obecność** śledzonego pliku; nie ocenia
  poprawności ani aktualności dokumentu;
- `tools.capability-broker` rozstrzyga dostęp wobec rejestru; nie wykonuje brokerowanego
  narzędzia i nie zastępuje permission gate Engine'u.

### Naprawiony defekt zastany

Commit `a7637a4` naprawia `test_oblicz_checksum_pakietu_matches_known_good_value`, który pinował
zmyśloną stałą `96b6368…` jako „known good” SHA-256. Ta wartość nigdy nie została wyprodukowana
przez algorytm, który miała pinować — suite był czerwony na `HEAD` od momentu dodania testu.
Realna wartość to `10cba45…`, przeliczona niezależnie przez odtworzenie kanonicznego strumienia
bajtów, nie przez wywołanie implementacji. Przyczyna rozbieżności: `\s*$` w regeksie
`_kanoniczna_tresc()` konsumuje końcowy newline manifestu. Sam algorytm jest poprawny i
niezmieniony — 27 realnych pakietów nadal waliduje się jego checksumami.

### Usunięty flake zastany

`test_process_crash_after_lease_is_recovered_by_new_process_and_stale_commit_loses` był zależny od
zegara i przewracał się mniej więcej raz na cztery przebiegi pod coverage. Zmierzone również na
commicie sprzed batcha (`40a6e6fa`): 2 porażki na 4 przebiegi — to defekt zastany, nie regresja
tego batcha. Sekcja `Remaining Risks` wcześniejszego wpisu wymieniała go wprost jako
„fixed-time sleep in the lease crash-recovery test is coverage-sensitive”.

Dwie niezależne przyczyny, obie usunięte:

1. Wygaszanie lease'a workera A przez `time.sleep(1.2)` przy TTL 1 s, gdzie `expires_at` jest
   stemplowane w innym procesie, a porównanie idzie przeciw `CURRENT_TIMESTAMP` SQLite obcinanemu
   do pełnych sekund. Zastąpione jawnym zapisem `resume_lease_expires_at` / `lease_expires_at` —
   tą samą deterministyczną techniką, której używa już
   `test_expired_resuming_lease_is_recovered_and_stale_worker_commit_is_audited`.
2. `OSA_RESUME_LEASE_SECONDS=1` ustawiał TTL **każdego** lease'a w procesach potomnych, w tym
   własnego lease'a odzyskującego workera B. Jego cykl acquire/execute/renew miał jedną sekundę
   i pod coverage ją przekraczał, co objawiało się jako 409 `Resume lease renewal rejected` —
   porażka o harnessie, nie o odzyskiwaniu. TTL podniesiony do 30 s.

Dłuższy TTL wzmacnia test: 30 s nie może upłynąć samo w czasie jego trwania, więc odzyskanie jest
przypisywalne wyłącznie wymuszonemu wygaszeniu, a nie lease'owi, który przypadkiem wygasł.
Zachowanie objęte testem jest niezmienione. Po naprawie: 15/15 przebiegów pod coverage, pełny
suite zielony dwa razy z rzędu przy 95.01%.

### Final Verdict tego batcha

`RUNTIME_V2_CORE = PARTIAL` (bez zmiany), `OSA_SKILL_SYSTEM = PARTIAL` (bez zmiany),
`BATCH_2_MIGRATION = MECHANICALLY_VERIFIED`, `SOTA_CLAIM = UNSUPPORTED`.

---

## Batch #3 addendum — native migration complete, 27/27 (2026-08-15)

Data: 2026-08-15
Base: `main@72b9c40e` (Batch #2 freeze)
Freeze artifact: `reports/native-runtime-v2-batch-3-freeze.json`
Verdict: **OSA_NATIVE_SKILL_SYSTEM_COMPLETE** dla warstwy skillsów;
`RUNTIME_V2_CORE` pozostaje **PARTIAL** z powodów wymienionych na końcu.

Ten addendum niczego nie unieważnia powyżej.

### Topologia

`TOTAL_SKILLS=27`, `NATIVE_EXECUTORS=27`, `LEGACY_DESCRIPTOR_SKILLS=0`.

Migrowano 16 pozostałych skillsów. Native oznacza dokładnie jedną z dwóch uczciwych postaci:

| tryb | liczba | znaczenie |
|---|---|---|
| `BOUNDED_NATIVE_ANALYSIS` | 24 | executor czyta realny stan i zwraca wynik odtwarzalny co do bajtu |
| `FAIL_CLOSED_MISSING_BACKING` | 3 | analiza gotowości realna, wykonanie zwraca `EXECUTOR_MISSING` |
| `REAL_EXECUTION` | 0 | **pusty z pomiaru** — żadna zdolność mutująca nie ma implementacji |

`REAL_EXECUTION=0` nie jest przeoczeniem. To wynik pomiaru: w `app/` nie istnieje żadna
implementacja `tests.run`, `repository.write`, `shell.run`, `database.migrate`, `deploy.preview`,
`deploy.production`, `metrics.read` ani `health.check`.

### Macierz backingu zdolności

`registry/capability_backing.v1.yaml` rozdziela deklarację od wykonalności. Zmierzone:
**4 BACKED** (`git.status`, `git.diff`, `evidence.append`, `rollback.execute`),
**8 UNBACKED**. Reguła egzekwowana mechanicznie: żaden natywny kontrakt nie może trzymać
narzędzia bez backingu w `allowed_tools`.

Reguła natychmiast wykryła zastany dryf: `testing.strategy` i `audit.anti-shortcut` deklarowały
`tests.run`, choć pierwszy tworzy plan testów, a drugi go audytuje — żaden nic nie uruchamia.
Deklaracja była fałszywa od momentu napisania; obie zawężono.

### Trzy defekty znalezione i naprawione w trakcie

Każdy wykryty przez test, nie przez inspekcję:

1. **`down_revision` regex przestrzeliwał** poza `down_revision = None` i łapał kolejny cytowany
   string w pliku, wymyślając rodzica rewizji dla każdej migracji korzeniowej.
2. **Wzorce ryzyka migracji były w składni SQL** (`create index`) i nie pasowały do żadnej realnej
   migracji Alembica (`op.create_index`) — każda realna migracja raportowałaby się jako bezpieczna.
3. **`model.reasoning-router` czytał `requirements` bez zadeklarowania go**, więc projection go nie
   przekazywał i każdy model wychodził `ELIGIBLE`. Dodano systemowy strażnik
   (`test_contract_declares_every_context_path_its_builder_reads`), który wykrywa całą tę klasę
   niedodeklarowania dla wszystkich skillsów.

### Bramy

pytest **PASS** (707), coverage **95.22%** przy progu 95%, `ruff check` / `ruff format --check` /
`mypy app` / `compileall` **PASS**, `validate-registry` **PASS** 27/27,
acceptance v2 **PASS 707/707** (run `da5c9c1d-d5b5-4a43-b9d6-4e4f8c361c47`),
clean-room ×2 **PASS** (14/14 kroków każdy), MCP **5/5**.

Pierwszy przebieg acceptance tego batcha dał **FAIL 8/715**, ponieważ osiem testcase'ów było
`skipped`, a harness traktuje skip jako nieudowodniony claim. Ta polityka jest słuszna — skip nie
jest dowodem — więc testy przebudowano tak, żeby nieodpowiednie kombinacje parametrów nie
powstawały, zamiast być pomijane w trakcie. Suite nie zawiera już żadnego `skip`.

### Audyt adwersarialny

`scripts/run_adversarial_skill_audit.py`: **27 skillsów, 249 prób, 0 findings**.
Sprawdzane kategorie: false PASS, artifact-only verification, self-awarded independent
verification, missing capability treated as success, non-deterministic replay, wrong repository
source, scope violation, unsupported tool backing, descriptor/runtime drift.

### Resolver

Cztery korpusy, 480 przypadków, porównane per-case wobec `main` sprzed migracji:

- `router_corpus_v2` (232) — **byte-identical**
- `router_development_v2` (70) — **byte-identical**
- `router_safety_development_v2` (130) — top-1 `0.9351 → 0.9481`, **jeden przypadek naprawiony**
- `router_generalization_v2` (48) — top-1 `0.7500 → 0.7188`, top-k `0.8750 → 0.8438`,
  **jeden przypadek zepsuty**

`abstention_quality`, `false_invocation_rate`, `invocation_recall`, `routing_determinism`
i `conflict_resolution_accuracy` są niezmienione na każdym korpusie — ruch dotyczy wyłącznie
kolejności rankingu, nie zachowań bezpieczeństwa.

Jeden mechanizm tłumaczy całość: `required_context` pełni podwójną rolę — jest allowlistą
projection dla executora **i** wejściem do kary za brakujący kontekst w resolverze. Skille, które
teraz deklarują stan misji, który realnie czytają, dostają tę karę na intencjach korpusowych
pozbawionych tego stanu. Ani resolver, ani żadne oczekiwanie korpusu nie zostało dostrojone, żeby
poprawić te liczby.

### Czego ten batch NIE zrobił i dlaczego

- **`HOST_ACTION_REQUIRED` — NIE ISTNIEJE.** W `app/`, `tests/` ani `docs/` nie ma takiego symbolu,
  stanu ani protokołu. Pętli host-action nie da się zwalidować, bo nie jest zaimplementowana.
- **Enforcement Claude — NIE ISTNIEJE.** Brak hooka, pliku settings, rejestracji MCP i warstwy
  przechwytującej. Zdanie „Claude nie może obejść OSA” nie jest tu jedynie niezweryfikowane —
  jest **fałszywe**, ponieważ nic nie implementuje tego ograniczenia.
- **Blind autonomous proof — NIE URUCHOMIONY.** Wymaga dwóch powyższych plus serwera MCP OSA
  zarejestrowanego w świeżej sesji hosta. `app/mcp_start.py` potrafi serwować 5 narzędzi, ale nic
  ich nie rejestruje w sesji i nie istnieje enforcement, więc wymagany przepływ nie mógłby
  zajść. Uruchomienie czegoś słabszego i nazwanie tego blind proofem byłoby dokładnie tym
  błędem, któremu to repozytorium ma zapobiegać.
- **Spent unseen holdout v4 — NIE URUCHOMIONY**, zgodnie z instrukcją.

### Final Verdict tego batcha

`SKILL_LAYER = OSA_NATIVE_SKILL_SYSTEM_COMPLETE` (27/27 native, 0 legacy),
`CAPABILITY_BACKING_MATRIX = PASS`, `ADVERSARIAL_AUDIT = PASS`,
`RUNTIME_V2_CORE = PARTIAL` (host integration `UNKNOWN`, enforcement nieobecny),
`SOTA_CLAIM = UNSUPPORTED`.
