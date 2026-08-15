"""Launch the OSA MCP server under a Python that can actually import it.

`.mcp.json` is read by the host agent, not by us, and the only interpreter a
host can be relied on to have is whatever `python3` resolves to. That is
frequently older than the project's `requires-python` -- on this repository's
own container `python3` is 3.11 while the floor is 3.12 -- so wiring
`.mcp.json` straight to `python3 -m app.mcp_start` produces an MCP server that
never starts, and an agent that silently has no OSA tools at all.

A silently absent OSA is the worst possible failure mode here: enforcement
would deny every mutation while offering no sanctioned path, and the session
would look like OSA was "too strict" rather than "not running".

So this launcher is stdlib-only and runs under any Python: it reuses
osa_bootstrap's interpreter resolution -- the same logic the enforcement
installer uses, so the two can never disagree -- and re-execs the real server
on the interpreter that was actually verified to import it.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_DIR / "claude_hooks"))

import osa_bootstrap  # noqa: E402


def main() -> int:
    result = osa_bootstrap.prepare_environment()
    if not result.ok or not result.interpreter:
        # Fail loudly on stderr. MCP stdio treats stdout as protocol, so a
        # diagnostic there would corrupt the stream; a non-zero exit lets the
        # host report the server as failed instead of hanging on a dead pipe.
        for problem in result.problems or ["environment preparation failed"]:
            print(f"osa-mcp-launch: {problem}", file=sys.stderr)
        print(
            "osa-mcp-launch: refusing to start the OSA MCP server on an interpreter that cannot import it.",
            file=sys.stderr,
        )
        return 1

    interpreter = result.interpreter
    if os.path.realpath(interpreter) == os.path.realpath(sys.executable):
        # Already on the right interpreter: import and serve in-process rather
        # than spawning a copy of ourselves.
        os.chdir(PROJECT_DIR)
        from app.mcp_start import main_stdio

        main_stdio()
        return 0

    os.chdir(PROJECT_DIR)
    argv = [interpreter, "-m", "app.mcp_start"]
    try:
        os.execv(interpreter, argv)
    except OSError as exc:  # pragma: no cover - exec only fails on a broken path
        print(f"osa-mcp-launch: could not exec {interpreter}: {exc}", file=sys.stderr)
        return 1
    return 0  # pragma: no cover - unreachable after a successful execv


if __name__ == "__main__":
    raise SystemExit(main())
