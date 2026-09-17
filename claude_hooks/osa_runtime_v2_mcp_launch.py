#!/usr/bin/env python3
"""Launch RuntimeV2 MCP with exact source-commit provenance."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parents[1]
LEGACY_LAUNCHER = PROJECT_DIR / "claude_hooks" / "osa_mcp_launch.py"


def _source_commit_sha() -> str | None:
    try:
        completed = subprocess.run(
            ["git", "-C", str(PROJECT_DIR), "rev-parse", "HEAD"],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if completed.returncode != 0:
        return None
    value = completed.stdout.strip()
    return value or None


def main() -> int:
    source_commit_sha = _source_commit_sha()
    if not source_commit_sha:
        print(
            "osa-runtime-v2-mcp-launch: refusing to start without exact git source provenance",
            file=sys.stderr,
        )
        return 1

    env = os.environ.copy()
    env["OSA_SOURCE_COMMIT_SHA"] = source_commit_sha
    argv = [sys.executable, str(LEGACY_LAUNCHER)]
    try:
        os.execve(sys.executable, argv, env)
    except OSError as exc:
        print(f"osa-runtime-v2-mcp-launch: could not exec legacy launcher: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
