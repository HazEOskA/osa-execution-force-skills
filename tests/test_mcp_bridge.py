from __future__ import annotations

import asyncio

from starlette.responses import JSONResponse
from starlette.testclient import TestClient

from app.mcp_server import (
    BearerAuthMiddleware,
    mcp,
    osa_get_skill,
    osa_list_skills,
    osa_registry_report,
    osa_status,
)


def test_mcp_tool_surface_is_explicitly_read_only() -> None:
    tools = asyncio.run(mcp.list_tools())
    assert {tool.name for tool in tools} == {
        "osa_status",
        "osa_list_skills",
        "osa_get_skill",
        "osa_registry_report",
    }
    for tool in tools:
        assert tool.annotations is not None
        assert tool.annotations.read_only_hint is True
        assert tool.annotations.destructive_hint is False
        assert tool.annotations.idempotent_hint is True
        assert tool.annotations.open_world_hint is False


def test_tools_read_canonical_registry() -> None:
    status = osa_status()
    assert status["status"] == "ok"
    assert status["mode"] == "READ_ONLY"
    assert status["source_of_truth"] == "HazEOskA/osa-execution-force-skills"
    assert status["skill_count"] > 0

    skills = osa_list_skills()
    assert skills
    assert isinstance(osa_get_skill("backend.platform-engineering"), dict)
    assert isinstance(osa_registry_report(), dict)


def _ok_app():
    async def app(scope, receive, send):
        response = JSONResponse({"ok": True})
        await response(scope, receive, send)

    return app


def test_mcp_auth_is_fail_closed_without_server_secret() -> None:
    client = TestClient(BearerAuthMiddleware(_ok_app(), token_provider=lambda: ""))
    response = client.get("/mcp")
    assert response.status_code == 503


def test_mcp_auth_rejects_missing_and_wrong_bearer_token() -> None:
    client = TestClient(BearerAuthMiddleware(_ok_app(), token_provider=lambda: "correct-secret"))
    assert client.get("/mcp").status_code == 401
    assert client.get("/mcp", headers={"Authorization": "Bearer wrong-secret"}).status_code == 401


def test_mcp_auth_accepts_correct_bearer_token() -> None:
    client = TestClient(BearerAuthMiddleware(_ok_app(), token_provider=lambda: "correct-secret"))
    response = client.get("/mcp", headers={"Authorization": "Bearer correct-secret"})
    assert response.status_code == 200
    assert response.json() == {"ok": True}
