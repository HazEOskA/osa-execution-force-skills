"""OSA Runtime ChatGPT plugin surface.

This module is deliberately thin. It registers a ChatGPT/MCP Apps presentation
layer and delegates every RuntimeV2 operation to the canonical functions already
exposed by ``app.mcp_server``. It owns no router, executor, mission state, approval
semantics, or verification logic.

Local stdio remains available without OAuth. Network-reachable HTTP is fail-closed:
it only exposes MCP when the OAuth resource-server configuration is complete.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any
from uuid import uuid4

import uvicorn
from mcp.server import MCPServer
from mcp.server.apps import Apps, ResourceCsp
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from app.chatgpt_oauth import OidcJwtTokenVerifier, load_oauth_config, oauth_security_schemes
from app.main import ResolveSkillV2In, ResumeMissionV2In, RunMissionV2In
from app.mcp_server import MUTATING_ANNOTATIONS, READ_ONLY_ANNOTATIONS, transport_security
from app.mcp_server import osa_get_mission as core_get_mission
from app.mcp_server import osa_resolve_skill as core_resolve_skill
from app.mcp_server import osa_resume_mission as core_resume_mission
from app.mcp_server import osa_run_mission as core_run_mission
from app.mcp_server import osa_runtime_info as core_runtime_info
from app.start import uruchom_migracje

UI_URI = "ui://osa/runtime-v1"
_WIDGET_PATH = Path(__file__).resolve().parent / "web" / "osa_runtime_plugin.html"

_oauth_config = load_oauth_config()
_oauth_security = oauth_security_schemes(_oauth_config)
_server_auth: dict[str, Any] = {}
if _oauth_config is not None:
    _server_auth = {
        "token_verifier": OidcJwtTokenVerifier(_oauth_config),
        "auth": _oauth_config.auth_settings(),
    }

apps = Apps()
mcp = MCPServer(
    name="osa-runtime-chatgpt-plugin",
    title="OSA Runtime",
    description=(
        "ChatGPT plugin surface for OSA RuntimeV2. The plugin delegates execution, "
        "approval, evidence and verification to the canonical RuntimeV2 authority."
    ),
    instructions=(
        "Use osa_runtime_dashboard for the OSA Runtime cockpit. Use read-only tools "
        "before mutation. Never claim execution or completion without RuntimeV2 evidence. "
        "When RuntimeV2 waits for approval, present TARGET, SCOPE and ACTION to the user "
        "and only resume after explicit approval. NO EVIDENCE != PASS."
    ),
    version="1.1.0",
    extensions=[apps],
    **_server_auth,
)

apps.add_html_resource(
    UI_URI,
    _WIDGET_PATH.read_text(encoding="utf-8"),
    name="osa-runtime-cockpit",
    title="OSA Runtime Cockpit",
    description="Read-only cockpit for RuntimeV2 state, pipeline and tool surface.",
    csp=ResourceCsp(connect_domains=[], resource_domains=[]),
    prefers_border=True,
)


def _tool_meta(extra: dict[str, Any] | None = None) -> dict[str, Any]:
    meta: dict[str, Any] = {"securitySchemes": _oauth_security}
    if extra:
        meta.update(extra)
    return meta


@mcp.tool(
    name="osa_resolve_skill",
    title="Resolve OSA skill candidates",
    description="Read-only delegation to the canonical OSA RuntimeV2 skill resolver.",
    annotations=READ_ONLY_ANNOTATIONS,
    meta=_tool_meta(),
)
def osa_resolve_skill(value: ResolveSkillV2In) -> dict[str, Any]:
    return core_resolve_skill(value)


@mcp.tool(
    name="osa_run_mission",
    title="Run an OSA mission",
    description=(
        "Start a mission through canonical RuntimeV2. Runtime policy and approval gates "
        "remain authoritative; this plugin cannot bypass them."
    ),
    annotations=MUTATING_ANNOTATIONS,
    meta=_tool_meta(),
)
def osa_run_mission(value: RunMissionV2In) -> dict[str, Any]:
    return core_run_mission(value)


@mcp.tool(
    name="osa_get_mission",
    title="Get an OSA mission snapshot",
    description="Read-only delegation to the canonical persisted RuntimeV2 mission snapshot.",
    annotations=READ_ONLY_ANNOTATIONS,
    meta=_tool_meta(),
)
def osa_get_mission(mission_id: str) -> dict[str, Any]:
    return core_get_mission(mission_id)


@mcp.tool(
    name="osa_resume_mission",
    title="Resume a waiting OSA mission",
    description=(
        "Resume a waiting mission through canonical RuntimeV2. Approval validation, replay "
        "protection and mission state transitions remain owned by RuntimeV2."
    ),
    annotations=MUTATING_ANNOTATIONS,
    meta=_tool_meta(),
)
def osa_resume_mission(
    mission_id: str,
    value: ResumeMissionV2In,
    worker_id: str | None = None,
) -> dict[str, Any]:
    return core_resume_mission(mission_id, value, worker_id or f"chatgpt-{uuid4()}")


@mcp.tool(
    name="osa_runtime_info",
    title="OSA Runtime v2 status",
    description="Read-only delegation to canonical RuntimeV2 introspection.",
    annotations=READ_ONLY_ANNOTATIONS,
    meta=_tool_meta(),
)
def osa_runtime_info() -> dict[str, Any]:
    return core_runtime_info()


@apps.tool(
    resource_uri=UI_URI,
    visibility=["model", "app"],
    name="osa_runtime_dashboard",
    title="Open OSA Runtime cockpit",
    description=(
        "Render the OSA Runtime cockpit after reading RuntimeV2 status. This tool is read-only "
        "and never starts, resumes, approves, commits or deploys anything."
    ),
    annotations=READ_ONLY_ANNOTATIONS,
    meta=_tool_meta(
        {
            "openai/outputTemplate": UI_URI,
            "openai/toolInvocation/invoking": "Reading OSA Runtime…",
            "openai/toolInvocation/invoked": "OSA Runtime ready.",
        }
    ),
)
def osa_runtime_dashboard() -> dict[str, Any]:
    info = core_runtime_info()
    return {
        "plugin": "OSA Runtime",
        "command": "@runtime",
        "status": info.get("status", "UNKNOWN"),
        "source_of_truth": info.get("source_of_truth", "UNKNOWN"),
        "source_commit_sha": info.get("source_commit_sha", "UNKNOWN"),
        "pipeline": ["READ", "EVIDENCE", "PLAN", "APPROVAL", "EXECUTE", "VERIFY", "STOP"],
        "tools": [
            {"name": "osa_resolve_skill", "mode": "READ_ONLY"},
            {"name": "osa_run_mission", "mode": "MUTATION_GATED"},
            {"name": "osa_get_mission", "mode": "READ_ONLY"},
            {"name": "osa_resume_mission", "mode": "MUTATION_GATED"},
            {"name": "osa_runtime_info", "mode": "READ_ONLY"},
        ],
        "authority": {
            "execution": "RuntimeV2",
            "approval": "RuntimeV2",
            "verification": "RuntimeV2",
            "claim_policy": "NO EVIDENCE != PASS",
        },
        "runtime": info,
    }


def build_http_app() -> ASGIApp:
    if _oauth_config is None:
        raise RuntimeError(
            "ChatGPT HTTP MCP jest zablokowany bez OAuth: ustaw OSA_OAUTH_ISSUER_URL, "
            "OSA_OAUTH_RESOURCE_URL i OSA_OAUTH_JWKS_URL"
        )
    return mcp.streamable_http_app(
        streamable_http_path="/mcp",
        json_response=True,
        stateless_http=True,
        transport_security=transport_security(),
        host=os.environ.get("OSA_MCP_EXPECTED_HOST", "127.0.0.1"),
    )


class OAuthConfigurationRequiredApp:
    """Import-safe ASGI sentinel that never exposes MCP without OAuth."""

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            return
        response = JSONResponse(
            {
                "detail": "OSA Runtime ChatGPT HTTP MCP wymaga kompletnej konfiguracji OAuth",
                "status": "BLOCKED",
            },
            status_code=503,
        )
        await response(scope, receive, send)


app: ASGIApp = build_http_app() if _oauth_config is not None else OAuthConfigurationRequiredApp()


def main_stdio() -> None:
    uruchom_migracje()
    mcp.run()


def main_http() -> None:
    uruchom_migracje()
    http_app = build_http_app()
    uvicorn.run(
        http_app,
        host=os.environ.get("OSA_MCP_BIND_HOST", "0.0.0.0"),
        port=int(os.environ.get("PORT") or os.environ.get("OSA_MCP_PORT", "8080")),
        proxy_headers=True,
        forwarded_allow_ips=os.environ.get("OSA_FORWARDED_ALLOW_IPS", "127.0.0.1"),
    )


if __name__ == "__main__":
    main_stdio()
