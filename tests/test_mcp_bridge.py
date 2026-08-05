from __future__ import annotations

import asyncio

import pytest
from starlette.responses import JSONResponse
from starlette.testclient import TestClient

from app import mcp_server, mcp_start
from app.mcp_server import (
    BearerAuthMiddleware,
    mcp,
    osa_get_skill,
    osa_list_skills,
    osa_registry_report,
    osa_status,
)
from app.registry_compiler import RegistryError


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


def test_tools_read_canonical_registry(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OSA_SOURCE_COMMIT_SHA", "1234567890abcdef")
    status = osa_status()
    assert status["status"] == "ok"
    assert status["mode"] == "READ_ONLY"
    assert status["source_of_truth"] == "HazEOskA/osa-execution-force-skills"
    assert status["source_commit_sha"] == "1234567890abcdef"
    assert status["skill_count"] > 0

    skills = osa_list_skills()
    assert skills
    assert isinstance(osa_get_skill("backend.platform-engineering"), dict)
    assert isinstance(osa_registry_report(), dict)


def test_status_marks_unknown_source_sha(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("OSA_SOURCE_COMMIT_SHA", raising=False)
    assert osa_status()["source_commit_sha"] == "UNKNOWN"


def test_registry_failure_is_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    def fail_compile():
        raise RegistryError("uszkodzony manifest")

    monkeypatch.setattr(mcp_server, "compile_registry", fail_compile)
    with pytest.raises(RuntimeError, match="Registry jest niepoprawne"):
        osa_status()


def test_unknown_skill_is_reported() -> None:
    with pytest.raises(ValueError, match="Nie znaleziono skilla"):
        osa_get_skill("skill.ktory.nie.istnieje")


def test_transport_security_reads_explicit_allowlists(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OSA_MCP_ALLOWED_HOSTS", "skills.osatechgpt.dev,localhost:*")
    monkeypatch.setenv("OSA_MCP_ALLOWED_ORIGINS", "https://skills.osatechgpt.dev")
    settings = mcp_server.transport_security()
    assert settings.enable_dns_rebinding_protection is True
    assert settings.allowed_hosts == ["skills.osatechgpt.dev", "localhost:*"]
    assert settings.allowed_origins == ["https://skills.osatechgpt.dev"]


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


def test_mcp_entrypoint_uses_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    recorded: dict[str, object] = {}

    def fake_run(app: str, **kwargs: object) -> None:
        recorded["app"] = app
        recorded.update(kwargs)

    monkeypatch.setenv("OSA_MCP_BIND_HOST", "127.0.0.2")
    monkeypatch.setenv("OSA_MCP_PORT", "9864")
    monkeypatch.setenv("OSA_FORWARDED_ALLOW_IPS", "10.0.0.1")
    monkeypatch.setattr(mcp_start.uvicorn, "run", fake_run)

    mcp_start.main()

    assert recorded == {
        "app": "app.mcp_server:app",
        "host": "127.0.0.2",
        "port": 9864,
        "proxy_headers": True,
        "forwarded_allow_ips": "10.0.0.1",
    }
