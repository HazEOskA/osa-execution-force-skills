# OSA Skill Runtime v2 — Architecture Lock

Status: **LOCKED**  
Zakres: brakująca warstwa wykonawcza w `HazEOskA/osa-execution-force-skills`  
Baza: `main@82b04c44224b7d24c7001527e32677c399add22b`  
Kompatybilność: `/api/v1` pozostaje control plane'em dystrybucji; nowe wykonanie powstaje pod `/api/v2`.

## 1. Zweryfikowany stan wejściowy

- registry zawiera 27 skillsów i 12 narzędzi;
- wszystkie 27 manifestów ma wersję schematu `1.0`, pustą listę zależności, jedno wejście
  `repozytorium`, jedno wyjście `raport_walidacji` i identyczny zestaw testów kontraktowych;
- wszystkie 27 `SKILL.md` po usunięciu tytułu i opisu ma identyczne body;
- caller `/api/v1/missions` musi podać `skill_ids`;
- nie istnieje resolver natural-language, kompilator grafu wykonania ani centralna state machine;
- `POST /api/v1/rollbacks/execute` nie wykonuje operacji: konsumuje approval i ustawia rekord na
  `COMPLETED`;
- caller może przesłać `verification_status=VERIFIED`; API sprawdza obecność pól, ale nie authority
  weryfikatora;
- macierz 80 kontroli przypisuje status całej kategorii każdemu claimowi w kategorii, więc dziewięć
  wykonań pytest zasila 80 statusów.

Te fakty są traktowane jako DRIFT względem deklaracji o wykonawczym systemie skillsów. Nie negują
wartości obecnego control plane'u dystrybucji.

## 2. Granice warstw

1. `manifest.yaml` v1 pozostaje kontraktem paczki i dystrybucji: ID, SemVer, checksum, pliki,
   runtime instalacji, narzędzia i bazowe permission.
2. `contract.v2.yaml` jest opcjonalnym, rygorystycznym kontraktem zachowania i przejść.
3. Brak `contract.v2.yaml` oznacza `LEGACY_DESCRIPTOR`: skill może być wyszukany i zainstalowany,
   ale nie może być przedstawiony jako zweryfikowana integracja behavioral/runtime.
4. `SKILL.md` przekazuje metodologię człowiekowi/modelowi. Engine nie interpretuje Markdown jako
   jedynego kontraktu wykonania.
5. Engine wykonuje wyłącznie skillsy mające kontrakt v2 oraz zarejestrowany executor. Brak executora
   kończy się `BLOCKED`, nigdy pozorowanym sukcesem.

## 3. SkillContractV2

Kanoniczny model ma `extra=forbid` i następujące pola:

```text
schema_version: Literal["2.0"]
skill_id: SkillId
version: SemVer
contract_hash: SHA256 | AUTO
execution_mode: NATIVE | PROMPTED | EXTERNAL_ADAPTER | LEGACY_DESCRIPTOR
capabilities: non-empty list[CapabilityPath]
positive_triggers: non-empty list[TriggerRule]
negative_triggers: list[TriggerRule]
prerequisites: list[Prerequisite]
required_context: list[MissionContextPath]
inputs: list[TypedField]
outputs: non-empty list[TypedField]
allowed_tools: list[ToolId]
permission: GREEN | YELLOW | RED | BLACK
dependencies: list[SkillId]
conflicts: list[SkillId]
precedence: list[PrecedenceRule]
required_companion_skills: list[SkillId]
optional_companion_skills: list[SkillId]
invariants: non-empty list[AssertionRule]
stop_conditions: non-empty list[AssertionRule]
failure_modes: non-empty list[FailureMode]
evidence_requirements: non-empty list[EvidenceRequirement]
allowed_transitions: non-empty list[TransitionType]
completion_criteria: non-empty list[CompletionCriterion]
behavioral_eval_refs: list[RepositoryPath]
context_write_paths: list[MemoryPatchPath]
```

Reguły zgodności:

- `skill_id`, `version`, `allowed_tools` i `permission` muszą być zgodne z manifestem v1;
- każdy dependency, conflict, companion i cel precedence musi istnieć w registry;
- konflikt symetryczny jest normalizowany przez compiler;
- `BLACK` nigdy nie może zostać uruchomiony;
- `contract_hash` jest liczony po kanonicznym YAML z polem hash ustawionym na 64 zera;
- ścieżki context write spoza allowlisty Engine są odrzucane przy kompilacji.

`TriggerRule` ma `id`, `phrases`, opcjonalne `all_terms`, `any_terms`, `requested_operations`,
`environments` i `weight`. Trigger negatywny ma pierwszeństwo przed pozytywnym przy tym samym lub
większym weight.

## 4. MissionContext i kontrolowany MemoryPatch

Jedna typowana pamięć jest przekazywana przez cały workflow:

```text
mission_id, goal, original_intent
constraints, requirements, decisions, known_facts
repository, branch, commit_sha
current_skill, previous_skill, completed_skills, failed_skills
artifacts, evidence_refs
open_questions, blockers
permissions, approvals
budget, token_usage
next_candidates
trace_id, execution_id
```

Engine jest właścicielem pól tożsamości i stanu. Skill otrzymuje tylko projekcję wymienioną w
`required_context` plus pola techniczne niezbędne do korelacji.

Skill zwraca `MissionMemoryPatch`, a nie cały context. Dozwolone operacje v2:

- `add_constraints`, `add_requirements`, `add_decisions` — append z deduplikacją;
- `merge_known_facts` — dodanie nowego faktu lub powtórzenie tej samej wartości; zmiana istniejącej
  wartości jest konfliktem;
- `add_artifacts`, `add_evidence_refs`, `add_open_questions`, `add_blockers` — append;
- `resolve_questions`, `resolve_blockers` — usunięcie tylko istniejących identyfikatorów.

Skill nie może patchować: ID, celu, original intent, repo/branch/SHA, historii skillsów, permission,
approval, budżetu, token usage, trace ani execution ID. Te pola zmienia wyłącznie Engine.

Patch jest walidowany kolejno względem:

1. schematu `MissionMemoryPatch`;
2. globalnej allowlisty Engine;
3. `context_write_paths` skilla;
4. niezmienników MissionContext;
5. limitów rozmiaru i budżetu.

## 5. SkillResult

```text
status: PASS | PARTIAL | BLOCKED | FAILED
outputs: dict[str, JSONValue]
evidence: list[EvidenceSubmission]
evidence_promotions: list[EvidencePromotionRequest]
memory_patch: MissionMemoryPatch
transition_intent: TransitionIntent   # propozycja, nie decyzja
risks: list[Risk]
rollback_request: RollbackRequest | null
questions_for_user: list[Question]
token_usage: TokenUsageDelta
```

`PASS` nie oznacza zakończenia misji. Oznacza wyłącznie, że executor zwrócił wynik zgodny ze
schematem; dopiero EvidenceVerifier i completion criteria pozwalają zamknąć node.

`BLOCKED` bez pytania, brakującego approvalu albo identyfikowalnego blockera jest niepoprawnym
wynikiem kontraktowym.

`transition_intent` jest **propozycją**. Executor nie jest authority przejścia: jego deklaracja jest
walidowana względem `allowed_transitions` własnego kontraktu (deklaracja spoza kontraktu to
naruszenie protokołu i kończy misję), a następnie służy wyłącznie jako hint routingu przy wyborze
destination spośród gotowych node'ów. Finalny rodzaj przejścia wylicza `RuntimePolicyEngine`
(`app/runtime_v2/policy.py`).

## 6. TransitionContract

Obsługiwane typy:

`NEXT_SKILL`, `ASK_USER`, `REQUIRE_APPROVAL`, `HOST_ACTION_REQUIRED`, `DEBUG`, `ROLLBACK`, `RETRY`,
`REPLAN`, `COMPLETE`, `ABORT`.

Każda rozstrzygnięta transition zawiera:

```text
transition_id
kind
reason
source_skill
candidate_destinations
selected_destination
required_evidence
permission_impact
created_at
```

Skill deklaruje zamiar oraz ewentualną preferowaną capability, lecz nie ma prawa narzucić ani
rodzaju przejścia, ani następnego ID. TransitionResolver wybiera destination spośród gotowych
node'ów grafu, uwzględniając evidence, permission, precedence, conflicts i aktualny MissionContext.

### 6.1. RuntimePolicyEngine

`RuntimePolicyEngine.decide(PolicyInput) -> PolicyDecision` jest czystą, totalną funkcją stanu:
status zweryfikowanego wyniku, `allowed_transitions` kontraktu, oczekująca host action, zgłoszony
rollback, pytania, blockery, gotowość grafu, budżet retry i kryteria ukończenia. `PolicyInput`
celowo nie zawiera pola `transition_intent` — pole, którego tam nie ma, nie może wpłynąć na decyzję.

Własność, którą to daje: ten sam stan misji, te same dowody i ten sam kontrakt dają to samo
przejście niezależnie od modelu stojącego za executorem. Każda decyzja jest zapisywana w łańcuchu
zdarzeń jako `TRANSITION_DECIDED` z `proposed`, `decided`, `rule` i
`authority = RUNTIME_POLICY_ENGINE`.

`holds_mission` oznacza jedyny przypadek, w którym zablokowany skill nie daje runtime'owi żadnego
dozwolonego przejścia kontrolnego: misja zatrzymuje się na `BLOCKED`, zamiast być popchnięta
przejściem, którego nikt nie autoryzował.

## 7. Capability Tree

Kanoniczna hierarchia znajduje się w `registry/capabilities.v2.yaml`. Każdy aktywny skill v1 musi
być osiągalny co najmniej jedną ścieżką capability. Capability może wskazywać kilka skillsów, a skill
może realizować kilka capabilities. Hierarchia nie jest workflowem i nie koduje `next_skill`.

Compiler odrzuca:

- duplikat pełnej ścieżki capability;
- nieznany skill;
- nieosiągalny aktywny skill;
- cykl w strukturze drzewa;
- alias przypisany do sprzecznych capabilities bez jawnego disambiguation.

## 8. SkillResolver

Endpoint: `POST /api/v2/skills/resolve`.

Resolver jest deterministyczny i fail-closed. Ranking wykorzystuje:

1. exact phrase i trigger rules z kontraktu v2;
2. aliasy capability;
3. token overlap z ID, nazwą i opisem manifestu;
4. requested operation i environment;
5. negative triggers;
6. dostępność wymaganych context fields;
7. conflicts, dependencies, precedence i permission.

Wynik zawiera ranked candidates, surowy score, confidence, matched rules, capability paths,
starting skills, dependencies, conflicts, precedence, effective permission, `abstain` oraz
uzasadnienie. Brak wyniku powyżej progu albo nierozstrzygnięta bliska kolizja daje `ABSTAIN / UNKNOWN`.

Resolver nie używa losowości. Ten sam input, katalog i context muszą dać identyczny serializowany
ranking.

## 9. SkillGraphCompiler

Compiler buduje DAG z wybranych skillsów, dependencies i wymaganych companions. Krawędzie pochodzą
wyłącznie z:

- dependency (`dependency -> consumer`);
- precedence (`before -> after`);
- evidence gate (`producer -> verifier`);
- jawnego companion ordering.

Compiler wykrywa i zwraca osobne błędy dla: cycles, missing dependencies, conflicts, contradictory
permissions, unresolved prerequisites i impossible transitions. Permission gate nie jest pomijany:
node YELLOW/RED może wejść do grafu, ale Runtime zatrzyma go przed wykonaniem bez ważnego approvalu.

## 10. MissionRuntime

Centralna state machine ma stany:

`PLANNED`, `RESOLVING`, `READY`, `RUNNING_SKILL`, `VERIFYING`, `TRANSITIONING`,
`WAITING_FOR_USER`, `WAITING_FOR_APPROVAL`, `ROLLING_BACK`, `BLOCKED`, `FAILED`, `COMPLETED`.

Dozwolone zmiany stanu są zamkniętą tabelą w kodzie. Caller nie ustawia `current_skill`, nie przesuwa
kursora grafu i nie oznacza completion.

Przebieg node'a:

1. Runtime wybiera gotowy node zgodnie z DAG i transition.
2. Sprawdza permission oraz approval binding.
3. Projektuje wymagany subset MissionContext.
4. Executor zwraca SkillResult.
5. Engine waliduje schema i invariants.
6. EvidenceVerifier nadaje najwyższy poziom udowodniony przez materiał.
7. Engine waliduje i aplikuje memory patch.
8. Dopisuje hash-chain `ExecutionEvent`.
9. TransitionResolver wybiera kolejną krawędź albo stan oczekiwania.
10. CompletionVerifier sprawdza wszystkie kryteria grafu.

## 11. Evidence authority

Poziomy są monotoniczne:

1. `CLAIMED` — deklaracja executora/callera;
2. `ARTIFACT_PRESENT` — artefakt istnieje i ma zgodny hash;
3. `MECHANICALLY_VERIFIED` — Engine odtworzył exact check i postcondition;
4. `INDEPENDENTLY_VERIFIED` — inny zaufany verifier niż executor wykonał niezależną metodę.

Caller ani skill nie może nadać poziomu 4. Evidence zawiera co najmniej:

`evidence_id`, `execution_id`, `mission_id`, `skill_id`, `skill_version`, `contract_hash`,
`commit_sha`, `check_id`, `exact_assertion`, `artifact`, `artifact_sha256`, `command`, `cwd`,
`exit_code`, `verifier_identity`, `verification_method`, `authority`, `created_at`.

Promocja authority nie aktualizuje rekordu źródłowego. Engine dopisuje nowy rekord z nowym
`evidence_id`, `source_evidence_id`, zachowaną tożsamością executora źródłowego i odrębną tożsamością
verifiera. Skill może zażądać promocji tylko dla evidence własnej dependency i dopiero po PASS jego
własnych evidence gates.

Brak pola, którego wymaga wyższy poziom, obniża authority; nie jest automatycznie uzupełniany.
Hash kanonicznego outputu samodzielnie kończy się na `ARTIFACT_PRESENT`. Poziom mechaniczny wymaga
deterministycznego postcondition validatora zarejestrowanego dla exact `check_id`; executor-supplied
`command/cwd/exit_code` bez replay nie jest dowodem wykonania.

## 12. Completion semantics

Misja może przejść do `COMPLETED` wyłącznie gdy:

- wszystkie wymagane node'y są zakończone;
- nie ma nierozwiązanych pytań ani blockerów;
- każde completion criterion ma osobny `check_id` i evidence na wymaganym authority;
- graph nie ma niewykonanych bram permission/evidence;
- transition `COMPLETE` jest dozwolona przez ostatni kontrakt.

Claim skilla, zielony exit code kategorii albo obecność pliku nie wystarcza.

## 13. Immutable execution events

Każde zdarzenie zawiera `sequence`, poprzedni hash i własny SHA-256 po kanonicznym payloadzie.
Eventy są append-only na poziomie ORM i migracji. Snapshot MissionContext może być aktualizowany, ale
nie zastępuje ledgeru zdarzeń.

## 14. Rollback truth

Endpoint nie może ustawić `COMPLETED` po samym zużyciu approvalu. Typed rollback executor musi:

1. rozpoznać wspierany typ i ustrukturyzowany target;
2. sprawdzić binding approvalu i precondition;
3. wykonać konkretną operację przez zarejestrowany adapter;
4. sprawdzić postcondition niezależną metodą;
5. zapisać evidence;
6. dopiero wtedy ustawić `COMPLETED`.

Brak executora lub nieweryfikowalny target daje `BLOCKED_UNSUPPORTED`; approval nie jest traktowany
jako dowód operacji.

Wewnętrzny adapter zwraca typowany `RollbackExecutionReceipt`, nie `bool`. Receipt z sukcesem musi
zawierać exact command/cwd/exit code, artefakt z SHA-256, exact postcondition, metodę oraz tożsamość
verifiera inną niż executor. Dopiero Engine zapisuje `INDEPENDENTLY_VERIFIED`; niepełny receipt daje
`FAILED` i nigdy `COMPLETED`.

## 15. Runtime adapter truth

Adapter kopiujący paczkę do katalogu jest `FILESYSTEM_PACKAGE_INSTALLATION`. Status
`VERIFIED_BEHAVIORAL_INTEGRATION` wymaga osobnego testu, który potwierdza intent injection, wykonanie,
transition, tool policy i evidence w danym runtime. Do czasu takiego testu Codex, Claude Code,
Cursor, OSA Runtime i CLI nie są deklarowane jako behavioral-compatible.

## 16. Acceptance i behavioral eval

Każdy acceptance claim ma własne `check_id`, exact assertion, exact execution, artifact, commit SHA i
status. Jedno wykonanie może być współdzielonym prerequisitem, ale nie może automatycznie nadawać
PASS wielu różnym assertions.

Behavioral harness wykonuje warianty A/B/C/D przez ten sam interfejs runnera i zapisuje raw
trajectory, prompts, selected skills, transitions, tool calls, diffs, files, test results, evidence,
token usage, latency i final claims. Deterministic checks mają pierwszeństwo. LLM judge nie może
oceniać kryterium, które da się rozstrzygnąć mechanicznie.

## 17. Pierwszy vertical slice

Pierwszym NATIVE behavioral contract jest `testing.strategy`. Wymaganym companionem jest
`audit.anti-shortcut`, który niezależnie sprawdza kompletność strategii. Proof musi pokazać:

`natural language -> resolver -> testing.strategy -> memory patch -> audit.anti-shortcut -> evidence
-> completion`.

Brak wymagań lub kryteriów akceptacji ma prowadzić do `ASK_USER`. Skill wymagający YELLOW/RED ma
prowadzić do `WAITING_FOR_APPROVAL`. Awaria executora ma przejść przez dozwolone DEBUG/RETRY/ROLLBACK,
a nie zostać zamaskowana.

## 18. Migration lock

- nie ma big-bang rewrite;
- 25 niemigrowanych skillsów pozostaje dystrybuowalne przez v1 i jawnie oznaczone
  `LEGACY_DESCRIPTOR`;
- v2 contracts są dodawane pojedynczo wraz z behavioral evalem;
- nowe tabele mają osobną forward-only migrację;
- istniejące endpointy v1 nie są usuwane;
- stara semantyka, której nie można utrzymać uczciwie (fałszywe `COMPLETED` rollbacku), zostaje
  zdeprecjonowana i zmieniona fail-closed z dokumentowanym DRIFT.

## 19. Warunek zmiany locka

Zmiana któregokolwiek z powyższych kontraktów wymaga osobnej decyzji architektonicznej, testu
kompatybilności i wpisu DRIFT. Implementacja nie może rozszerzać authority executora ani osłabiać
completion/evidence tylko po to, aby test przeszedł.

## 20. Final Touch addendum — durable resume

`POST /api/v2/missions/{mission_id}/resume` jest jedyną ścieżką wznowienia trwałego snapshotu.
Endpoint nie implementuje osobnej state machine: po atomowym storage claimie przekazuje odtworzony
`MissionRunResult` z całym event/evidence ledgerem z powrotem do `MissionRuntime`.

Każdy snapshot ma monotoniczne `mission_version`. Resume wymaga równocześnie:

- dokładnego `expected_mission_version`;
- dokładnego `expected_execution_id`;
- poprawnego stanu `WAITING_FOR_USER` albo `WAITING_FOR_APPROVAL` zgodnego z rodzajem inputu;
- unikalnego dla misji `idempotency_key` i kanonicznego request hash;
- odpowiedzi związanej z istniejącym `question_id` albo engine-verified approvalu związanego z
  oczekującym skillem, permission, operation hash i actor identity.

Storage wykonuje warunkowy claim `WAITING_* -> RESUMING` oraz zwiększa wersję w jednej transakcji.
Tylko zwycięzca claimu może wejść do executora. Identyczne powtórzenie ukończonego requestu zwraca
zapisany rezultat bez ponownego wykonania; ten sam klucz z innym payloadem, stara wersja, stare
execution ID, inny waiting state albo terminalna misja są odrzucane.

Gwarancja na poziomie trwałej misji to **at-most-one accepted resume transition plus idempotent
response replay**. Nie jest to ogólne exactly-once dla zewnętrznych side effects. Crash po claimie,
a przed utrwaleniem rezultatu pozostawia jawny stan `RESUMING` wymagający recovery; Engine nie może
bez dowodu powtórzyć potencjalnie rozpoczętego efektu.

Odpowiedź użytkownika jest zapisywana jako `ARTIFACT_PRESENT`; approval po kryptograficznym bindingu
i jednokrotnym zużyciu jako `MECHANICALLY_VERIFIED`. Żaden z tych inputów nie otrzymuje samoczynnie
`INDEPENDENTLY_VERIFIED`. Nowe eventy kontynuują poprzedni `sequence`, `previous_hash` i execution ID.

## 21. Final Touch addendum — trzeci native skill

Jedynym skillem migrowanym w tym pass jest istniejący `git.source-of-truth`. Jest najsilniejszym
testem generalizacji, ponieważ różni się od generatora strategii i audytora: ma permission `YELLOW`,
wykonuje rzeczywiste read-only komendy Git w zablokowanym katalogu i zwraca obserwowalny snapshot
top-level/branch/HEAD/status/origin. Built-in verifier wykonuje osobny replay tych samych odczytów i
porównuje pełny snapshot; generyczny obiekt sukcesu nie spełnia postcondition.

Skill nie modyfikuje repozytorium, nie wykonuje checkout/reset/fetch/pull/commit/push i nie promuje
własnego evidence do poziomu independent. Brak ścieżki, brak repo Git albo rozbieżność replay daje
`BLOCKED`/`FAILED`, nigdy PASS.

## 22. Hardening Pass #1 addendum — RESUMING lease authority

`RESUMING` jest nadal stanem tej samej maszyny `MissionRuntime`, ale jego storage ownership jest
czasowe i jawnie typowane. Rekord misji przechowuje aktywny `resume_request_id`, losowy `lease_id`,
`lease_owner`, monotoniczny `lease_generation`, czas acquisition/heartbeat/expiry oraz niezmieniony
`execution_id`. Czas autorytatywny pochodzi z bazy danych. `mission_version` zwiększa się dokładnie
raz przy zaakceptowanym przejściu `WAITING_* -> RESUMING`; recovery zmienia generację lease, a nie
udaje drugiego przejścia misji.

Acquire, consumed approval, input evidence i `RESUME_LEASE_ACQUIRED` są zatwierdzane w jednej
transakcji. Recovery wymaga tego samego idempotency key i identycznego request hash, uprawnionego
actor identity, tej samej misji/execution/version oraz wygasłego lease. CAS obejmuje request ID,
lease ID, owner i generation. Zwycięzca zapisuje `RESUME_LEASE_EXPIRED` i
`RESUME_RECOVERY_CLAIMED`; aktywny lease nie może zostać przejęty. Renewal zachowuje generation i
jest dozwolony tylko aktualnemu, niewygasłemu właścicielowi.

Commit rezultatu jest osobnym CAS na pełnej tożsamości lease i wymaga niewygasłego terminu. Stary
worker nie może zapisać transitions, events ani evidence; odrzucenie jest append-only eventem
`RESUME_STALE_WORKER_REJECTED`. Operacyjne eventy `RESUME_LEASE_RENEWED`,
`RESUME_LEASE_EXPIRED`, `RESUME_RECOVERY_CLAIMED`, `RESUME_STALE_WORKER_REJECTED` i
`MISSION_RESUME_CLAIMED` są zamkniętym zbiorem audytowych self-loopów: nie zmieniają stanu, ale
muszą kontynuować ten sam sequence/hash chain. Inne self-loopy pozostają zabronione.

Gwarancja pozostaje dokładnie
`AT_MOST_ONE_ACCEPTED_TRANSITION_WITH_IDEMPOTENT_RESPONSE_REPLAY`. Lease nie zapewnia exactly-once
dla zewnętrznych efektów rozpoczętych przed crashem. Executor/adaptor musi projektować własną
idempotencję efektów; stale worker rejection chroni wyłącznie autorytatywny commit misji.

## 23. Hardening Pass #1 addendum — resolver ontology i routing action

Capability tree pozostaje hierarchią wyboru, a `registry/resolver_profiles.v2.yaml` jest
deterministycznym metadata contractem routingu, nie nowym skillem ani modelem. Każdy katalogowy skill
ma outcome phrases i negative phrases; katalog bez pełnego pokrycia jest odrzucany. Resolver używa
ważonych contract triggers, capability aliases, outcome token specificity, lexical collision
penalties, unsupported-domain exclusions i jawnych clarification rules.

Wynik rozróżnia `INVOKE`, `ASK_USER` oraz `ABSTAIN`. `ASK_USER` oznacza rozpoznany obszar z
nierozstrzygniętym celem, targetem albo konfliktem; `ABSTAIN` oznacza unsupported domain, negatywną
aktywację lub brak wystarczającego sygnału. Kandydaci o zerowym score nie są dodawani do top-k.
Kilka niezależnych, silnych outcome signals może utworzyć multi-capability selection, po czym nadal
obowiązują contract conflicts i graph compiler. Resolver jest mierzony osobno na synthetic
regression, jawnym development corpus oraz jednokrotnym frozen holdout; wyników nie wolno scalać.

## 22. Final Touch addendum — typed filesystem rollback

Runtime może podłączyć istniejący `RuntimeAdapter.przywroc` wyłącznie dla jawnego typu
`FILESYSTEM_SKILL_RESTORE`. Request wiąże rollback ID, idempotency key, runtime, skill ID,
kontrolowany backup, katalog skillsów i oczekiwany fingerprint pre-state. Receipt zawiera target
identity, pre-state, operację, post-state i niezależny replay checksumu.
Jeżeli adapter rzuci wyjątek po zmianie stanu, porównanie pre/post oznacza receipt jako
`partial_failure`; taki wynik nigdy nie przechodzi do `ROLLBACK_COMPLETED_VERIFIED`.

To jest realny rollback instalacji paczki na filesystemie, ale nie jest dowodem rollbacku aplikacji,
bazy, konfiguracji ani ruchu produkcyjnego. Te typy pozostają `ROLLBACK_EXECUTION=UNKNOWN` i są
odrzucane fail-closed. Testy destrukcyjne mogą działać wyłącznie na disposable `tmp_path`.
