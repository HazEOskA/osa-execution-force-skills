# OSA Execution Force

Production-oriented FastAPI control plane for mission contracts, registry validation, permission resolution,
approval replay protection, append-only evidence, professional scorecards and idempotent rollback records.

## Source of truth

This repository is the canonical implementation. Generated deployment snapshots and secondary audit reports are not.

## Core guarantees

- strict skill → tool referential validation using `yaml.safe_load`;
- startup fails when the registry is invalid;
- effective permission is the maximum of skill, tool, environment, action and data sensitivity;
- `BLACK` is always denied;
- protected routes require a constant-time Bearer API key comparison;
- approvals are HMAC-signed, bound to action/environment/commit/operation hash, expiring and single-use;
- evidence is append-only at API and ORM levels;
- verified score increases only from `VERIFIED + PASS` evidence;
- rollback records are idempotent and never execute destructive shell commands.

## Structure

```text
app/core.py        settings, SQLAlchemy models, registry compiler, permissions, approvals, evidence, scorecard, rollback
app/main.py        FastAPI routes and startup fail-fast validation
app/cli.py         machine-readable registry validation command
registry/          canonical skill and tool contracts
policies/          autonomy and approval policy
migrations/        forward-only SQL source
tests/             API and security regression tests
.github/workflows/ GitHub Actions CI
```

## Local run

```powershell
Set-Location D:\OsaTechGPT\repos\osa-execution-force-skills
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
Copy-Item .env.example .env
.\.venv\Scripts\python.exe -m uvicorn app.main:app --reload --port 8643
```

## Validation

```powershell
.\.venv\Scripts\python.exe -m compileall -q app tests
.\.venv\Scripts\python.exe -m pytest -q
```

OpenAPI: `http://127.0.0.1:8643/openapi.json`

## Deployment

The container starts with registry validation before serving traffic. Set real secrets in the deployment provider;
never commit `.env`.
