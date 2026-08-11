"""Focused tests for app.mcp_server (OSA MCP Access Layer V1).

Every osa_* tool is a thin delegation to app.main's existing v2 REST functions
and to the shared RuntimeV2 singleton. These tests pin exactly that: each MCP
tool call must be equivalent to calling the underlying app.main function
directly, and the module must not invent any mission-state logic of its own.
"""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from starlette.applications import Starlette
from starlette.responses import PlainTextResponse
from starlette.routing import Route
from starlette.testclient import TestClient

import app.mcp_server as mcp_server
import app.mcp_start as mcp_start
from app.main import (
    Base,
    ResolveSkillV2In,
    ResumeMissionV2In,
    RunMissionV2In,
    RuntimeUserResponseV2In,
    get_runtime_v2,
    resolve_skill_v2,
)
from app.mcp_server import (
    BearerAuthMiddleware,
    mcp,
    osa_get_mission,
    osa_resolve_skill,
    osa_resume_mission,
    osa_run_mission,
    osa_runtime_info,
)
from app.runtime_v2.contracts import RoutingAction
from app.runtime_v2.engine import RuntimeV2Error

# Reused verbatim from test_resolver_recovery_metamorphic.py -- a sentence
# already pinned there as a deterministic ABSTAIN against the real registry,
# so resume/run coverage here does not depend on guessing router vocabulary.
ABSTAIN_TASK = "What does testing.strategy actually mean as a name for this kind of capability?"


@pytest.fixture
def isolated_db(monkeypatch: pytest.MonkeyPatch) -> Iterator[sessionmaker]:
    """Point app.mcp_server's SessionLocal at a private, throwaway database.

    The real app.main.SessionLocal is a process-wide global bound to whatever
    OSA_DATABASE_URL was set at import time; reusing it here would leak state
    across tests and across the real REST API. Monkeypatching the name inside
    app.mcp_server (not app.main) is enough because the tool functions look
    SessionLocal up as a module global at call time.
    """
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    session_factory = sessionmaker(bind=engine, expire_on_commit=False)
    monkeypatch.setattr(mcp_server, "SessionLocal", session_factory)
    yield session_factory
    Base.metadata.drop_all(engine)


def test_exactly_five_osa_tools_are_registered() -> None:
    tools = asyncio.run(mcp.list_tools())
    names = sorted(tool.name for tool in tools)
    assert names == sorted(
        [
            "osa_resolve_skill",
            "osa_run_mission",
            "osa_get_mission",
            "osa_resume_mission",
            "osa_runtime_info",
        ]
    )


def test_osa_runtime_info_delegates_to_shared_runtime_v2_registry() -> None:
    info = osa_runtime_info()
    expected_report = get_runtime_v2().registry.raport()

    assert info["mode"] == "READ_ONLY_DELEGATION"
    assert info["registry_report"] == expected_report
    assert "PLANNED" in info["mission_states"]
    assert "COMPLETED" in info["mission_states"]
    assert set(info["transports"]) == {"stdio", "streamable-http"}


def test_osa_resolve_skill_matches_direct_runtime_v2_resolve() -> None:
    payload = ResolveSkillV2In(task=ABSTAIN_TASK)

    via_tool = osa_resolve_skill(payload)
    via_direct = resolve_skill_v2(ResolveSkillV2In(task=ABSTAIN_TASK))

    assert via_tool == via_direct
    assert via_tool["routing_action"] == RoutingAction.ABSTAIN.value
    assert via_tool["selected_starting_skills"] == []


def test_osa_run_mission_persists_and_osa_get_mission_reads_it_back(isolated_db: sessionmaker) -> None:
    run_result = osa_run_mission(RunMissionV2In(task=ABSTAIN_TASK))

    assert run_result["state"] == "WAITING_FOR_USER"
    mission_id = run_result["context"]["mission_id"]

    fetched = osa_get_mission(mission_id)

    assert fetched["mission_id"] == mission_id
    assert fetched["state"] == "WAITING_FOR_USER"
    assert fetched["mission_version"] == 1
    assert fetched["original_intent"] == ABSTAIN_TASK
    assert len(fetched["events"]) == len(run_result["events"])


def test_osa_get_mission_unknown_id_raises_with_404(isolated_db: sessionmaker) -> None:
    with pytest.raises(RuntimeError, match="404"):
        osa_get_mission(str(uuid4()))


def test_osa_resume_mission_matches_direct_engine_resume_semantics(isolated_db: sessionmaker) -> None:
    run_result = osa_run_mission(RunMissionV2In(task=ABSTAIN_TASK))
    mission_id = run_result["context"]["mission_id"]
    question_id = run_result["context"]["open_questions"][0]["id"]

    resumed = osa_resume_mission(
        mission_id,
        ResumeMissionV2In(
            expected_mission_version=1,
            expected_execution_id=run_result["context"]["execution_id"],
            idempotency_key=f"test-resume-{uuid4()}",
            user_response=RuntimeUserResponseV2In(
                actor_id="osa",
                answers={question_id: "still nothing concrete or executable here"},
            ),
        ),
    )

    assert resumed["mission_version"] == 2
    assert resumed["resume"]["duplicate"] is False
    # Router abstains again on the equally-unresolvable clarification, so the
    # mission chains into a second WAITING_FOR_USER rather than completing --
    # this pins that resume genuinely re-entered RuntimeV2.run(), it does not
    # assert an outcome the MCP layer invented itself.
    assert resumed["state"] == "WAITING_FOR_USER"

    persisted = osa_get_mission(mission_id)
    assert persisted["mission_version"] == 2
    assert persisted["state"] == "WAITING_FOR_USER"


def test_osa_resume_mission_wrong_principal_actor_id_is_rejected(isolated_db: sessionmaker) -> None:
    run_result = osa_run_mission(RunMissionV2In(task=ABSTAIN_TASK))
    mission_id = run_result["context"]["mission_id"]
    question_id = run_result["context"]["open_questions"][0]["id"]

    with pytest.raises(RuntimeError, match="403"):
        osa_resume_mission(
            mission_id,
            ResumeMissionV2In(
                expected_mission_version=1,
                expected_execution_id=run_result["context"]["execution_id"],
                idempotency_key=f"test-resume-{uuid4()}",
                user_response=RuntimeUserResponseV2In(
                    actor_id="someone-else",
                    answers={question_id: "irrelevant"},
                ),
            ),
        )


def test_stdio_protocol_call_tool_matches_direct_call() -> None:
    """Prove the @mcp.tool() wiring itself works end to end, not just the bare function."""

    async def _call() -> dict:
        result = await mcp.call_tool("osa_runtime_info", {})
        return result

    result = asyncio.run(_call())
    assert result.is_error is False
    assert result.structured_content["mode"] == "READ_ONLY_DELEGATION"


def test_bearer_middleware_rejects_when_key_unconfigured() -> None:
    async def downstream(scope, receive, send):
        await PlainTextResponse("should not reach here")(scope, receive, send)

    protected = BearerAuthMiddleware(downstream, token_provider=lambda: "")
    starlette_app = Starlette(routes=[Route("/mcp", endpoint=protected)])
    client = TestClient(starlette_app)

    response = client.get("/mcp")
    assert response.status_code == 503


def test_bearer_middleware_rejects_missing_and_wrong_token() -> None:
    async def downstream(scope, receive, send):
        await PlainTextResponse("ok")(scope, receive, send)

    protected = BearerAuthMiddleware(downstream, token_provider=lambda: "correct-secret")
    starlette_app = Starlette(routes=[Route("/mcp", endpoint=protected)])
    client = TestClient(starlette_app)

    no_header = client.get("/mcp")
    assert no_header.status_code == 401

    wrong_token = client.get("/mcp", headers={"Authorization": "Bearer nope"})
    assert wrong_token.status_code == 401


def test_bearer_middleware_accepts_correct_token() -> None:
    async def downstream(scope, receive, send):
        await PlainTextResponse("ok")(scope, receive, send)

    protected = BearerAuthMiddleware(downstream, token_provider=lambda: "correct-secret")
    starlette_app = Starlette(routes=[Route("/mcp", endpoint=protected)])
    client = TestClient(starlette_app)

    response = client.get("/mcp", headers={"Authorization": "Bearer correct-secret"})
    assert response.status_code == 200
    assert response.text == "ok"


def test_bearer_middleware_passes_through_non_http_scopes() -> None:
    """Lifespan/websocket scopes must bypass Bearer auth entirely (line 243-245)."""
    seen = []

    async def downstream(scope, receive, send):
        seen.append(scope["type"])

    protected = BearerAuthMiddleware(downstream, token_provider=lambda: "correct-secret")

    asyncio.run(protected({"type": "lifespan"}, None, None))

    assert seen == ["lifespan"]


def test_osa_resolve_skill_converts_http_exception_to_runtime_error(monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(_value):
        raise HTTPException(status_code=500, detail="runtime unavailable")

    monkeypatch.setattr(mcp_server, "resolve_skill_v2", boom)

    with pytest.raises(RuntimeError, match="500"):
        osa_resolve_skill(ResolveSkillV2In(task=ABSTAIN_TASK))


def test_osa_run_mission_converts_http_exception_to_runtime_error(
    isolated_db: sessionmaker, monkeypatch: pytest.MonkeyPatch
) -> None:
    def boom(_value, db):
        raise HTTPException(status_code=500, detail="runtime unavailable")

    monkeypatch.setattr(mcp_server, "run_mission_v2", boom)

    with pytest.raises(RuntimeError, match="500"):
        osa_run_mission(RunMissionV2In(task=ABSTAIN_TASK))


def test_osa_runtime_info_converts_runtime_v2_error(monkeypatch: pytest.MonkeyPatch) -> None:
    def boom():
        raise RuntimeV2Error("registry is broken")

    monkeypatch.setattr(mcp_server, "get_runtime_v2", boom)

    with pytest.raises(RuntimeError, match="RuntimeV2 nie mógł się zainicjalizować"):
        osa_runtime_info()


def test_main_stdio_runs_migrations_then_starts_mcp_over_stdio(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[str] = []
    monkeypatch.setattr(mcp_start, "uruchom_migracje", lambda: calls.append("migrate"))
    monkeypatch.setattr(mcp, "run", lambda: calls.append("mcp.run"))

    mcp_start.main_stdio()

    assert calls == ["migrate", "mcp.run"]


def test_main_http_runs_migrations_then_starts_uvicorn(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple] = []
    monkeypatch.setattr(mcp_start, "uruchom_migracje", lambda: calls.append(("migrate",)))
    monkeypatch.setattr(
        mcp_start.uvicorn, "run", lambda target, **kwargs: calls.append(("uvicorn.run", target, kwargs))
    )
    monkeypatch.setenv("OSA_MCP_BIND_HOST", "0.0.0.0")
    monkeypatch.setenv("OSA_MCP_PORT", "9999")

    mcp_start.main_http()

    assert calls[0] == ("migrate",)
    assert calls[1][0] == "uvicorn.run"
    assert calls[1][1] == "app.mcp_server:app"
    assert calls[1][2]["host"] == "0.0.0.0"
    assert calls[1][2]["port"] == 9999
