<div align="center">

<img src="assets/osa-skill-md.png" alt="OSA Execution Force" width="340">

<h1>OSA Execution Force</h1>

<p><strong>Execution governance for AI agents.</strong></p>

<p><em>Agents don't get to claim DONE. They have to prove it.</em></p>

<p>
  <img alt="native skills 27/27" src="https://img.shields.io/badge/native%20skills-27%2F27-FFC400?style=flat-square&labelColor=101014">
  <img alt="coverage 100%" src="https://img.shields.io/badge/coverage-100%25-FFC400?style=flat-square&labelColor=101014">
  <img alt="python tests 1426 PASS" src="https://img.shields.io/badge/python%20tests-1426%20PASS-FFC400?style=flat-square&labelColor=101014">
  <img alt="acceptance 1423/1423" src="https://img.shields.io/badge/acceptance-1423%2F1423%20PASS-FFC400?style=flat-square&labelColor=101014">
  <img alt="NPX tests 8/8" src="https://img.shields.io/badge/NPX%20tests-8%2F8%20PASS-FFC400?style=flat-square&labelColor=101014">
  <img alt="skipped 0" src="https://img.shields.io/badge/skipped-0-FFC400?style=flat-square&labelColor=101014">
  <img alt="python 3.12+" src="https://img.shields.io/badge/python-3.12%2B-FFC400?style=flat-square&labelColor=101014">
</p>

<p>
  <img alt="MCP tools 5/5" src="https://img.shields.io/badge/MCP%20tools-5%2F5-8B5CF6?style=flat-square&labelColor=101014">
  <img alt="NPX hosts 5" src="https://img.shields.io/badge/NPX%20hosts-5-8B5CF6?style=flat-square&labelColor=101014">
  <img alt="router eval 232/232" src="https://img.shields.io/badge/router%20eval-232%2F232-8B5CF6?style=flat-square&labelColor=101014">
  <img alt="runtime deterministic" src="https://img.shields.io/badge/runtime-deterministic-8B5CF6?style=flat-square&labelColor=101014">
  <img alt="verification mechanical" src="https://img.shields.io/badge/verification-mechanical-8B5CF6?style=flat-square&labelColor=101014">
  <img alt="policy fail-closed" src="https://img.shields.io/badge/policy-fail--closed-8B5CF6?style=flat-square&labelColor=101014">
  <img alt="license proprietary" src="https://img.shields.io/badge/license-proprietary-55555F?style=flat-square&labelColor=101014">
</p>

</div>

---

**OSA is not another chatbot, prompt pack, or agent wrapper.**

It is the execution-governance layer between:

`human intent` → `AI reasoning` → `tools` → `execution` → `evidence` → `verification`

<div align="center">

<h3><code>CLAIM != PROOF</code></h3>
<h3><code>NO EVIDENCE != PASS</code></h3>

</div>

---

## ⚡ Flow

```mermaid
flowchart LR
  I([Intent]) --> R[Resolver]
  R --> M[Mission]
  M --> P[Runtime Policy]
  P --> E[Execution]
  E --> EV[Evidence]
  EV --> V[Mechanical Verification]
  V --> D([DONE])
  V --> RT([RETRY])
  V --> B([BLOCK])
  V --> H([HOST ACTION])
```

## 🛡️ Why OSA?

- 🧠 Agents can execute. Execution is not proof.
- 🪪 A host claim starts as `CLAIMED` and cannot promote itself.
- 🧪 OSA independently verifies the real Git diff and the real test run.
- ⚡ The runtime owns mission state and the final transition authority.
- 🔒 Out-of-scope, stale, replayed and unsupported actions fail closed.
- ✅ Completion requires evidence.

## 🧪 Evidence model

```text
CLAIMED
   ↓
ARTIFACT_PRESENT
   ↓
MECHANICALLY_VERIFIED
   ↓
INDEPENDENTLY_VERIFIED
```

A model saying "tests passed" is not evidence that tests passed.

## ✅ Current proof

| Check | Result | Artefakt |
| --- | --- | --- |
| Native executors | `27/27` | [`native-runtime-v2-batch-3-freeze.json`](reports/native-runtime-v2-batch-3-freeze.json) |
| Legacy descriptors | `0` | [`registry/skills.registry.yaml`](registry/skills.registry.yaml) |
| MCP tools | `5/5` | [`mcp-fresh-bootstrap.json`](reports/mcp-fresh-bootstrap.json) |
| Coverage | `100.00%` | `pytest --cov=app --cov-fail-under=100` |
| Python tests | `1426 PASS` | `1423` core/runtime + `3` acceptance testcases |
| Skips | `0` | `pytest -q` na HEAD |
| Acceptance v2 (zapisany artefakt) | `1423 PASS · 0 failures · 0 skipped` | [`acceptance-v2.junit.xml`](reports/acceptance-v2.junit.xml) |
| Router eval v2 | `232/232 · top1 1.0 · top-k 1.0 · false invocation 0.0` | `scripts/evaluate_router_v2.py` |
| NPX connector tests | `8/8 PASS` | `.github/workflows/npx-connector.yml` |
| NPX host config surfaces | `5` | Claude · Cursor · Gemini · Codex · OpenCode |
| Closed-loop host execution | `PASS` | [`osa-closed-loop-live-mcp.json`](reports/osa-closed-loop-live-mcp.json) |
| Mechanical Git verification | `PASS` | [`osa-closed-loop-live-mcp.json`](reports/osa-closed-loop-live-mcp.json) |
| Real `tests.run` verification | `PASS` | [`capability_backing.v1.yaml`](registry/capability_backing.v1.yaml) · [`osa-closed-loop-live-mcp.json`](reports/osa-closed-loop-live-mcp.json) |
| Clean-room | `PASS ×2` | [`clean-room-holdout-v3-1.json`](reports/clean-room-holdout-v3-1.json) · [`-2`](reports/clean-room-holdout-v3-2.json) |
| Recovery | `PASS ×2` | [`clean-room-resolver-recovery-1.json`](reports/clean-room-resolver-recovery-1.json) · [`-2`](reports/clean-room-resolver-recovery-2.json) |

Osobno, bez upiększania: `CLAUDE_CANNOT_BYPASS_OSA` i `CLAUDE_AUTONOMOUS_OSA_USAGE` są
`BEHAVIORALLY_VERIFIED`, ale **blind autonomous proof pozostaje `INCONCLUSIVE`** — pełna pętla
nigdy nie została przejechana end-to-end w sesji blind. `SOTA_CLAIM` pozostaje `UNSUPPORTED`.
Dowód: [`blind-autonomous-proof.json`](reports/blind-autonomous-proof.json).

## ⚡ Quick start — podłącz OSA do swojego agenta

**Wymagania:** Node.js `20+`, dostęp do OSA RuntimeV2 oraz klucz `OSA_ACTIONS_API_KEY`.

### PowerShell

```powershell
$env:OSA_ACTIONS_API_KEY = "<YOUR_OSA_KEY>"
npx @osatech/osa connect --client opencode --url https://YOUR-RUNTIME/mcp --token-env OSA_ACTIONS_API_KEY
npx @osatech/osa status
```

### macOS / Linux / bash

```bash
export OSA_ACTIONS_API_KEY="<YOUR_OSA_KEY>"
npx @osatech/osa connect --client opencode --url https://YOUR-RUNTIME/mcp --token-env OSA_ACTIONS_API_KEY
npx @osatech/osa status
```

Zmień `opencode` na `claude`, `cursor`, `gemini` albo `codex`, jeśli używasz innego hosta. Możesz też użyć `--client all`.

> `npx @osatech/osa` wymaga publicznie opublikowanej paczki `@osatech/osa` w npm. Sam connector i packed-NPX path są zweryfikowane w CI; status publicznego npm release należy traktować osobno od stanu kodu repozytorium.

## 🧰 Local Runtime Development

Jeśli rozwijasz sam RuntimeV2 lokalnie:

```bash
git clone https://github.com/HazEOskA/osa-execution-force-skills.git
cd osa-execution-force-skills
python3.12 -m venv .venv && .venv/bin/python -m pip install -e ".[dev]"
cp .env.example .env && .venv/bin/python -m alembic upgrade head
.venv/bin/python -m app.start          # panel: http://127.0.0.1:8643/panel
```

Pełne komendy dla PowerShell, cała walidacja i instalator są niżej:
[Uruchomienie na Windows](#uruchomienie-na-windows) · [Walidacja](#walidacja) · [Instalator](#instalator).

## ⚡ NPX Universal Connect v0.1

NPX jest cienkim connector CLI. Nie zawiera drugiego routera, registry ani executora — podpina hosta do jednego OSA RuntimeV2.

```bash
npx @osatech/osa connect --client opencode --url https://YOUR-RUNTIME/mcp --token-env OSA_ACTIONS_API_KEY
npx @osatech/osa status
npx @osatech/osa doctor
npx @osatech/osa disconnect --client opencode
```

Obsługiwane powierzchnie konfiguracji: `Claude`, `Cursor`, `Gemini`, `Codex`, `OpenCode`.
Connector zachowuje istniejącą konfigurację, zapisuje atomowo, tworzy `.osa.bak` przed zmianą i usuwa przy disconnect wyłącznie wpis OSA.

**Ważne:** konfiguracja hosta to nie behavioral proof. Connector raportuje konfigurację osobno od faktycznego wykonania MCP przez hosta.

## 🔌 MCP control plane

```text
osa_resolve_skill
osa_run_mission
osa_get_mission
osa_resume_mission
osa_runtime_info
```

Small surface. One runtime authority.

---

Kanoniczna platforma skillsów OsaTechGPT: hierarchiczny Runtime v2, backend FastAPI, registry, przenośne pakiety, instalator, evidence ledger, scorecard i panel operatora. To repozytorium — nie snapshot deploymentu — jest jedynym źródłem prawdy.

## Potwierdzone możliwości

- ścisły compiler YAML używający `yaml.safe_load`;
- 27 wersjonowanych pakietów z `SKILL.md`, manifestem i SHA-256;
- odrzucanie duplikatów, nieznanych narzędzi, zależności i cykli;
- deterministyczny indeks registry oraz deterministyczne pakiety ZIP;
- natural-language resolver z rankingiem, uzasadnieniem i `ABSTAIN`;
- logiczne capability tree obejmujące wszystkie 27 skillsów;
- kompilator DAG sprawdzający zależności, precedence, konflikty, permission i cykle;
- centralna state machine misji z kontrolowanym `MissionContext` i `memory_patch`;
- wykonywalny pionowy przepływ `testing.strategy → audit.anti-shortcut`;
- evidence v2 z rozdzieleniem `CLAIMED`, `ARTIFACT_PRESENT`, `MECHANICALLY_VERIFIED` i `INDEPENDENTLY_VERIFIED`;
- rozstrzyganie uprawnień `GREEN / YELLOW / RED / BLACK`;
- `BLACK` jako twarda odmowa;
- Bearer API key z porównaniem w stałym czasie;
- approval HMAC związany z akcją, środowiskiem, SHA commita, hashem operacji, aktorem i czasem ważności;
- odrzucanie replay approval;
- append-only Evidence w API, ORM i migracji;
- scorecard zwiększany wyłącznie przez dowody `VERIFIED + PASS`;
- fail-closed autoryzacja planu rollbacku bez fałszywego claimu wykonania;
- backend dystrybucji, checksumy, download, plan instalacji i aktualizacje;
- instalator `osa-skills`, lockfile, cache offline i pięć adapterów instalacji filesystem;
- NPX Universal Connect v0.1 z pięcioma powierzchniami hostów: Claude, Cursor, Gemini, Codex i OpenCode;
- polski panel operatora pod `/panel`;
- bezpieczne nagłówki, jawny CORS, rate limiting, correlation ID i limity requestu;
- Alembic dla SQLite development i PostgreSQL production;
- acceptance v2: `1398 PASS`, `0 failures`, `0 skipped`, odrębny rekord JUnit i artefakt dla każdego testcase;
- router eval v2: `232/232`, determinism `1.0`, false invocation rate `0.0`;
- Docker i GitHub Actions CI z buildem, skanem, migracją i smoke.

## Old-school architecture view

```text
                            o                     o
                             \                   /
                              \                 /
                               \               /
                           ┌───────────────────────┐
                  \\\\\\   │  █████████▄█████████  │   //////
                \\\\\\\\   │  ▀▀▀▀▀▀▀▀▀ ▀▀▀▀▀▀▀▀▀  │   ////////
                  \\\\\\   │     \___________/     │   //////
                           └───────────┬───────────┘
                                       │
            ┌──────────────────────────┴─────────────────────────┐
   _____    │  ┌─ NL INTENT       jedno zdanie po polsku         │    _____
  /█████\   │  │                                                 │   /█████\
 |███████|──┤  ├─ RESOLVER        rank · uzasadnienie · ABSTAIN  ├──|███████|
  \█████/   │  │                                                 │   \█████/
   `---'    │  ├─ DAG COMPILER    deps · precedence · conflicts  │    `---'
            │  │                                                 │
            │  ├─ STATE MACHINE   MissionContext · memory_patch  │
            │  │                                                 │
            │  ├─ PERMISSION      GREEN YELLOW RED · BLACK=STOP  │
            │  │                                                 │
            │  ├─ EVIDENCE        hash-chain · append-only       │
            │  │                                                 │
            │  └─ SCORECARD       tylko VERIFIED + PASS          │
            └──────────────────────────┬─────────────────────────┘
               ╭───────────────────────┴──────────────────────╮
               │ ══ registry · 27 skills · policies · tools   │
               │ ══ FastAPI /api/v1 · /api/v2 · panel PL      │
               │ ══ osa-skills CLI · lockfile · 5 adapterow   │
               │ ══ NPX connect · 5 host config surfaces      │
               ╰──────────────────────────────────────────────╯
                            │  │               │  │
                           ╘════╛             ╘════╛
                 ════════════ OSA EXECUTION FORCE ════════════
```

Klata to ścieżka wykonania: intent wchodzi górą, scorecard wychodzi dołem, a `BLACK`
zatrzymuje przepływ na bramce uprawnień. Paski odwłoka to warstwy trwałe: registry,
API z panelem i instalator. Szczegóły: [`docs/ARCHITEKTURA.md`](docs/ARCHITEKTURA.md).

## Mapa repozytorium

```text
app/main.py                 API FastAPI, modele danych, evidence, scorecard i rollback
app/runtime_v2/             resolver, kontrakty, DAG, state machine, evidence i eval harness
app/mcp_server.py           control plane MCP: pięć narzędzi i jedna authority runtime'u
app/registry_compiler.py    manifesty, zależności, checksumy i pakowanie
app/distribution.py         katalog, plan instalacji i aktualizacje
app/installer.py            CLI osa-skills, lockfile, cache i instalacja atomowa
app/adapters.py             adaptery Codex, Claude Code, Cursor, OSA Runtime i CLI
app/web/                    polski panel operatora korzystający z prawdziwego API
connectors/osa-npx/         cienki NPX connector: connect/status/doctor/disconnect
skills/                     27 przenośnych pakietów
registry/                   kanoniczne kontrakty skillsów, narzędzi i capability tree
policies/                   polityka autonomii i approval
migrations/                 forward-only źródła migracji
scripts/                    generatory macierzy i zweryfikowanego scorecardu
reports/                    raporty oraz stdout procedur dowodowych
tests/                      testy v1, kontraktów v2, routera, grafu, runtime i migracji
.github/workflows/ci.yml    pełne bramy jakości, obraz, scan, smoke i raporty
```

## Uruchomienie na Windows

```powershell
Set-Location D:\OsaTechGPT\repos\osa-execution-force-skills
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
Copy-Item .env.example .env
.\.venv\Scripts\python.exe -m alembic upgrade head
.\.venv\Scripts\python.exe -m app.start
```

Panel: `http://127.0.0.1:8643/panel`  
OpenAPI: `http://127.0.0.1:8643/openapi.json`

## Walidacja

```powershell
.\.venv\Scripts\python.exe -m app.cli validate-registry
.\.venv\Scripts\python.exe -m compileall -q app tests
.\.venv\Scripts\python.exe -m ruff check .
.\.venv\Scripts\python.exe -m ruff format --check .
.\.venv\Scripts\python.exe -m mypy app
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe -m pytest --cov=app --cov-report=term-missing --cov-fail-under=100
.\.venv\Scripts\python.exe scripts/run_acceptance.py
npm run test:npx
npm pack --dry-run
```

## Instalator

```powershell
$env:OSA_SKILLS_API_KEY = "<sekret>"
osa-skills lista
osa-skills --runtime codex zainstaluj backend.platform-engineering
osa-skills --runtime codex sprawdz backend.platform-engineering
```

CLI komunikuje się po polsku. Instalator nie przyjmuje sekretu jako argumentu, nie wykonuje skryptów z pakietu i nie nadpisuje ręcznych zmian bez jawnej zgody.

## Kontrakt deploymentu

Kontener sprawdza registry podczas buildu, wykonuje migrację i dopiero potem startuje FastAPI. Produkcja wymaga PostgreSQL oraz prawdziwych wartości `OSA_ACTIONS_API_KEY`, `OSA_APPROVAL_SIGNING_SECRET`, `OSA_DATABASE_URL` i `OSA_CORS_ORIGINS`. Plik `.env` nie jest commitowany.

Historyczna macierz `80/80` została unieważniona, ponieważ rozdzielała dziewięć exit code’ów kategorii na 80 claimów. `scripts/run_acceptance.py` tworzy teraz `reports/acceptance-v2.json`: każdy claim jest wynikiem konkretnego testcase JUnit i ma własny artefakt, exact execution oraz commit SHA. Lokalny scorecard v1 pozostaje osobnym, legacy mechanizmem 75/80; nie jest dowodem authority v2.

Adaptery Codex, Claude Code, Cursor, OSA Runtime i CLI potwierdzają wyłącznie `FILESYSTEM_PACKAGE_INSTALLATION`. Nie deklarują `VERIFIED_BEHAVIORAL_INTEGRATION`, dopóki nie istnieje wykonany test integracyjny konkretnego host runtime’u. NPX connector jest osobną warstwą bootstrap/config: potwierdza poprawny zapis konfiguracji dla Claude, Cursor, Gemini, Codex i OpenCode, ale również nie promuje samej konfiguracji do behavioral proof. Osobną, węższą sprawą jest control plane MCP: dla Claude Code jako hosta MCP istnieje wykonany dowód closed loop (`reports/osa-closed-loop-live-mcp.json`) i behavioral dowód odporności na bypass (`reports/blind-autonomous-proof.json`); nie rozciąga się on automatycznie na pozostałe hosty.

Pełne kontrakty operacyjne znajdują się w `docs/`, w szczególności w `DEPLOYMENT.md`, `EVIDENCE_LEDGER.md`, `RECOVERY.md` i `THREAT_MODEL.md`.

Świeży raport Runtime v2: `reports/RUNTIME_V2_VALIDATION.md`; strukturalne wyniki znajdują się w
`reports/runtime-v2-validation.json`.

## Stan migracji Runtime v2

**27 z 27 skillsów ma `execution_mode: NATIVE`. Nie ma już żadnego `LEGACY_DESCRIPTOR`.**
Każdy skill ma zarejestrowany executor, deterministyczny postcondition i behavioral testy;
suite pilnuje zarówno listy native, jak i tego, że dla każdego kontraktu istnieje executor.

Native oznacza tu jedną z dwóch uczciwych postaci wykonania:

- **BOUNDED_NATIVE_ANALYSIS** (24 skille) — executor czyta realny stan repozytorium, runtime'u
  albo `MissionContext`, zwraca typowany wynik i pozwala Engine odtworzyć go niezależnie,
  porównując co do bajtu.
- **FAIL_CLOSED_MISSING_BACKING** (3 skille: `agents.sandbox-execution`, `release.preview`,
  `release.production`) — analiza gotowości jest realna, ale samo wykonanie zwraca jawne
  `EXECUTOR_MISSING`, ponieważ zdolność nie istnieje w tym repozytorium.

Native **nie** oznacza, że skill potrafi wykonać dowolną operację ze swojej domeny.

## Macierz backingu zdolności

`registry/capability_backing.v1.yaml` rozdziela dwa fakty, które łatwo pomylić: że narzędzie jest
*zadeklarowane* w katalogu, i że jest *wykonalne* w tym repozytorium.

Zmierzony stan: **7 z 14 narzędzi ma implementację** (`git.status`, `git.diff`,
`evidence.append`, `rollback.execute`, `tests.run`, `repository.clone_public`,
`repository.patch_apply`). Pozostałe siedem — `repository.write`, `shell.run`,
`database.migrate`, `deploy.preview`, `deploy.production`, `metrics.read`, `health.check` —
nie ma żadnej implementacji.

`repository.clone_public` i `repository.patch_apply` są **celowo wąskie**, a szerokie
`repository.write` i `shell.run` pozostają `UNBACKED`. Klon obsługuje wyłącznie publiczne adresy
GitHub po HTTPS, z wyłączonymi credential helperami i sanityzowanym środowiskiem. Patch przyjmuje
wyłącznie unified text do 1 MB przy jawnie niepustym `allowed_scope` i odrzuca traversal, `.git`,
zmiany nazw, patche binarne, symlinki i submoduły; przed zapisem wykonuje realny `git apply
--check`, a po zapisie **niezależnie odtwarza** listę zmienionych plików. Wynik wraca jako
`HostActionResult` o autorytecie `CLAIMED` — Runtime v2 nadal musi go zweryfikować sam.

`tests.run` jest backowane realnym, sandboksowanym wykonaniem: argv-only z allowlistą plików
wykonywalnych, `shell=False`, odrzucenie metaznaków shella przed spawnem procesu, `cwd` zamknięte
w rozwiązanym top-levelu Gita, jawny timeout, ograniczony stdout/stderr i sanityzowane środowisko.
Runtime v2 sam uruchamia suite i weryfikuje exit code; deklaracja hosta „testy przeszły” nie ma
własnej authority.

Reguła jest egzekwowana mechanicznie: **żaden natywny kontrakt nie może deklarować narzędzia
bez backingu** w `allowed_tools`. Skill może planować wokół brakującej zdolności i raportować jej
brak, ale nie może jej deklarować, bo deklaracja jest tym, co pozwoliłoby executorowi twierdzić,
że operacja została wykonana.

`SOTA_CLAIM` pozostaje `UNSUPPORTED`, a behavioral integration hostów poza wykonanymi dowodami pozostaje
`UNKNOWN`. Freeze ostatniego batcha: `reports/native-runtime-v2-batch-3-freeze.json`
(zapisuje stan `4/12` z chwili freeze'u; aktualną, wiążącą wartością jest `7/14`
z `registry/capability_backing.v1.yaml`).

---

## 🧪 OSA-EXECUTE v3 — mechanically verified experimental control plane

`osa-execute/` on branch `mistral/osa-execute-v3` is an **experimental control-plane prototype**. It is documented separately from RuntimeV2: proof for one subsystem does not automatically promote claims for the other.

Original audit baseline: `f21a5f7b7dd0d0a33ccec1f39201ab2941207cd7`.  
Mechanically verified code/CI baseline: `4fe0fcf2914c4153528429d35c6954e5dbaeaa72`.  
Verification run: `34732459755` (`runtime-build`, `build-api`, `mcp-smoke` all PASS).

### Current inventory and architecture

The prototype now contains 18 files under `osa-execute/` and keeps one runtime behind multiple transports:

```text
runtime/      typed cards + matcher + evidence/anti-drift semantics
mcp/          stdio MCP adapter + protocol smoke client
api/          Next.js HTTP adapter
examples/     Python HTTP client
tsconfig.json standalone runtime build contract
```

### Mechanically verified surfaces

| Surface | State | Proof |
| --- | --- | --- |
| Standalone runtime TypeScript build | `PASS` | CI `runtime-build` → `npm run build` |
| Next.js production build | `PASS` | CI `build-api` → `next build` |
| HTTP `/cards` | `PASS` | production `next start` + response assertions |
| HTTP `/card/A01` | `PASS` | response `id=A01` |
| HTTP `/runtime` | `PASS` | routes the audited probe to `A01` |
| Evidence empty-context semantics | `PASS` | empty artifact fields stay `CLAIMED` |
| Evidence present-context semantics | `PASS` | non-empty supported artifact context becomes `ARTIFACT_PRESENT` |
| Anti-drift input isolation | `PASS` | user text `powinno działać?` does not trigger output guard |
| Python HTTP client E2E | `PASS` | real client → live Next API → `A01` |
| MCP TypeScript check | `PASS` | package `tsconfig.json` |
| MCP stdio guard | `PASS` | diagnostics remain off protocol stdout |
| MCP client/server handshake | `PASS` | real stdio client connects to server |
| MCP tool discovery | `PASS` | 3 tools discovered |
| MCP `osagm/card` | `PASS` | `A01` returned through MCP result envelope |
| MCP `osagm/cards` | `PASS` | `A01`, `A07`, `B01` returned |
| MCP `osagm/runtime` | `PASS` | routes to `A01`, evidence=`CLAIMED` |

The CI emits explicit proof markers:

```text
HTTP_SMOKE_PASS cards=A01,A07,B01 card=A01 runtime=A01 evidence=CLAIMED anti_drift=input_safe evidence_empty=CLAIMED evidence_present=ARTIFACT_PRESENT
PYTHON_CLIENT_E2E_PASS card=A01 runtime=A01
MCP_STDIO_GUARD_PASS
MCP_PROTOCOL_SMOKE_PASS tools=3 card=A01 cards=A01,A07,B01 runtime=A01 evidence=CLAIMED
```

### Evidence status

```text
OSA-EXECUTE v3
ARTIFACT_PRESENT             ✅
STRUCTURE_AUDITED            ✅
CODE_REVIEWED                ✅
RUNTIME_BUILD_VERIFIED       ✅
API_BUILD_VERIFIED           ✅
API_HTTP_VERIFIED            ✅
PYTHON_CLIENT_E2E_VERIFIED   ✅
MCP_TYPES_VERIFIED           ✅
MCP_STDIO_VERIFIED           ✅
MCP_PROTOCOL_VERIFIED        ✅
CURRENT_PROTOTYPE_CI         ✅ PASS ALL

PRODUCTION_READY             ❌
SOTA_CLAIM                   ❌ UNSUPPORTED
```

### Explicit limitations — still not claims

Mechanical verification of the current prototype does **not** mean the originally advertised full v3 exists. Current limits remain explicit:

1. Runtime card count is **3** (`A01`, `A07`, `B01`), not 150+.
2. Routing is still a small deterministic string matcher, not a semantic/capability router.
3. `max_cards`, `strict` and `matched_cards` exist in contracts but are not fully enforced by the runtime path.
4. Risk remains card metadata; there is no implemented `ALLOW / STOP / APPROVAL_REQUIRED` execution gate in this prototype.
5. The evidence ladder type contains four levels, but this runtime currently classifies only `CLAIMED` and `ARTIFACT_PRESENT`; it does not establish artifact provenance or independently promote itself to `MECHANICALLY_VERIFIED` / `INDEPENDENTLY_VERIFIED`.
6. The MCP package remains on its current SDK line; this verification proves the checked client/server behavior of this repository, not compatibility with every external MCP host/version.
7. HTTP authentication, CORS and broader production-hardening remain outside this prototype verification gate.

**Verdict:** all currently defined prototype verification surfaces pass mechanically on the verified code SHA. That is a strong prototype result, not a production or SOTA claim. `CLAIM != PROOF` remains the governing rule.
