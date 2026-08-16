# OSA Execution Force Skills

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

## Mapa repozytorium

```text
app/main.py                 API FastAPI, modele danych, evidence, scorecard i rollback
app/runtime_v2/             resolver, kontrakty, DAG, state machine, evidence i eval harness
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

Adaptery Codex, Claude Code, Cursor, OSA Runtime i CLI potwierdzają wyłącznie `FILESYSTEM_PACKAGE_INSTALLATION`. Nie deklarują `VERIFIED_BEHAVIORAL_INTEGRATION`, dopóki nie istnieje wykonany test integracyjny konkretnego host runtime’u.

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

Zmierzony stan: **4 z 12 narzędzi mają implementację** (`git.status`, `git.diff`,
`evidence.append`, `rollback.execute`). Pozostałe osiem — `tests.run`, `repository.write`,
`shell.run`, `database.migrate`, `deploy.preview`, `deploy.production`, `metrics.read`,
`health.check` — nie ma żadnej implementacji.

Reguła jest egzekwowana mechanicznie: **żaden natywny kontrakt nie może deklarować narzędzia
bez backingu** w `allowed_tools`. Skill może planować wokół brakującej zdolności i raportować jej
brak, ale nie może jej deklarować, bo deklaracja jest tym, co pozwoliłoby executorowi twierdzić,
że operacja została wykonana.

`SOTA_CLAIM` pozostaje `UNSUPPORTED`, a behavioral integration pięciu hostów pozostaje `UNKNOWN`.
Freeze ostatniego batcha: `reports/native-runtime-v2-batch-3-freeze.json`.
