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
Local stdio deliberately does not require OAuth:

```bash
python3 -m app.chatgpt_plugin
```

## Remote ChatGPT HTTP entrypoint

Remote HTTP is fail-closed and never falls back to `OSA_ACTIONS_API_KEY`.
Run it with:

```bash
osa-chatgpt-http
```

The streamable HTTP endpoint is `/mcp`. Before starting HTTP, configure an external OAuth/OIDC provider that can issue JWT access tokens for the MCP resource:

```text
OSA_OAUTH_ISSUER_URL=https://YOUR-IDP.example.com
OSA_OAUTH_RESOURCE_URL=https://YOUR-RUNTIME.example.com/mcp
OSA_OAUTH_JWKS_URL=https://YOUR-IDP.example.com/.well-known/jwks.json
OSA_OAUTH_AUDIENCE=https://YOUR-RUNTIME.example.com/mcp
OSA_OAUTH_REQUIRED_SCOPES=osa.runtime
OSA_OAUTH_ALGORITHMS=RS256
```

`OSA_OAUTH_ISSUER_URL`, `OSA_OAUTH_RESOURCE_URL` and `OSA_OAUTH_JWKS_URL` are an all-or-nothing contract. Partial configuration aborts import. With all three omitted, local stdio stays available but the HTTP ASGI surface returns `503 BLOCKED` and `main_http()` refuses to start.

The resource server validates:

- JWKS signature;
- exact issuer;
- audience;
- `exp` and JWT validity window (`nbf` when present, via PyJWT validation);
- required OAuth scopes;
- a usable client/user identity claim.

Only asymmetric JWT algorithms are accepted. The default is `RS256`; `HS*` and `none` are rejected by configuration.

`MCPServer` receives both `TokenVerifier` and `AuthSettings`, so the MCP SDK owns the RFC 9728 Protected Resource Metadata/`WWW-Authenticate` transport integration. OSA still owns RuntimeV2 mission approvals, replay protection, evidence and final state authority.

## External IdP contract

The authorization server must support the OAuth authorization-code + PKCE flow expected by ChatGPT and publish its authorization-server metadata. It must issue tokens for the exact MCP resource/audience and include `osa.runtime` (or the scopes configured in `OSA_OAUTH_REQUIRED_SCOPES`).

Use an established provider rather than implementing an authorization server inside OSA Runtime. The OSA repository is only the resource server.

## Hosting contract

The deployed service must run `osa-chatgpt-http` (not the normal `osa-start` backend command) and expose public HTTPS `/mcp`.

For a public hostname, also configure the existing MCP transport-security variables, for example:

```text
OSA_MCP_EXPECTED_HOST=runtime.example.com
OSA_MCP_ALLOWED_HOSTS=runtime.example.com
OSA_SOURCE_COMMIT_SHA=<deployed git sha>
```

No Cloud Build, `gcloud`, or GitHub-to-Cloud-Run deployment workflow currently exists in this repository. A real deployment therefore requires a separately authorized GCP execution path.

## ChatGPT registration

Do not fabricate `.app.json`. Its MCP mapping needs the technical connection ID created only after the remote HTTPS MCP server is registered in ChatGPT Developer Mode.

Required final sequence:

1. configure the external IdP for ChatGPT OAuth client registration and the OSA MCP resource;
2. deploy `osa-chatgpt-http` to public HTTPS;
3. verify `/.well-known/oauth-protected-resource...`, `401 WWW-Authenticate`, `/mcp` and token validation with MCP Inspector;
4. register the public `/mcp` URL in ChatGPT Developer Mode;
5. copy the real `plugin_asdk_app...` technical connection ID;
6. create `.app.json` using that exact ID and add it to the plugin package;
7. smoke-test all six plugin tools, explicit approval stop/resume and the cockpit UI from ChatGPT.

## Current state

- Plugin/MCP Apps scaffold: **IMPLEMENTED**
- OAuth resource-server code: **IMPLEMENTED**
- Fail-closed HTTP contract: **IMPLEMENTED**
- External IdP tenant/client/resource: **NOT CONFIGURED / UNKNOWN**
- Public HTTPS deployment: **BLOCKED — no connected GCP executor/deploy workflow**
- ChatGPT MCP connection ID: **BLOCKED until public endpoint exists**
- `.app.json`: **BLOCKED until a real connection ID exists**
- ChatGPT end-to-end smoke test: **BLOCKED until the three items above exist**

`DONE` is not claimed until live ChatGPT execution produces RuntimeV2 evidence and verification.
