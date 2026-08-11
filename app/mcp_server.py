"""OSA MCP Access Layer V1.

A thin MCP transport over the existing Runtime v2 stack. Every tool below is a
direct in-process call to the same functions ``app.main`` already exposes over
HTTP (``resolve_skill_v2``, ``run_mission_v2``, ``resume_mission_v2``,
``get_mission_v2``) and to the same ``RuntimeV2`` singleton
(``get_runtime_v2``). This module owns no router, no executors, and no
mission-state semantics of its own -- persistence, optimistic concurrency,
resume leases, idempotency replay and approval consumption all stay inside
``app.main``, exactly as they already work for the REST API.
"""

from __future__ import annotations

import hmac
import os
from collections.abc import Callable
from typing import Any
from uuid import uuid4

from fastapi import HTTPException
from mcp.server import MCPServer
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import ToolAnnotations
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from app.main import (
    ResolveSkillV2In,
    ResumeMissionV2In,
    RunMissionV2In,
    SessionLocal,
    get_mission_v2,
    get_runtime_v2,
    resolve_skill_v2,
    resume_mission_v2,
    run_mission_v2,
)
from app.runtime_v2.contracts import MissionState
from app.runtime_v2.engine import RuntimeV2Error

READ_ONLY_ANNOTATIONS = ToolAnnotations(
    read_only_hint=True,
    destructive_hint=False,
    idempotent_hint=True,
    open_world_hint=False,
)
MUTATING_ANNOTATIONS = ToolAnnotations(
    read_only_hint=False,
    destructive_hint=False,
    idempotent_hint=False,
    open_world_hint=False,
)

mcp = MCPServer(
    name="osa-mcp-access-layer-v1",
    title="OSA MCP Access Layer V1",
    description=(
        "Kanoniczny most MCP do OSA Runtime v2. Każde narzędzie deleguje do "
        "istniejących funkcji app.main / RuntimeV2 -- brak własnego routera, "
        "executorów albo semantyki mission state."
    ),
    instructions=(
        "Źródłem prawdy jest repozytorium HazEOskA/osa-execution-force-skills, branch "
        "main. osa_run_mission zwraca mission_id w polu context.mission_id -- zachowaj "
        "go, żeby wywołać osa_get_mission albo osa_resume_mission. Brak dowodu lub SHA "
        "oznacza UNKNOWN. Nigdy nie deklaruj wykonania skilla ani promocji evidence -- "
        "to wyłączna odpowiedzialność RuntimeV2."
    ),
    version="1.0.0",
)

# app.main.require_api_key() authenticates the single shared Bearer key and
# always resolves it to the constant principal "osa" (app/main.py) -- this
# system has no richer per-caller identity to delegate to, so the MCP layer
# reuses that same constant instead of inventing its own.
_PRINCIPAL = "osa"


def _source_commit_sha() -> str:
    return os.environ.get("OSA_SOURCE_COMMIT_SHA", "").strip() or "UNKNOWN"


def _as_tool_error(exc: HTTPException) -> RuntimeError:
    return RuntimeError(f"{exc.status_code}: {exc.detail}")


@mcp.tool(
    name="osa_resolve_skill",
    title="Resolve OSA skill candidates",
    description=(
        "Deleguje do app.main.resolve_skill_v2 -- ta sama ścieżka co REST "
        "POST /api/v2/skills/resolve. Read-only: nie tworzy ani nie dotyka żadnej misji."
    ),
    annotations=READ_ONLY_ANNOTATIONS,
)
def osa_resolve_skill(value: ResolveSkillV2In) -> dict[str, Any]:
    try:
        return resolve_skill_v2(value)
    except HTTPException as exc:
        raise _as_tool_error(exc) from exc


@mcp.tool(
    name="osa_run_mission",
    title="Run an OSA mission",
    description=(
        "Deleguje do app.main.run_mission_v2 -- ta sama ścieżka co REST "
        "POST /api/v2/missions/run. Persystuje misję w tej samej bazie co REST API "
        "i zwraca pełny MissionRunResult; mission_id to result.context.mission_id."
    ),
    annotations=MUTATING_ANNOTATIONS,
)
def osa_run_mission(value: RunMissionV2In) -> dict[str, Any]:
    db = SessionLocal()
    try:
        return run_mission_v2(value, db=db)
    except HTTPException as exc:
        raise _as_tool_error(exc) from exc
    finally:
        db.close()


@mcp.tool(
    name="osa_get_mission",
    title="Get an OSA mission snapshot",
    description=(
        "Deleguje do app.main.get_mission_v2 -- ta sama ścieżka co REST GET "
        "/api/v2/missions/{mission_id}. Read-only odczyt persisted RuntimeMissionV2 "
        "i jej immutable execution events po mission_id."
    ),
    annotations=READ_ONLY_ANNOTATIONS,
)
def osa_get_mission(mission_id: str) -> dict[str, Any]:
    db = SessionLocal()
    try:
        return get_mission_v2(mission_id, db=db)
    except HTTPException as exc:
        raise _as_tool_error(exc) from exc
    finally:
        db.close()


@mcp.tool(
    name="osa_resume_mission",
    title="Resume a waiting OSA mission",
    description=(
        "Deleguje do app.main.resume_mission_v2 -- ta sama ścieżka co REST POST "
        "/api/v2/missions/{mission_id}/resume, łącznie z jej resume lease (optimistic "
        "concurrency) i idempotency replay. actor_id w user_response/approval musi być "
        "'osa' -- ten sam stały principal, do którego zawsze rozstrzyga się "
        "app.main.require_api_key dla każdego wywołania uwierzytelnionego Bearer."
    ),
    annotations=MUTATING_ANNOTATIONS,
)
def osa_resume_mission(
    mission_id: str,
    value: ResumeMissionV2In,
    worker_id: str | None = None,
) -> dict[str, Any]:
    db = SessionLocal()
    try:
        return resume_mission_v2(
            mission_id,
            value,
            principal=_PRINCIPAL,
            worker_id=worker_id or f"mcp-{uuid4()}",
            db=db,
        )
    except HTTPException as exc:
        raise _as_tool_error(exc) from exc
    finally:
        db.close()


@mcp.tool(
    name="osa_runtime_info",
    title="OSA Runtime v2 status",
    description=(
        "Read-only introspekcja współdzielonego RuntimeV2 (app.main.get_runtime_v2) "
        "i jego registry: liczba skillsów/narzędzi, zarejestrowane executory v2, "
        "dopuszczalne stany misji oraz source-of-truth commit, z którego wystartował "
        "ten serwer."
    ),
    annotations=READ_ONLY_ANNOTATIONS,
)
def osa_runtime_info() -> dict[str, Any]:
    try:
        runtime = get_runtime_v2()
    except RuntimeV2Error as exc:
        raise RuntimeError(f"RuntimeV2 nie mógł się zainicjalizować: {exc}") from exc
    return {
        "status": "ok",
        "service": "osa-mcp-access-layer-v1",
        "mode": "READ_ONLY_DELEGATION",
        "source_of_truth": "HazEOskA/osa-execution-force-skills",
        "source_commit_sha": _source_commit_sha(),
        "registry_report": runtime.registry.raport(),
        "registered_executors": sorted(runtime.executors._executors),
        "mission_states": [state.value for state in MissionState],
        "transports": ["stdio", "streamable-http"],
    }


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
    """Fail-closed Bearer auth for the streamable-http MCP transport.

    Stdio transport (``mcp.run()``, the Claude Code default) is not wrapped by
    this: a locally spawned stdio process is trusted by whoever spawned it,
    like any other local MCP server. Only the network-reachable
    streamable-http transport needs a credential, and it reuses the same
    OSA_ACTIONS_API_KEY the REST API already authenticates with.
    """

    def __init__(
        self,
        app: ASGIApp,
        token_provider: Callable[[], str] | None = None,
    ) -> None:
        self.app = app
        self.token_provider = token_provider or (lambda: os.environ.get("OSA_ACTIONS_API_KEY", "").strip())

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
            key.decode("latin-1").lower(): value.decode("latin-1") for key, value in scope.get("headers", [])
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
    "osa_get_mission",
    "osa_resolve_skill",
    "osa_resume_mission",
    "osa_run_mission",
    "osa_runtime_info",
]


if __name__ == "__main__":
    mcp.run()
