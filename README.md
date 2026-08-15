# OSA Execution Force Skills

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
.\.venv\Scripts\python.exe -m pytest --cov=app --cov-report=term-missing --cov-fail-under=95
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

11 z 27 skillsów ma `execution_mode: NATIVE` (własny executor, deterministyczny postcondition
i behavioral testy); pozostałe 16 to nadal `LEGACY_DESCRIPTOR` — są dystrybuowalne, ale Engine
blokuje ich wykonanie zamiast pozorować behavioral integration.

Native: `audit.anti-shortcut`, `backend.platform-engineering`, `ci.quality-gates`,
`documentation.operational-truth`, `frontend.system-engineering`, `git.source-of-truth`,
`legacy.codebase-cartography`, `product.execution-design`, `professional.handover`,
`testing.strategy`, `tools.capability-broker`.

Liczby te są pilnowane mechanicznie przez suite, a nie utrzymywane ręcznie. Freeze ostatniego
batcha: `reports/native-runtime-v2-batch-2-freeze.json`.

`SOTA_CLAIM` pozostaje `UNSUPPORTED`, a behavioral integration pięciu hostów pozostaje `UNKNOWN`.
