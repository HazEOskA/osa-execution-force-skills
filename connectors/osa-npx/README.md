# OSA NPX Connector v0.1

Thin bootstrap layer for connecting supported hosts to the single OSA Execution Force RuntimeV2 remote MCP endpoint.

## Invariant

This package is **not** a second runtime, registry, router, skill source, or executor. It only manages host connection configuration. Canonical skill and execution truth stays in this repository and RuntimeV2.

## Commands

```bash
npx @osatech/osa connect --url https://YOUR-RUNTIME --client all
npx @osatech/osa status
npx @osatech/osa doctor
npx @osatech/osa disconnect --client all
```

`--client` supports `claude,cursor,gemini,codex` or `all`. Without `--client`, the connector uses conservative local detection.

By default no static secret is written. The preferred production path is standard remote MCP OAuth. `--token-env OSA_RUNTIME_TOKEN` exists only as an explicit fallback and stores an environment-variable reference, not the token value.

## Safety

- existing JSON/TOML content is preserved;
- writes are atomic;
- an adjacent `.osa.bak` backup is created before every mutation of an existing file;
- disconnect removes only the `osa` entry / OSA managed TOML block;
- no skill packages are copied by this connector.

## Publishing gate

The source is publish-ready, but the public npm package name and registry publication are not evidence until an actual `npm publish` and clean-room `npx` run succeed. Until then public distribution status is `UNKNOWN`.
