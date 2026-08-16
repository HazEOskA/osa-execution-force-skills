#!/usr/bin/env python3
"""Dependency preflight for OSA Claude Code host enforcement.

Enforcement must never be switched on into an environment that cannot run
the project it is guarding. That failure mode is not merely untidy, it is a
deadlock: once PreToolUse is active, `pip install` is itself classified as a
mutating shell command and denied, so a session that starts with missing
dependencies can never repair itself. The only escape would be an external
mechanism -- which is exactly what a SessionStart hook was doing, silently,
*after* activation.

This module moves that work in front of activation, where it belongs:

    resolve a compatible interpreter
      -> install missing dependencies with it
      -> verify the dependencies actually import
      -> (installer continues: stage, self-check, activate, settings LAST)

`python3` is explicitly NOT assumed to satisfy the project's floor -- on a
host whose default `python3` is older than `requires-python`, a compatible
interpreter is discovered and selected instead, and recorded so the hooks
themselves run under it.

stdlib only: this runs before the project's dependencies are guaranteed to
exist, and under whatever interpreter the operator happened to invoke.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

# Fallback floor if pyproject.toml cannot be read; the real value is parsed
# from the project's own `requires-python` so the two can never drift.
DEFAULT_PYTHON_FLOOR = (3, 12)

# Modules that must import under the selected interpreter before enforcement
# is allowed to activate. These are the project's actual runtime + validation
# dependencies -- an environment missing any of them cannot run the gates the
# enforcement system exists to protect.
REQUIRED_MODULES: tuple[str, ...] = ("pytest", "ruff", "mypy", "alembic", "yaml", "mcp")

_REQUIRES_PYTHON_RE = re.compile(r"""requires-python\s*=\s*["']([^"']+)["']""")
_FLOOR_RE = re.compile(r">=\s*(\d+)\.(\d+)")

# Probe executed *inside* a candidate interpreter. Prints one JSON line so the
# caller never has to guess at the candidate's version or module inventory.
_PROBE_SOURCE = """
import importlib.util, json, sys
names = json.loads(sys.argv[1])
missing = [name for name in names if importlib.util.find_spec(name) is None]
print(json.dumps({"version": list(sys.version_info[:3]), "missing": missing}))
"""

_PROBE_TIMEOUT_SECONDS = 30
_INSTALL_TIMEOUT_SECONDS = 900


class BootstrapResult:
    """Outcome of the preflight. `ok` is the only thing install() may act on;
    everything else exists so a failure explains itself."""

    def __init__(self) -> None:
        self.ok: bool = False
        self.interpreter: str | None = None
        self.version: tuple[int, ...] | None = None
        self.floor: tuple[int, int] = DEFAULT_PYTHON_FLOOR
        self.installed: bool = False
        self.problems: list[str] = []
        self.actions: list[str] = []
        self.candidates: list[dict] = []

    def as_dict(self) -> dict:
        return {
            "ok": self.ok,
            "interpreter": self.interpreter,
            "version": ".".join(str(part) for part in self.version) if self.version else None,
            "python_floor": ".".join(str(part) for part in self.floor),
            "required_modules": list(REQUIRED_MODULES),
            "dependencies_installed": self.installed,
            "actions": list(self.actions),
            "problems": list(self.problems),
        }


def project_dir() -> Path:
    """The project whose dependencies must be satisfied. Overridable so tests
    can point the preflight at a fixture tree."""
    override = os.environ.get("OSA_ENFORCEMENT_PROJECT_DIR")
    if override:
        return Path(override)
    return Path(__file__).resolve().parent.parent


def parse_python_floor(pyproject_text: str) -> tuple[int, int]:
    """Read `requires-python` out of pyproject.toml text. Falls back to the
    module default rather than raising -- an unparseable floor must not be
    silently treated as "no floor"."""
    requires = _REQUIRES_PYTHON_RE.search(pyproject_text)
    if not requires:
        return DEFAULT_PYTHON_FLOOR
    floor = _FLOOR_RE.search(requires.group(1))
    if not floor:
        return DEFAULT_PYTHON_FLOOR
    return (int(floor.group(1)), int(floor.group(2)))


def python_floor(directory: Path) -> tuple[int, int]:
    pyproject = directory / "pyproject.toml"
    try:
        return parse_python_floor(pyproject.read_text(encoding="utf-8"))
    except OSError:
        return DEFAULT_PYTHON_FLOOR


def candidate_interpreters() -> list[str]:
    """Interpreters to consider, best-guess first. `python3` is just one
    candidate among several -- never assumed to satisfy the floor."""
    override = os.environ.get("OSA_ENFORCEMENT_PYTHON_CANDIDATES")
    if override:
        return [entry for entry in override.split(os.pathsep) if entry]

    # The project's own virtualenv comes first when it exists. It is the one
    # interpreter that is *already* prepared for this repository, so preferring
    # it makes a re-run on a healthy developer machine a no-op instead of an
    # attempted global install -- which on a distribution-managed system fails
    # on packages pip does not own, leaving the environment half-prepared.
    directory = project_dir()
    ordered: list[str] = []
    for relative in ("bin/python", "Scripts/python.exe"):
        candidate = directory / ".venv" / relative
        if candidate.is_file():
            ordered.append(str(candidate))
    ordered.append(sys.executable)
    for name in ("python3", "python"):
        found = shutil.which(name)
        if found:
            ordered.append(found)
    # Explicit minor versions, newest first, from PATH and the usual prefixes.
    for minor in range(20, 11, -1):
        name = f"python3.{minor}"
        found = shutil.which(name)
        if found:
            ordered.append(found)
        for prefix in ("/usr/local/bin", "/usr/bin"):
            path = Path(prefix) / name
            if path.is_file():
                ordered.append(str(path))

    seen: set[str] = set()
    unique: list[str] = []
    for entry in ordered:
        if entry and entry not in seen:
            seen.add(entry)
            unique.append(entry)
    return unique


def probe_interpreter(executable: str) -> dict | None:
    """Ask a candidate interpreter for its version and which REQUIRED_MODULES
    it is missing. Returns None if it cannot be executed at all."""
    try:
        completed = subprocess.run(
            [executable, "-c", _PROBE_SOURCE, json.dumps(list(REQUIRED_MODULES))],
            capture_output=True,
            text=True,
            timeout=_PROBE_TIMEOUT_SECONDS,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if completed.returncode != 0:
        return None
    try:
        parsed = json.loads(completed.stdout.strip().splitlines()[-1])
    except (json.JSONDecodeError, IndexError):
        return None
    version = parsed.get("version")
    missing = parsed.get("missing")
    if not isinstance(version, list) or not isinstance(missing, list):
        return None
    return {
        "executable": executable,
        "version": tuple(int(part) for part in version),
        "missing": [str(name) for name in missing],
    }


def meets_floor(version: tuple[int, ...], floor: tuple[int, int]) -> bool:
    return tuple(version[:2]) >= floor


# Variables that must never reach pip's isolated build environment. Selecting
# stdlib distutils was a workaround for setuptools on Python < 3.12; distutils
# no longer exists in the stdlib at this project's floor, and on current
# setuptools the variable makes `setuptools.build_meta` unimportable -- which
# fails the bootstrap and would strand an already-active gate with no control
# plane. Scrubbed here so a host that exports it globally cannot deadlock us.
_HOSTILE_BUILD_ENV_VARS: tuple[str, ...] = ("SETUPTOOLS_USE_DISTUTILS",)


def install_environment() -> dict[str, str]:
    """Environment for the pip subprocess, with known-hostile variables removed."""
    environment = dict(os.environ)
    for name in _HOSTILE_BUILD_ENV_VARS:
        environment.pop(name, None)
    return environment


def install_dependencies(executable: str, directory: Path) -> tuple[bool, str]:
    """Install the project (with dev extras) using the selected interpreter."""
    try:
        completed = subprocess.run(
            [
                executable,
                "-m",
                "pip",
                "install",
                "--disable-pip-version-check",
                "-e",
                ".[dev]",
            ],
            cwd=str(directory),
            capture_output=True,
            text=True,
            timeout=_INSTALL_TIMEOUT_SECONDS,
            check=False,
            env=install_environment(),
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return False, f"pip install could not be executed: {exc}"
    if completed.returncode != 0:
        tail = (completed.stderr or completed.stdout or "").strip().splitlines()
        return False, "\n".join(tail[-8:]) or f"pip install exited {completed.returncode}"
    return True, ""


def prepare_environment() -> BootstrapResult:
    """Resolve a compatible interpreter, install what is missing, then verify.

    Returns a result whose `ok` is True only when a single interpreter both
    meets the project's Python floor and can import every required module.
    Anything short of that must leave enforcement inactive.
    """
    result = BootstrapResult()
    directory = project_dir()
    result.floor = python_floor(directory)
    floor_text = ".".join(str(part) for part in result.floor)

    probes: list[dict] = []
    for executable in candidate_interpreters():
        probe = probe_interpreter(executable)
        if probe is not None:
            probes.append(probe)
    result.candidates = [
        {
            "executable": probe["executable"],
            "version": ".".join(str(part) for part in probe["version"]),
            "missing": probe["missing"],
            "meets_floor": meets_floor(probe["version"], result.floor),
        }
        for probe in probes
    ]

    if not probes:
        result.problems.append("no usable Python interpreter could be probed")
        return result

    compatible = [probe for probe in probes if meets_floor(probe["version"], result.floor)]
    if not compatible:
        best = max(probes, key=lambda probe: probe["version"])
        found = ".".join(str(part) for part in best["version"])
        result.problems.append(
            f"no interpreter satisfying the project's Python floor (>={floor_text}) was found; "
            f"the newest candidate was {best['executable']} ({found}). "
            "Create a virtualenv on a compatible interpreter and re-run the installer with it."
        )
        return result

    # Prefer an interpreter that is already fully prepared: re-running the
    # installer on a healthy machine must be an idempotent no-op, never a
    # gratuitous reinstall.
    ready = next((probe for probe in compatible if not probe["missing"]), None)
    if ready is not None:
        result.ok = True
        result.interpreter = ready["executable"]
        result.version = ready["version"]
        result.actions.append(
            f"environment already prepared: {ready['executable']} "
            f"({'.'.join(str(part) for part in ready['version'])}) satisfies >={floor_text} "
            "and imports every required module"
        )
        return result

    selected = compatible[0]
    result.interpreter = selected["executable"]
    result.version = selected["version"]
    selected_text = ".".join(str(part) for part in selected["version"])
    if selected["executable"] != sys.executable:
        result.actions.append(
            f"default interpreter did not satisfy >={floor_text}; "
            f"selected {selected['executable']} ({selected_text}) instead"
        )
    result.actions.append(
        f"installing missing dependencies ({', '.join(selected['missing'])}) with {selected['executable']}"
    )

    installed, error = install_dependencies(selected["executable"], directory)
    if not installed:
        result.problems.append(f"dependency installation failed with {selected['executable']}: {error}")
        return result
    result.installed = True

    # Verification is a separate step from installation on purpose: a pip run
    # that exits 0 is not evidence that the modules import.
    reprobe = probe_interpreter(selected["executable"])
    if reprobe is None:
        result.problems.append(
            f"{selected['executable']} could not be re-probed after dependency installation"
        )
        return result
    if reprobe["missing"]:
        result.problems.append(
            "dependencies still missing after installation with "
            f"{selected['executable']}: {', '.join(reprobe['missing'])}"
        )
        return result
    if not meets_floor(reprobe["version"], result.floor):
        result.problems.append(
            f"{selected['executable']} does not satisfy the project's Python floor (>={floor_text})"
        )
        return result

    result.ok = True
    result.version = reprobe["version"]
    result.actions.append("dependency verification passed after installation")
    return result


def verify_environment(executable: str | None) -> tuple[bool, list[str]]:
    """Read-only health check for an already-installed enforcement setup.
    Never installs anything -- `verify` must report reality, not change it."""
    problems: list[str] = []
    if not executable:
        return False, ["no interpreter recorded for this installation"]
    floor = python_floor(project_dir())
    floor_text = ".".join(str(part) for part in floor)
    probe = probe_interpreter(executable)
    if probe is None:
        return False, [f"recorded interpreter {executable} could not be probed"]
    if not meets_floor(probe["version"], floor):
        found = ".".join(str(part) for part in probe["version"])
        problems.append(f"recorded interpreter {executable} is {found}, below the floor >={floor_text}")
    if probe["missing"]:
        problems.append(f"required modules missing under {executable}: {', '.join(probe['missing'])}")
    return not problems, problems
