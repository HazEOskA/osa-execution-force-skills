# OSA Runtime — ChatGPT plugin

## Architecture

The plugin is a presentation/access layer over the canonical RuntimeV2. It does not own a router, executors, approvals, mission state or verification.

```text
ChatGPT / Codex
      |
      v
OSA Runtime plugin (MCP + MCP Apps UI)
      |
      v
existing app.mcp_server functions
      |
      v
RuntimeV2 -> policy -> execution -> evidence -> verification
```

Plugin surface:

- `osa_resolve_skill` — READ_ONLY
- `osa_run_mission` — MUTATION_GATED
- `osa_get_mission` — READ_ONLY
- `osa_resume_mission` — MUTATION_GATED
- `osa_runtime_info` — READ_ONLY
- `osa_runtime_dashboard` — READ_ONLY render tool for `ui://osa/runtime-v1`

Canonical pipeline:

`READ -> EVIDENCE -> PLAN -> APPROVAL -> EXECUTE -> VERIFY -> STOP`

## Local plugin entrypoint

The plugin package manifest is `.codex-plugin/plugin.json` and points to `.mcp.chatgpt.json`.

```bash
python3 -m app.chatgpt_plugin
```

For HTTP deployment, call `app.chatgpt_plugin:main_http` or run the equivalent module entrypoint through the deployment command. The streamable HTTP path remains `/mcp`.

## ChatGPT connection status

**BLOCKED until auth + hosting are completed.** The current RuntimeV2 network transport uses `OSA_ACTIONS_API_KEY` Bearer authentication. Current ChatGPT authenticated MCP connections require the OAuth 2.1 discovery/authorization flow and server-side access-token verification for private/write-capable tools.

Do not fabricate `.app.json`: its MCP mapping needs the technical connection ID created when the remote MCP server is registered in ChatGPT Developer Mode.

Remaining work, intentionally outside this commit:

1. add OAuth 2.1 Protected Resource Metadata + Authorization Server Metadata;
2. validate OAuth access tokens/scopes while preserving RuntimeV2 approval HMAC semantics;
3. host `app.chatgpt_plugin:app` on public HTTPS (or use the Secure MCP Tunnel for development);
4. register `/mcp` in ChatGPT Developer Mode and capture its technical connection ID;
5. add `.app.json` using that real ID;
6. run MCP Inspector + ChatGPT smoke tests for all six plugin tools and the cockpit UI.

Until those checks pass, status is **PLUGIN SCAFFOLD IMPLEMENTED / CHATGPT LIVE = BLOCKED**.
