from __future__ import annotations

import asyncio
import importlib
import runpy
from types import SimpleNamespace

import jwt
import pytest

from app import chatgpt_oauth as oauth

VALID_ENV = {
    "OSA_OAUTH_ISSUER_URL": "https://idp.example.com",
    "OSA_OAUTH_RESOURCE_URL": "https://runtime.example.com/mcp",
    "OSA_OAUTH_JWKS_URL": "https://idp.example.com/.well-known/jwks.json",
    "OSA_OAUTH_AUDIENCE": "https://runtime.example.com/mcp",
    "OSA_OAUTH_REQUIRED_SCOPES": "osa.runtime,osa.read",
    "OSA_OAUTH_ALGORITHMS": "RS256",
}


def _config() -> oauth.OAuthResourceConfig:
    config = oauth.load_oauth_config(VALID_ENV, required=True)
    assert config is not None
    return config


def _clear_oauth_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in (
        "OSA_OAUTH_ISSUER_URL",
        "OSA_OAUTH_RESOURCE_URL",
        "OSA_OAUTH_JWKS_URL",
        "OSA_OAUTH_AUDIENCE",
        "OSA_OAUTH_REQUIRED_SCOPES",
        "OSA_OAUTH_ALGORITHMS",
    ):
        monkeypatch.delenv(name, raising=False)


def test_oauth_config_contract_and_security_schemes() -> None:
    assert oauth.load_oauth_config({}) is None
    with pytest.raises(RuntimeError, match="wymaga"):
        oauth.load_oauth_config({}, required=True)
    with pytest.raises(RuntimeError, match="Niepełna"):
        oauth.load_oauth_config({"OSA_OAUTH_ISSUER_URL": "https://idp.example.com"})

    invalid = dict(VALID_ENV)
    invalid["OSA_OAUTH_ISSUER_URL"] = "http://idp.example.com"
    with pytest.raises(RuntimeError, match="HTTPS"):
        oauth.load_oauth_config(invalid, required=True)

    invalid = dict(VALID_ENV)
    invalid["OSA_OAUTH_JWKS_URL"] = "https://user:pass@idp.example.com/jwks"
    with pytest.raises(RuntimeError, match="niedozwolone"):
        oauth.load_oauth_config(invalid, required=True)

    invalid = dict(VALID_ENV)
    invalid["OSA_OAUTH_REQUIRED_SCOPES"] = " , "
    with pytest.raises(RuntimeError, match="nie może być puste"):
        oauth.load_oauth_config(invalid, required=True)

    invalid = dict(VALID_ENV)
    invalid["OSA_OAUTH_ALGORITHMS"] = "HS256"
    with pytest.raises(RuntimeError, match="niedozwolony algorytm"):
        oauth.load_oauth_config(invalid, required=True)

    minimum = {
        "OSA_OAUTH_ISSUER_URL": "https://idp.example.com/",
        "OSA_OAUTH_RESOURCE_URL": "https://runtime.example.com/mcp/",
        "OSA_OAUTH_JWKS_URL": "https://idp.example.com/jwks/",
    }
    config = oauth.load_oauth_config(minimum, required=True)
    assert config is not None
    assert config.issuer_url == "https://idp.example.com"
    assert config.resource_url == "https://runtime.example.com/mcp"
    assert config.jwks_url == "https://idp.example.com/jwks"
    assert config.audience == config.resource_url
    assert config.required_scopes == ("osa.runtime",)
    assert config.algorithms == ("RS256",)

    settings = config.auth_settings()
    assert str(settings.issuer_url) == config.issuer_url
    assert str(settings.resource_server_url) == config.resource_url
    assert settings.required_scopes == ["osa.runtime"]

    assert oauth.oauth_security_schemes(None) == [{"type": "noauth"}]
    assert oauth.oauth_security_schemes(config) == [{"type": "oauth2", "scopes": ["osa.runtime"]}]


def test_extract_scopes_accepts_oauth_claim_shapes() -> None:
    assert oauth.extract_scopes({"scope": "osa.runtime osa.read"}) == ("osa.runtime", "osa.read")
    assert oauth.extract_scopes({"scp": "osa.runtime,osa.read"}) == ("osa.runtime", "osa.read")
    assert oauth.extract_scopes({"scp": ["osa.runtime", "osa.read", ""]}) == (
        "osa.runtime",
        "osa.read",
    )
    assert oauth.extract_scopes({}) == ()


def test_jwt_verifier_decode_and_claim_policy(monkeypatch: pytest.MonkeyPatch) -> None:
    config = _config()
    verifier = oauth.OidcJwtTokenVerifier(config)

    monkeypatch.setattr(
        verifier._jwks,
        "get_signing_key_from_jwt",
        lambda token: SimpleNamespace(key="PUBLIC-KEY"),
    )
    decoded = {
        "iss": config.issuer_url,
        "aud": config.audience,
        "exp": 2_000_000_000,
        "sub": "osa-user",
        "scope": "osa.runtime osa.read",
    }
    decode_calls: list[tuple[object, ...]] = []

    def fake_decode(*args, **kwargs):
        decode_calls.append((args, kwargs))
        return decoded

    monkeypatch.setattr(oauth.jwt, "decode", fake_decode)
    assert verifier._decode("signed.jwt") == decoded
    assert decode_calls
    assert decode_calls[0][1]["audience"] == config.audience
    assert decode_calls[0][1]["issuer"] == config.issuer_url
    assert decode_calls[0][1]["options"] == {"require": ["iss", "aud", "exp"]}

    monkeypatch.setattr(oauth.jwt, "decode", lambda *args, **kwargs: ["not", "an", "object"])
    with pytest.raises(jwt.InvalidTokenError, match="payload"):
        verifier._decode("signed.jwt")

    monkeypatch.setattr(verifier, "_decode", lambda token: decoded)
    access = asyncio.run(verifier.verify_token("signed.jwt"))
    assert access is not None
    assert access.client_id == "osa-user"
    assert access.subject == "osa-user"
    assert access.resource == config.resource_url
    assert access.scopes == ["osa.runtime", "osa.read"]
    assert access.expires_at == 2_000_000_000
    assert access.claims == {"iss": config.issuer_url}

    assert asyncio.run(verifier.verify_token("")) is None

    monkeypatch.setattr(verifier, "_decode", lambda token: {**decoded, "scope": "osa.runtime"})
    assert asyncio.run(verifier.verify_token("missing-scope")) is None

    monkeypatch.setattr(verifier, "_decode", lambda token: {**decoded, "exp": "later"})
    assert asyncio.run(verifier.verify_token("bad-exp")) is None

    no_identity = dict(decoded)
    no_identity.pop("sub")
    monkeypatch.setattr(verifier, "_decode", lambda token: no_identity)
    assert asyncio.run(verifier.verify_token("no-identity")) is None

    azp_claims = {**decoded, "sub": 123, "azp": "chatgpt-client"}
    monkeypatch.setattr(verifier, "_decode", lambda token: azp_claims)
    access = asyncio.run(verifier.verify_token("azp"))
    assert access is not None
    assert access.client_id == "chatgpt-client"
    assert access.subject is None

    monkeypatch.setattr(
        verifier,
        "_decode",
        lambda token: (_ for _ in ()).throw(jwt.InvalidTokenError("bad token")),
    )
    assert asyncio.run(verifier.verify_token("invalid")) is None


def test_plugin_local_surface_and_fail_closed_http(monkeypatch: pytest.MonkeyPatch) -> None:
    _clear_oauth_env(monkeypatch)
    import app.chatgpt_plugin as plugin

    plugin = importlib.reload(plugin)
    assert plugin._oauth_config is None
    assert plugin._tool_meta() == {"securitySchemes": [{"type": "noauth"}]}
    assert plugin._tool_meta({"x": 1}) == {
        "securitySchemes": [{"type": "noauth"}],
        "x": 1,
    }

    monkeypatch.setattr(plugin, "core_resolve_skill", lambda value: {"value": value})
    marker = object()
    assert plugin.osa_resolve_skill(marker) == {"value": marker}

    monkeypatch.setattr(plugin, "core_run_mission", lambda value: {"run": value})
    assert plugin.osa_run_mission(marker) == {"run": marker}

    monkeypatch.setattr(plugin, "core_get_mission", lambda mission_id: {"id": mission_id})
    assert plugin.osa_get_mission("mission-1") == {"id": "mission-1"}

    resume_calls: list[tuple[object, ...]] = []
    monkeypatch.setattr(
        plugin,
        "core_resume_mission",
        lambda mission_id, value, worker_id: (
            resume_calls.append((mission_id, value, worker_id)) or {"resumed": mission_id}
        ),
    )
    assert plugin.osa_resume_mission("mission-1", marker, "worker-1") == {"resumed": "mission-1"}
    assert resume_calls[-1] == ("mission-1", marker, "worker-1")
    assert plugin.osa_resume_mission("mission-2", marker) == {"resumed": "mission-2"}
    assert str(resume_calls[-1][2]).startswith("chatgpt-")

    info = {
        "status": "ok",
        "source_of_truth": "HazEOskA/osa-execution-force-skills",
        "source_commit_sha": "abc123",
        "extra": True,
    }
    monkeypatch.setattr(plugin, "core_runtime_info", lambda: info)
    assert plugin.osa_runtime_info() == info
    dashboard = plugin.osa_runtime_dashboard()
    assert dashboard["status"] == "ok"
    assert dashboard["source_commit_sha"] == "abc123"
    assert dashboard["runtime"] == info
    assert dashboard["authority"]["verification"] == "RuntimeV2"
    assert len(dashboard["tools"]) == 5

    with pytest.raises(RuntimeError, match="zablokowany bez OAuth"):
        plugin.build_http_app()

    sent: list[dict] = []

    async def receive() -> dict:
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message: dict) -> None:
        sent.append(message)

    sentinel = plugin.OAuthConfigurationRequiredApp()
    asyncio.run(
        sentinel(
            {"type": "http", "method": "GET", "path": "/mcp", "headers": []},
            receive,
            send,
        )
    )
    assert sent[0]["status"] == 503
    sent.clear()
    asyncio.run(sentinel({"type": "websocket"}, receive, send))
    assert sent == []

    migration_calls: list[str] = []
    monkeypatch.setattr(plugin, "uruchom_migracje", lambda: migration_calls.append("migrate"))
    monkeypatch.setattr(plugin.mcp, "run", lambda: migration_calls.append("run"))
    plugin.main_stdio()
    assert migration_calls == ["migrate", "run"]


def test_plugin_oauth_http_build_and_entrypoint(monkeypatch: pytest.MonkeyPatch) -> None:
    for name, value in VALID_ENV.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setenv("OSA_MCP_EXPECTED_HOST", "runtime.example.com")
    monkeypatch.setenv("OSA_MCP_ALLOWED_HOSTS", "runtime.example.com")

    import app.chatgpt_plugin as plugin

    plugin = importlib.reload(plugin)
    assert plugin._oauth_config is not None
    assert plugin._tool_meta()["securitySchemes"] == [
        {"type": "oauth2", "scopes": ["osa.runtime", "osa.read"]}
    ]
    assert plugin.build_http_app() is not None

    calls: list[object] = []
    monkeypatch.setattr(plugin, "uruchom_migracje", lambda: calls.append("migrate"))
    monkeypatch.setattr(plugin, "build_http_app", lambda: "HTTP-APP")
    monkeypatch.setattr(plugin.uvicorn, "run", lambda app, **kwargs: calls.append((app, kwargs)))
    plugin.main_http()
    assert calls[0] == "migrate"
    assert calls[1][0] == "HTTP-APP"
    assert calls[1][1]["host"] == "0.0.0.0"


def test_plugin_module_main_executes_stdio(monkeypatch: pytest.MonkeyPatch) -> None:
    _clear_oauth_env(monkeypatch)
    calls: list[str] = []
    import app.chatgpt_plugin as plugin
    import app.start

    monkeypatch.setattr(app.start, "uruchom_migracje", lambda: calls.append("migrate"))
    monkeypatch.setattr(plugin.MCPServer, "run", lambda self: calls.append("run"))
    runpy.run_module("app.chatgpt_plugin", run_name="__main__")
    assert calls == ["migrate", "run"]
