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

If dependency installation against a distribution-managed compatible Python
fails, the launcher performs one isolated recovery path before giving up: it
creates the repository-local `.venv` with that same compatible interpreter,
installs the project there, verifies imports again, and only then starts MCP.
This happens before Claude receives any tool call, so PreToolUse cannot deadlock
that bootstrap. The virtualenv is gitignored and becomes the preferred
candidate on every later launch.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_DIR / "claude_hooks"))

import osa_bootstrap  # noqa: E402


def _venv_python() -> Path | None:
    """Return the project virtualenv interpreter when creation produced one."""
    for relative in ("bin/python", "Scripts/python.exe"):
        candidate = PROJECT_DIR / ".venv" / relative
        if candidate.is_file():
            return candidate
    return None


def _recover_with_project_venv(result: osa_bootstrap.BootstrapResult) -> osa_bootstrap.BootstrapResult:
    """Recover only when bootstrap found a compatible interpreter but could not
    prepare it in-place.

    Distribution-managed Python installations may expose packages owned by the
    OS package manager. `pip install -e .[dev]` can then fail while trying to
    replace one of those packages (for example a package without pip RECORD
    metadata). Installing into a fresh project-local virtualenv avoids touching
    the global interpreter and is the sanctioned recovery path for MCP startup.
    """
    if result.ok or not result.interpreter:
        return result

    base = result.interpreter
    floor = result.floor
    base_probe = osa_bootstrap.probe_interpreter(base)
    if base_probe is None or not osa_bootstrap.meets_floor(base_probe["version"], floor):
        return result

    try:
        created = subprocess.run(
            [base, "-m", "venv", str(PROJECT_DIR / ".venv")],
            cwd=str(PROJECT_DIR),
            capture_output=True,
            text=True,
            timeout=180,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        result.problems.append(f"project virtualenv creation failed with {base}: {exc}")
        return result
    if created.returncode != 0:
        tail = (created.stderr or created.stdout or "").strip().splitlines()
        detail = "\n".join(tail[-8:]) or f"venv exited {created.returncode}"
        result.problems.append(f"project virtualenv creation failed with {base}: {detail}")
        return result

    interpreter = _venv_python()
    if interpreter is None:
        result.problems.append("project virtualenv was created without a usable Python interpreter")
        return result

    # Preserve the compatibility workaround used by .mcp.json, but make the
    # fallback self-contained for hosts that launch this module directly.
    os.environ.setdefault("SETUPTOOLS_USE_DISTUTILS", "stdlib")
    installed, error = osa_bootstrap.install_dependencies(str(interpreter), PROJECT_DIR)
    if not installed:
        result.problems.append(f"dependency installation failed in project virtualenv: {error}")
        return result

    probe = osa_bootstrap.probe_interpreter(str(interpreter))
    if probe is None:
        result.problems.append("project virtualenv could not be probed after installation")
        return result
    if not osa_bootstrap.meets_floor(probe["version"], floor):
        result.problems.append("project virtualenv interpreter does not satisfy the Python floor")
        return result
    if probe["missing"]:
        result.problems.append(
            "project virtualenv still misses required modules after installation: "
            + ", ".join(probe["missing"])
        )
        return result

    recovered = osa_bootstrap.BootstrapResult()
    recovered.ok = True
    recovered.interpreter = str(interpreter)
    recovered.version = probe["version"]
    recovered.floor = floor
    recovered.installed = True
    recovered.candidates = list(result.candidates)
    recovered.actions = [
        *result.actions,
        f"global environment preparation failed; created isolated project virtualenv with {base}",
        "dependency verification passed inside project virtualenv",
    ]
    return recovered


def main() -> int:
    result = osa_bootstrap.prepare_environment()
    if not result.ok and result.interpreter:
        result = _recover_with_project_venv(result)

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
