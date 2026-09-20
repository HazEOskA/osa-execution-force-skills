"""Tests for the MCP launcher.

The launcher exists because a silently absent OSA is the worst failure mode in
the whole enforcement design: PreToolUse would deny every mutation while no
sanctioned path existed, and the session would look like OSA was merely strict
rather than not running at all. So the properties that matter here are: it
starts the server on an interpreter that can actually import it, and when it
cannot, it fails loudly and non-zero instead of leaving a dead stdio pipe.
"""

from __future__ import annotations

import sys
from pathlib import Path

HOOKS = Path(__file__).resolve().parents[2] / "claude_hooks"
if str(HOOKS) not in sys.path:
    sys.path.insert(0, str(HOOKS))

import osa_mcp_launch  # noqa: E402


class _Result:
    def __init__(self, ok: bool, interpreter: str | None, problems: list[str] | None = None) -> None:
        self.ok = ok
        self.interpreter = interpreter
        self.problems = problems or []


def test_refuses_to_start_when_no_compatible_interpreter(monkeypatch, capsys):
    monkeypatch.setattr(
        osa_mcp_launch.osa_bootstrap,
        "prepare_environment",
        lambda: _Result(False, None, ["no interpreter satisfies the floor"]),
    )
    exec_called: list[object] = []
    monkeypatch.setattr(osa_mcp_launch.os, "execv", lambda *a: exec_called.append(a))

    assert osa_mcp_launch.main() == 1
    assert exec_called == []
    captured = capsys.readouterr()
    # stdout is the MCP protocol stream; a diagnostic there would corrupt it.
    assert captured.out == ""
    assert "no interpreter satisfies the floor" in captured.err
    assert "refusing to start" in captured.err


def test_reports_a_generic_problem_when_bootstrap_gives_none(monkeypatch, capsys):
    monkeypatch.setattr(
        osa_mcp_launch.osa_bootstrap,
        "prepare_environment",
        lambda: _Result(False, None, []),
    )
    assert osa_mcp_launch.main() == 1
    assert "environment preparation failed" in capsys.readouterr().err


def test_ok_but_missing_interpreter_still_fails_closed(monkeypatch, capsys):
    """ok=True with no interpreter is an inconsistent bootstrap result; it must
    not be read as permission to start."""
    monkeypatch.setattr(
        osa_mcp_launch.osa_bootstrap,
        "prepare_environment",
        lambda: _Result(True, None),
    )
    assert osa_mcp_launch.main() == 1
    assert "refusing to start" in capsys.readouterr().err


def test_serves_in_process_when_already_on_the_right_interpreter(monkeypatch):
    monkeypatch.setattr(
        osa_mcp_launch.osa_bootstrap,
        "prepare_environment",
        lambda: _Result(True, sys.executable),
    )
    exec_called: list[object] = []
    monkeypatch.setattr(osa_mcp_launch.os, "execv", lambda *a: exec_called.append(a))
    chdir_to: list[str] = []
    monkeypatch.setattr(osa_mcp_launch.os, "chdir", lambda path: chdir_to.append(str(path)))

    served: list[bool] = []
    import app.mcp_start as mcp_start

    monkeypatch.setattr(mcp_start, "main_stdio", lambda: served.append(True))

    assert osa_mcp_launch.main() == 0
    assert served == [True], "must serve rather than spawn a copy of itself"
    assert exec_called == []
    assert chdir_to == [str(osa_mcp_launch.PROJECT_DIR)]


def test_reexecs_onto_the_resolved_interpreter(monkeypatch):
    monkeypatch.setattr(
        osa_mcp_launch.osa_bootstrap,
        "prepare_environment",
        lambda: _Result(True, "/opt/other/bin/python3.12"),
    )
    monkeypatch.setattr(osa_mcp_launch.os, "chdir", lambda path: None)
    recorded: list[tuple] = []

    def fake_execv(path, argv):
        recorded.append((path, argv))

    monkeypatch.setattr(osa_mcp_launch.os, "execv", fake_execv)

    osa_mcp_launch.main()
    assert recorded == [("/opt/other/bin/python3.12", ["/opt/other/bin/python3.12", "-m", "app.mcp_start"])]


def test_exec_failure_is_reported_not_swallowed(monkeypatch, capsys):
    monkeypatch.setattr(
        osa_mcp_launch.osa_bootstrap,
        "prepare_environment",
        lambda: _Result(True, "/nonexistent/python"),
    )
    monkeypatch.setattr(osa_mcp_launch.os, "chdir", lambda path: None)

    def boom(path, argv):
        raise OSError("no such file")

    monkeypatch.setattr(osa_mcp_launch.os, "execv", boom)

    assert osa_mcp_launch.main() == 1
    assert "could not exec /nonexistent/python" in capsys.readouterr().err


def test_project_dir_points_at_the_repository_root():
    assert (osa_mcp_launch.PROJECT_DIR / "pyproject.toml").is_file()
    assert (osa_mcp_launch.PROJECT_DIR / "app" / "mcp_start.py").is_file()


def test_mcp_json_keeps_this_launcher_downstream_only():
    """RuntimeV2 remains available, but GODMODE V3 owns the canonical host surface."""
    import json

    config = json.loads((osa_mcp_launch.PROJECT_DIR / ".mcp.json").read_text(encoding="utf-8"))
    servers = config["mcpServers"]

    assert servers["osa"]["args"] == ["claude_hooks/osagm_mcp_launch.py"]
    assert (osa_mcp_launch.PROJECT_DIR / servers["osa"]["args"][0]).is_file()

    runtime_v2 = servers["osa_runtime_v2"]
    assert runtime_v2["args"] == ["claude_hooks/osa_runtime_v2_mcp_launch.py"]
    assert (osa_mcp_launch.PROJECT_DIR / runtime_v2["args"][0]).is_file()


def test_bootstrap_prefers_the_project_virtualenv(tmp_path, monkeypatch):
    """Regression guard for the deadlock this port had to fix.

    Without the project's own virtualenv in the candidate list, a prepared
    machine skips the ready interpreter and attempts a global install, which
    fails on distribution-owned packages and leaves the environment
    half-prepared with enforcement already active.

    Driven against a synthetic project directory rather than this repository's
    real .venv, so the guard holds on any machine instead of quietly skipping
    where the virtualenv happens to be absent.
    """
    import osa_bootstrap

    fake_venv = tmp_path / ".venv" / "bin"
    fake_venv.mkdir(parents=True)
    interpreter = fake_venv / "python"
    interpreter.write_text("#!/bin/sh\n", encoding="utf-8")
    monkeypatch.setattr(osa_bootstrap, "project_dir", lambda: tmp_path)
    monkeypatch.delenv("OSA_ENFORCEMENT_PYTHON_CANDIDATES", raising=False)

    candidates = osa_bootstrap.candidate_interpreters()
    assert candidates[0] == str(interpreter), (
        "the project virtualenv must be probed before any global interpreter"
    )


def test_bootstrap_without_a_virtualenv_still_offers_candidates(tmp_path, monkeypatch):
    """Absence of a virtualenv must not empty the candidate list."""
    import osa_bootstrap

    monkeypatch.setattr(osa_bootstrap, "project_dir", lambda: tmp_path)
    monkeypatch.delenv("OSA_ENFORCEMENT_PYTHON_CANDIDATES", raising=False)
    candidates = osa_bootstrap.candidate_interpreters()
    assert candidates, "an absent virtualenv must not empty the candidate list"
    # sys.executable may itself live in some virtualenv; what must be absent is
    # a candidate from *this* project directory, which has no .venv at all.
    assert all(not item.startswith(str(tmp_path)) for item in candidates)


# --- the sanctioned path must never be gated by the gate ----------------------


def test_osa_control_plane_tools_are_never_gated():
    """Regression guard for a deadlock observed in a live blind session.

    osa_run_mission contains the substring "run" and the generic classifier
    read that as a mutating verb, so the only tool able to open a host action
    was refused because no host action was open. A blind Claude Code session
    correctly found the sanctioned path, called it, and was denied by the very
    gate it was trying to satisfy.
    """
    import osa_mcp_tool_classify as classify
    import osa_pretooluse

    for tool in (
        "mcp__osa__osa_resolve_skill",
        "mcp__osa__osa_run_mission",
        "mcp__osa__osa_get_mission",
        "mcp__osa__osa_resume_mission",
        "mcp__osa__osa_runtime_info",
    ):
        assert classify.is_osa_control_plane_tool(tool), tool
        assert osa_pretooluse.evaluate(tool, {}, "/repo", {}) is None, (
            f"{tool} must be callable with no open host action"
        )


def test_non_osa_mcp_tools_are_still_gated():
    """The allowlist must be exactly the five control-plane tools."""
    import osa_mcp_tool_classify as classify
    import osa_pretooluse

    assert not classify.is_osa_control_plane_tool("mcp__other__osa_run_mission_clone")
    denied = osa_pretooluse.evaluate("mcp__other__create_thing", {}, "/repo", {})
    assert denied is not None
    assert "no active OSA host action" in denied
