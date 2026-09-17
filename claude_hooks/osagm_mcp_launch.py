#!/usr/bin/env python3
"""Fail-closed launcher for the canonical OSA-EXECUTE V3 GODMODE MCP server."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parents[1]
MCP_DIR = PROJECT_DIR / "osa-execute" / "mcp"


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


def _ensure_dependencies(npm: str) -> bool:
    ts_node = MCP_DIR / "node_modules" / ".bin" / ("ts-node.cmd" if os.name == "nt" else "ts-node")
    if ts_node.is_file():
        return True
    install_mode = "ci" if (MCP_DIR / "package-lock.json").is_file() else "install"
    command = [npm, install_mode, "--no-audit", "--no-fund"]
    if install_mode == "ci":
        command.append("--ignore-scripts")
    try:
        completed = subprocess.run(
            command,
            cwd=str(MCP_DIR),
            capture_output=True,
            text=True,
            timeout=300,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        print(f"osagm-mcp-launch: dependency bootstrap failed: {exc}", file=sys.stderr)
        return False
    if completed.returncode != 0:
        detail = (completed.stderr or completed.stdout or "").strip()
        print(f"osagm-mcp-launch: npm bootstrap failed:\n{detail}", file=sys.stderr)
        return False
    return ts_node.is_file()


def main() -> int:
    npm = shutil.which("npm")
    if not npm:
        print("osagm-mcp-launch: npm is required for the V3 MCP server", file=sys.stderr)
        return 1

    source_commit_sha = _source_commit_sha()
    if not source_commit_sha:
        print(
            "osagm-mcp-launch: refusing to start without exact git source provenance",
            file=sys.stderr,
        )
        return 1

    if not _ensure_dependencies(npm):
        return 1

    env = os.environ.copy()
    env["OSA_SOURCE_COMMIT_SHA"] = source_commit_sha
    argv = [npm, "run", "start"]
    os.chdir(MCP_DIR)
    try:
        os.execvpe(npm, argv, env)
    except OSError as exc:
        print(f"osagm-mcp-launch: could not exec npm: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
