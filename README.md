<div align="center">

<img src="assets/osa-skill-md.png" alt="OSA Execution Force" width="340">

<h1>OSA Execution Force</h1>

<p><strong>Execution governance for AI agents.</strong></p>

<p><em>Agents don't get to claim DONE. They have to prove it.</em></p>

<p>
  <img alt="native skills 27/27" src="https://img.shields.io/badge/native%20skills-27%2F27-FFC400?style=flat-square&labelColor=101014">
  <img alt="coverage 100%" src="https://img.shields.io/badge/coverage-100%25-FFC400?style=flat-square&labelColor=101014">
  <img alt="tests 1401 PASS" src="https://img.shields.io/badge/tests-1401%20PASS-FFC400?style=flat-square&labelColor=101014">
  <img alt="skipped 0" src="https://img.shields.io/badge/skipped-0-FFC400?style=flat-square&labelColor=101014">
  <img alt="python 3.12+" src="https://img.shields.io/badge/python-3.12%2B-FFC400?style=flat-square&labelColor=101014">
</p>

<p>
  <img alt="MCP tools 5/5" src="https://img.shields.io/badge/MCP%20tools-5%2F5-8B5CF6?style=flat-square&labelColor=101014">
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
| Tests | `1401 PASS` | `pytest -q` na HEAD |
| Skips | `0` | `pytest -q` na HEAD |
| Acceptance v2 (zapisany artefakt) | `1398 PASS · 0 failures · 0 skipped` | [`acceptance-v2.junit.xml`](reports/acceptance-v2.junit.xml) |
| Closed-loop host execution | `PASS` | [`osa-closed-loop-live-mcp.json`](reports/osa-closed-loop-live-mcp.json) |
| Mechanical Git verification | `PASS` | [`osa-closed-loop-live-mcp.json`](reports/osa-closed-loop-live-mcp.json) |
| Real `tests.run` verification | `PASS` | [`capability_backing.v1.yaml`](registry/capability_backing.v1.yaml) · [`osa-closed-loop-live-mcp.json`](reports/osa-closed-loop-live-mcp.json) |
| Clean-room | `PASS ×2` | [`clean-room-holdout-v3-1.json`](reports/clean-room-holdout-v3-1.json) · [`-2`](reports/clean-room-holdout-v3-2.json) |
| Recovery | `PASS ×2` | [`clean-room-resolver-recovery-1.json`](reports/clean-room-resolver-recovery-1.json) · [`-2`](reports/clean-room-resolver-recovery-2.json) |

Osobno, bez upiększania: `CLAUDE_CANNOT_BYPASS_OSA` i `CLAUDE_AUTONOMOUS_OSA_USAGE` są
`BEHAVIORALLY_VERIFIED`, ale **blind autonomous proof pozostaje `INCONCLUSIVE`** — pełna pętla
nigdy nie została przejechana end-to-end w sesji blind. `SOTA_CLAIM` pozostaje `UNSUPPORTED`.
Dowód: [`blind-autonomous-proof.json`](reports/blind-autonomous-proof.json).

## 📦 Quick start

```bash
git clone https://github.com/HazEOskA/osa-execution-force-skills.git
cd osa-execution-force-skills
python3.12 -m venv .venv && .venv/bin/python -m pip install -e ".[dev]"
cp .env.example .env && .venv/bin/python -m alembic upgrade head
.venv/bin/python -m app.start          # panel: http://127.0.0.1:8643/panel
```

Pełne komendy dla PowerShell, cała walidacja i instalator są niżej:
[Uruchomienie na Windows](#uruchomienie-na-windows) · [Walidacja](#walidacja) · [Instalator](#instalator).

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
- polski panel operatora pod `/panel`;
- bezpieczne nagłówki, jawny CORS, rate limiting, correlation ID i limity requestu;
- Alembic dla SQLite development i PostgreSQL production;
- acceptance v2: odrębny rekord JUnit i artefakt dla każdego testcase;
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

Adaptery Codex, Claude Code, Cursor, OSA Runtime i CLI potwierdzają wyłącznie `FILESYSTEM_PACKAGE_INSTALLATION`. Nie deklarują `VERIFIED_BEHAVIORAL_INTEGRATION`, dopóki nie istnieje wykonany test integracyjny konkretnego host runtime’u. Osobną, węższą sprawą jest control plane MCP: dla Claude Code jako hosta MCP istnieje wykonany dowód closed loop (`reports/osa-closed-loop-live-mcp.json`) i behavioral dowód odporności na bypass (`reports/blind-autonomous-proof.json`); nie rozciąga się on na pozostałe cztery adaptery ani na instalację filesystem.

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

Zmierzony stan: **10 z 12 narzędzi ma implementację** (`git.status`, `git.diff`,
`evidence.append`, `rollback.execute`, `tests.run`, `repository.write`, `shell.run`,
`health.check`, `database.migrate`, `metrics.read`). Pozostałe dwa — `deploy.preview`
i `deploy.production` — mają już executor, kontrakt providera, sprawdzenie spójności raportu
providera i obowiązkową sondę zdrowia po wdrożeniu, ale **pozostają `UNBACKED`**, bo rejestr
providerów jest pusty: nie ma tu adaptera vendora ani credentials. To rozróżnienie
`IMPLEMENTATION_EXISTS` od `AVAILABLE` jest celowe — oznaczenie ich `BACKED` twierdziłoby, że
to repozytorium potrafi wdrażać, co jest nieprawdą.

`metrics.read` jest backowane executorem i kontraktem providera z **celowo pustym rejestrem**:
brak skonfigurowanego providera to `UNAVAILABLE` i blokada, nigdy wiarygodnie wyglądające zero.
Latencja, uptime, error rate, SLO, koszt i throughput są odrzucane wprost, bo jedyny dostarczony
provider ich nie mierzy i to deklaruje. Nie jest to zamiennik backendu observability — Prometheus,
Datadog ani CloudWatch nie są tu skonfigurowane.

`repository.write` jest backowane realną mutacją filesystemu zamkniętą w rozwiązanym git
top-levelu: ścieżki wyłącznie repo-relative, odrzucenie `..`, ścieżek absolutnych i każdego
komponentu będącego symlinkiem, a nad tym niezależny check zawierania, który trzyma nawet po
wyłączeniu guarda symlinków. Zapis jest atomowy (temp w tym samym katalogu + `os.replace`), a
cała partia jest walidowana przed pierwszym bajtem, więc odrzucona operacja nie zostawia stanu
częściowego. `expected_sha256` odrzuca nieaktualny stan pliku, `expected_source_commit` zły
commit źródłowy, a każda mutacja zapisuje odtwarzalny plan rollbacku. Postcondition sprawdza
niezależny verifier, który dostaje wyłącznie żądanie i wcześniejszy `git status` — nigdy relacji
executora z tego, co zrobił — czyta pliki ponownie z dysku i blokuje, gdy delta `git status`
zawiera cokolwiek spoza `allowed_scope`.

`shell.run` uogólnia prymityw `tests.run` i zachowuje wszystkie jego odmowy: argv-only,
`shell=False`, odrzucenie metaznaków shella i bajtu NUL przed powstaniem procesu. Nazwa programu
musi być na allowliście polityki, jest rozwiązywana wobec stałego systemowego PATH, a nie
dziedziczonego, i jest odrzucana, gdy rozwiąże się wewnątrz workspace — repo-lokalny shim nie
przejmie allowlistowanej nazwy. `cwd` jest zamknięte w git top-levelu, środowisko odbudowane z
ustalonej bazy z odrzuceniem nazw przepisujących ładowanie kodu (`LD_PRELOAD`, `PYTHONPATH`,
`BASH_ENV`), timeout walidowany wobec twardego capa i egzekwowany przez terminate-then-kill,
a wyjście zbierane do plików tymczasowych zamiast pipe'ów, żeby gadatliwa komenda nie zakleszczyła
się przed zadziałaniem timeoutu. Weryfikacja **nie traktuje exit code jako dowodu**: niezależny
verifier czyta potem realne drzewo robocze Gita i oblewa proces, który wyszedł zerem, a zmienił
pliki poza zadeklarowanym zakresem — albo jakikolwiek plik, gdy żądanie nie deklarowało zakresu.

`health.check` wykonuje realne sondowanie HTTP/HTTPS po prawdziwych gniazdach — testy jadą wobec
żywego lokalnego serwera, nie wobec zamockowanego transportu. Dozwolone są wyłącznie schematy
`http` i `https`, a przekierowania nie są śledzone, więc sonda nie zaraportuje po cichu stanu
hosta, którego żądanie nie deklarowało. Timeout, liczba retry, opóźnienie i odczyt odpowiedzi mają
walidowane twarde limity. Weryfikacja TLS jest domyślnie włączona, a jej wyłączenie jest jawne i
zapisane w receipt jako `tls_verification_disabled` — zielony wynik uzyskany przez wyłączenie
weryfikacji nie da się pomylić z uczciwym. O PASS/FAIL decyduje osobny evaluator, który dostaje
wyłącznie zaobserwowaną odpowiedź, nigdy opinii transportu.

`tests.run` jest backowane realnym, sandboksowanym wykonaniem: argv-only z allowlistą plików
wykonywalnych, `shell=False`, odrzucenie metaznaków shella przed spawnem procesu, `cwd` zamknięte
w rozwiązanym top-levelu Gita, jawny timeout, ograniczony stdout/stderr i sanityzowane środowisko.
Runtime v2 sam uruchamia suite i weryfikuje exit code; deklaracja hosta „testy przeszły” nie ma
własnej authority.

Reguła jest egzekwowana mechanicznie: **żaden natywny kontrakt nie może deklarować narzędzia
bez backingu** w `allowed_tools`. Skill może planować wokół brakującej zdolności i raportować jej
brak, ale nie może jej deklarować, bo deklaracja jest tym, co pozwoliłoby executorowi twierdzić,
że operacja została wykonana.

`SOTA_CLAIM` pozostaje `UNSUPPORTED`, a behavioral integration pięciu adapterów hostów pozostaje
`UNKNOWN`. Freeze ostatniego batcha: `reports/native-runtime-v2-batch-3-freeze.json`
(zapisuje stan `4/12` z chwili freeze'u; aktualną, wiążącą wartością jest `5/12`
z `registry/capability_backing.v1.yaml`).
