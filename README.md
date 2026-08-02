# OSA Execution Force Skills

Kanoniczna platforma skillsów OsaTechGPT: backend FastAPI, registry, przenośne pakiety, instalator, adaptery runtime’ów, evidence ledger, scorecard i panel operatora. To repozytorium — nie snapshot deploymentu — jest jedynym źródłem prawdy.

## Potwierdzone możliwości

- ścisły compiler YAML używający `yaml.safe_load`;
- 27 wersjonowanych pakietów z `SKILL.md`, manifestem i SHA-256;
- odrzucanie duplikatów, nieznanych narzędzi, zależności i cykli;
- deterministyczny indeks registry oraz deterministyczne pakiety ZIP;
- rozstrzyganie uprawnień `GREEN / YELLOW / RED / BLACK`;
- `BLACK` jako twarda odmowa;
- Bearer API key z porównaniem w stałym czasie;
- approval HMAC związany z akcją, środowiskiem, SHA commita, hashem operacji, aktorem i czasem ważności;
- odrzucanie replay approval;
- append-only Evidence w API, ORM i migracji;
- scorecard zwiększany wyłącznie przez dowody `VERIFIED + PASS`;
- typowane rollbacki bez wykonywania dowolnych komend shell;
- backend dystrybucji, checksumy, download, plan instalacji i aktualizacje;
- instalator `osa-skills`, lockfile, cache offline i pięć adapterów runtime’ów;
- polski panel operatora pod `/panel`;
- Docker i GitHub Actions CI.

## Mapa repozytorium

```text
app/main.py                 API FastAPI, modele danych, evidence, scorecard i rollback
app/registry_compiler.py    manifesty, zależności, checksumy i pakowanie
app/distribution.py         katalog, plan instalacji i aktualizacje
app/installer.py            CLI osa-skills, lockfile, cache i instalacja atomowa
app/adapters.py             adaptery Codex, Claude Code, Cursor, OSA Runtime i CLI
app/web/                    polski panel operatora korzystający z prawdziwego API
skills/                     27 przenośnych pakietów
registry/                   kanoniczne kontrakty skillsów i narzędzi
policies/                   polityka autonomii i approval
migrations/                 forward-only źródła migracji
tests/                      testy backendu, registry, instalatora i migracji
.github/workflows/ci.yml    walidacja registry, testy, coverage i build obrazu
```

## Uruchomienie na Windows

```powershell
Set-Location D:\OsaTechGPT\repos\osa-execution-force-skills
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
Copy-Item .env.example .env
.\.venv\Scripts\python.exe -m uvicorn app.main:app --reload --port 8643
```

Panel: `http://127.0.0.1:8643/panel`  
OpenAPI: `http://127.0.0.1:8643/openapi.json`

## Walidacja

```powershell
.\.venv\Scripts\python.exe -m app.cli validate-registry
.\.venv\Scripts\python.exe -m compileall -q app tests
.\.venv\Scripts\python.exe -m ruff check .
.\.venv\Scripts\python.exe -m ruff format --check .
.\.venv\Scripts\python.exe -m pytest -q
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

Kontener sprawdza registry podczas buildu oraz podczas startu FastAPI. Produkcja musi otrzymać prawdziwe wartości `OSA_ACTIONS_API_KEY`, `OSA_APPROVAL_SIGNING_SECRET` i `OSA_DATABASE_URL`. Plik `.env` nie jest commitowany.

Aktualny scorecard i coverage muszą wynikać z rzeczywistych testów. Repozytorium nie seeduje wyniku 80/80.
