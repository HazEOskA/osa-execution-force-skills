from __future__ import annotations

import hmac
import os
from collections.abc import Callable
from typing import Any

from mcp.server import MCPServer
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import ToolAnnotations
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from app.distribution import BladDystrybucji, lista_skillsow, szczegoly_skilla
from app.registry_compiler import RegistryError, compile_registry

READ_ONLY_ANNOTATIONS = ToolAnnotations(
    read_only_hint=True,
    destructive_hint=False,
    idempotent_hint=True,
    open_world_hint=False,
)

mcp = MCPServer(
    name="osa-execution-force",
    title="OSA Execution Force",
    description="Kanoniczny, tylko-do-odczytu most MCP do registry skillsów OsaTechGPT.",
    instructions=(
        "To jest bramka tylko do odczytu. Źródłem prawdy jest repozytorium "
        "HazEOskA/osa-execution-force-skills. Nie deklaruj wykonania skilla, wdrożenia ani "
        "zmiany stanu. Brak dowodu lub SHA oznacza UNKNOWN."
    ),
    version="1.0.0",
)


def _registry():
    try:
        return compile_registry()
    except RegistryError as exc:
        raise RuntimeError(f"Registry jest niepoprawne: {exc}") from exc


def _source_commit_sha() -> str:
    value = os.environ.get("OSA_SOURCE_COMMIT_SHA", "").strip()
    return value or "UNKNOWN"


@mcp.tool(
    name="osa_status",
    title="Stan OSA Execution Force",
    description=(
        "Use this when you need to verify service health, source-of-truth identity "
        "and registry counts."
    ),
    annotations=READ_ONLY_ANNOTATIONS,
)
def osa_status() -> dict[str, Any]:
    registry = _registry()
    report = registry.raport()
    return {
        "status": "ok",
        "service": "osa-execution-force-mcp",
        "version": "1.0.0",
        "mode": "READ_ONLY",
        "source_of_truth": "HazEOskA/osa-execution-force-skills",
        "source_commit_sha": _source_commit_sha(),
        "registry_status": report.get("status", "UNKNOWN"),
        "skill_count": len(registry.skills),
        "tool_count": len(registry.tools),
    }


@mcp.tool(
    name="osa_list_skills",
    title="Lista skillsów OSA",
    description=(
        "Use this when you need the canonical list of verified skill packages "
        "available in the registry."
    ),
    annotations=READ_ONLY_ANNOTATIONS,
)
def osa_list_skills() -> list[dict[str, Any]]:
    return lista_skillsow(_registry())


@mcp.tool(
    name="osa_get_skill",
    title="Szczegóły skilla OSA",
    description=(
        "Use this when you need the canonical manifest, version and checksum "
        "information for one skill."
    ),
    annotations=READ_ONLY_ANNOTATIONS,
)
def osa_get_skill(skill_id: str) -> dict[str, Any]:
    try:
        return szczegoly_skilla(_registry(), skill_id)
    except BladDystrybucji as exc:
        raise ValueError(str(exc)) from exc


@mcp.tool(
    name="osa_registry_report",
    title="Raport registry OSA",
    description=(
        "Use this when you need the compiler report and validation state of the "
        "canonical registry."
    ),
    annotations=READ_ONLY_ANNOTATIONS,
)
def osa_registry_report() -> dict[str, Any]:
    return _registry().raport()


def _csv_env(name: str, default: str) -> list[str]:
    raw = os.environ.get(name, default)
    return [item.strip() for item in raw.split(",") if item.strip()]


def transport_security() -> TransportSecuritySettings:
    return TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=_csv_env(
            "OSA_MCP_ALLOWED_HOSTS",
            "127.0.0.1:*,localhost:*,[::1]:*",
        ),
        allowed_origins=_csv_env(
            "OSA_MCP_ALLOWED_ORIGINS",
            "http://127.0.0.1:*,http://localhost:*,http://[::1]:*",
        ),
    )


class BearerAuthMiddleware:
    """Fail-closed Bearer auth for every MCP transport request."""

    def __init__(
        self,
        app: ASGIApp,
        token_provider: Callable[[], str] | None = None,
    ) -> None:
        self.app = app
        self.token_provider = token_provider or (
            lambda: os.environ.get("OSA_ACTIONS_API_KEY", "").strip()
        )

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        expected = self.token_provider().strip()
        if not expected:
            response = JSONResponse(
                {"detail": "OSA_ACTIONS_API_KEY nie jest skonfigurowany"},
                status_code=503,
            )
            await response(scope, receive, send)
            return

        headers = {
            key.decode("latin-1").lower(): value.decode("latin-1")
            for key, value in scope.get("headers", [])
        }
        authorization = headers.get("authorization", "")
        if not authorization.startswith("Bearer "):
            response = JSONResponse(
                {"detail": "Brak Bearer API key"},
                status_code=401,
                headers={"WWW-Authenticate": "Bearer"},
            )
            await response(scope, receive, send)
            return

        supplied = authorization[7:].strip()
        if not hmac.compare_digest(supplied, expected):
            response = JSONResponse(
                {"detail": "Niepoprawny API key"},
                status_code=401,
                headers={"WWW-Authenticate": "Bearer"},
            )
            await response(scope, receive, send)
            return

        await self.app(scope, receive, send)


def build_http_app() -> ASGIApp:
    inner = mcp.streamable_http_app(
        streamable_http_path="/mcp",
        json_response=True,
        stateless_http=True,
        transport_security=transport_security(),
        host=os.environ.get("OSA_MCP_EXPECTED_HOST", "127.0.0.1"),
    )
    return BearerAuthMiddleware(inner)


app = build_http_app()

__all__ = [
    "BearerAuthMiddleware",
    "app",
    "build_http_app",
    "mcp",
    "osa_get_skill",
    "osa_list_skills",
    "osa_registry_report",
    "osa_status",
]
