# OSA Bootstrap v0.1

Thin, zero-dependency NPX/Node bootstrap client for **OSA Execution Force RuntimeV2**.

This package is **not** a second router, registry, skill source, executor, or evidence authority. It only gathers local project facts, detects supported host runtimes, reads Git state, calls the canonical RuntimeV2 HTTP API, and prints a dry-run installation plan.

## Safety boundary

v0.1 is deliberately fail-closed:

- `--dry-run` is mandatory;
- no repository files are written;
- no host configuration is changed;
- no skill package is downloaded or installed;
- `OSA_ACTIONS_API_KEY` is accepted only from the environment, never as a CLI argument;
- missing runtime, auth, host, Git, or resolver evidence is reported as `UNKNOWN`.

## Local acceptance

```bash
node packages/osa-bootstrap/bin/osa.mjs --dry-run
node packages/osa-bootstrap/bin/osa.mjs --dry-run --json
```

With a live RuntimeV2:

```bash
export OSA_RUNTIME_URL="https://<runtime-host>"
export OSA_ACTIONS_API_KEY="<secret>"
node packages/osa-bootstrap/bin/osa.mjs --dry-run --agent claude-code
```

The client uses the existing canonical endpoints:

- `GET /health`
- `POST /api/v2/skills/resolve`
- `POST /api/v1/install/plan`

## NPX target

The package exposes a binary named `osa`. The intended published UX is a single NPX command from a controlled npm scope. npm publication and scope ownership are **not** claimed by this repository state.

```bash
npx @osatechgpt/osa --dry-run
```

The unscoped npm package name `osa` is already owned by an unrelated project, so literal `npx osa` is not part of the v0.1 publication contract.

## Evidence contract

`DRY_RUN_READY` is emitted only when all of the following are `PASS`:

1. Git snapshot is readable;
2. exactly one supported target host is resolved, or `--agent` explicitly selects one;
3. Runtime `/health` passes;
4. RuntimeV2 resolver returns a valid result;
5. canonical install-plan endpoint returns a valid plan for every selected starting skill.

Otherwise final status remains `UNKNOWN` or `BLOCKED`.
