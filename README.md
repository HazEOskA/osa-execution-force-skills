# OSA Execution Force

Canonical FastAPI backend for the OSA Execution Force custom GPT. This repository—not generated deployment snapshots—is the source of truth.

## Verified capabilities

- strict YAML registry compiler using `yaml.safe_load`;
- duplicate and unknown skill/tool reference rejection;
- effective permission resolver: `max(skill, tool, environment, action, data_sensitivity)`;
- `BLACK` hard deny;
- Bearer API-key protection with constant-time comparison;
- HMAC approvals bound to action, environment, commit SHA, operation hash, actor, expiry and nonce;
- single-use approval replay rejection;
- append-only evidence enforced by API shape and SQLAlchemy events;
- scorecard promotion only from `VERIFIED + PASS` evidence;
- idempotent typed rollback records without arbitrary shell execution;
- Docker and GitHub Actions CI.

## Repository map

```text
app/main.py                FastAPI application, SQLAlchemy models, registry compiler, permission resolver,
                           auth, approvals, evidence ledger, scorecard and rollback services
app/cli.py                 machine-readable registry validation command
registry/                  canonical skill and tool contracts
policies/                  autonomy and approval policy
migrations/                forward-only SQL source
tests/test_backend.py      API, registry, permission, approval, evidence and rollback regression tests
.github/workflows/ci.yml   registry validation, compile check, pytest coverage and Docker build
```

## Run

```powershell
Set-Location D:\OsaTechGPT\repos\osa-execution-force-skills
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
Copy-Item .env.example .env
.\.venv\Scripts\python.exe -m uvicorn app.main:app --reload --port 8643
```

## Validate

```powershell
.\.venv\Scripts\python.exe -m app.cli validate-registry
.\.venv\Scripts\python.exe -m compileall -q app tests
.\.venv\Scripts\python.exe -m pytest -q
```

OpenAPI: `http://127.0.0.1:8643/openapi.json`

## Deployment contract

The container validates the registry during build and again during FastAPI startup. Production must provide real values for `OSA_ACTIONS_API_KEY`, `OSA_APPROVAL_SIGNING_SECRET` and `OSA_DATABASE_URL`; `.env` is never committed.
