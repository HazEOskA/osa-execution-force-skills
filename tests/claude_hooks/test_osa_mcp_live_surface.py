"""The MCP control plane, proven by talking to a real server process.

Everything else about the OSA surface is checked in-process. This test starts
the launcher exactly the way `.mcp.json` does -- a subprocess speaking JSON-RPC
over stdio -- and completes a real MCP handshake. It is the difference between
"the module defines five tools" and "a host that launches this gets five
tools", which is the property the enforcement design depends on: an active
PreToolUse gate with no reachable control plane is a deadlock.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

PROJECT_DIR = Path(__file__).resolve().parents[2]
LAUNCHER = PROJECT_DIR / "claude_hooks" / "osa_mcp_launch.py"

EXPECTED_TOOLS = [
    "osa_get_mission",
    "osa_resolve_skill",
    "osa_resume_mission",
    "osa_run_mission",
    "osa_runtime_info",
]


@pytest.fixture
def server(tmp_path: Path):
    env = dict(os.environ)
    env["OSA_DATABASE_URL"] = f"sqlite:///{tmp_path / 'mcp.db'}"
    process = subprocess.Popen(
        [sys.executable, str(LAUNCHER)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env=env,
        cwd=str(PROJECT_DIR),
    )
    try:
        yield process
    finally:
        process.terminate()
        try:
            process.wait(timeout=15)
        except subprocess.TimeoutExpired:  # pragma: no cover - only on a wedged child
            process.kill()


def _send(process: subprocess.Popen, message: dict) -> None:
    assert process.stdin is not None
    process.stdin.write(json.dumps(message) + "\n")
    process.stdin.flush()


def _receive(process: subprocess.Popen) -> dict:
    assert process.stdout is not None
    line = process.stdout.readline()
    assert line, "MCP server closed stdout without answering"
    return json.loads(line)


def _handshake(process: subprocess.Popen) -> dict:
    _send(
        process,
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2025-06-18",
                "capabilities": {},
                "clientInfo": {"name": "osa-test-probe", "version": "1"},
            },
        },
    )
    response = _receive(process)
    _send(process, {"jsonrpc": "2.0", "method": "notifications/initialized"})
    return response


def test_a_launched_server_completes_the_mcp_handshake(server):
    response = _handshake(server)
    assert response["id"] == 1
    assert "capabilities" in response["result"]
    assert response["result"]["capabilities"]["tools"] is not None


def test_a_launched_server_exposes_exactly_the_five_osa_tools(server):
    _handshake(server)
    _send(server, {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
    listed = _receive(server)
    names = sorted(tool["name"] for tool in listed["result"]["tools"])
    assert names == EXPECTED_TOOLS
    assert len(names) == 5, "the OSA control plane is exactly five tools, no more"


def test_the_control_plane_answers_a_real_tool_call(server):
    _handshake(server)
    _send(
        server,
        {
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {"name": "osa_runtime_info", "arguments": {}},
        },
    )
    answered = _receive(server)
    assert answered["id"] == 3
    assert answered["result"].get("isError") in (None, False)
