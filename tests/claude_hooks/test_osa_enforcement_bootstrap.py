"""Tests for the installer's dependency preflight.

The defect these close: enforcement could be activated into an environment
that could not run the project. That is a deadlock rather than a degraded
mode -- an active PreToolUse gate classifies `pip install` as a mutating
shell command and denies it, so the session cannot repair itself, and the
only thing that ever established the environment was a SessionStart hook
running *after* activation (and failing silently when the default `python3`
was older than the project's floor).

So the preflight is tested as an ordering guarantee, not just a check:
dependencies are resolved, installed and verified BEFORE settings.json --
the file that actually turns enforcement on -- is written at all.

Candidate interpreters are injected as shims rather than mocked, so the
installer runs its real subprocess paths end to end. Each shim answers the
version/module probe from a JSON state file, records whether pip was
invoked (and what existed on disk when it was), and delegates anything else
to the real interpreter so the adapter self-check still runs for real.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

HOOKS_DIR = Path(__file__).resolve().parents[2] / "claude_hooks"

_SHIM_TEMPLATE = """#!{python}
import json
import os
import sys

STATE = {state!r}


def load():
    with open(STATE, encoding="utf-8") as handle:
        return json.load(handle)


def store(data):
    with open(STATE, "w", encoding="utf-8") as handle:
        json.dump(data, handle)


argv = sys.argv[1:]
state = load()

# Version / module probe: `python -c <src> <json-names>`.
if argv and argv[0] == "-c":
    print(json.dumps({{"version": state["version"], "missing": state["missing"]}}))
    raise SystemExit(0)

# Dependency installation.
if argv[:2] == ["-m", "pip"]:
    state["pip_calls"] = state.get("pip_calls", 0) + 1
    state["settings_existed_at_install"] = os.path.exists(state["settings_path"])
    state["adapter_existed_at_install"] = os.path.exists(state["adapter_path"])
    if state.get("install_fails"):
        store(state)
        sys.stderr.write("simulated dependency installation failure\\n")
        raise SystemExit(1)
    state["missing"] = list(state.get("install_leaves_missing") or [])
    store(state)
    raise SystemExit(0)

# Anything else (the adapter self-check) runs on the real interpreter.
os.execv(state["real"], [state["real"]] + argv)
"""


def _make_shim(
    tmp_path: Path,
    name: str,
    *,
    version: tuple[int, int, int],
    missing: list[str],
    settings_path: Path,
    adapter_path: Path,
    install_fails: bool = False,
    install_leaves_missing: list[str] | None = None,
) -> tuple[Path, Path]:
    """Returns (shim executable, shim state file)."""
    directory = tmp_path / "shims"
    directory.mkdir(exist_ok=True)
    state_path = directory / f"{name}.state.json"
    state_path.write_text(
        json.dumps(
            {
                "version": list(version),
                "missing": list(missing),
                "real": sys.executable,
                "pip_calls": 0,
                "install_fails": install_fails,
                "install_leaves_missing": install_leaves_missing or [],
                "settings_path": str(settings_path),
                "adapter_path": str(adapter_path),
            }
        ),
        encoding="utf-8",
    )
    shim_source = _SHIM_TEMPLATE.format(python=sys.executable, state=str(state_path))
    if os.name == "nt":
        body_path = directory / f"{name}.py"
        body_path.write_text(shim_source, encoding="utf-8", newline="\n")
        shim_path = directory / f"{name}.cmd"
        shim_path.write_text(
            f'@echo off\n"{sys.executable}" "{body_path}" %*\n',
            encoding="utf-8",
            newline="\r\n",
        )
    else:
        shim_path = directory / name
        shim_path.write_text(shim_source, encoding="utf-8", newline="\n")
        shim_path.chmod(0o755)
    return shim_path, state_path


@pytest.fixture
def home(tmp_path: Path) -> Path:
    fake_home = tmp_path / "claude-home"
    fake_home.mkdir()
    return fake_home


def _paths(home: Path) -> tuple[Path, Path, Path, Path]:
    return (
        home / "settings.json",
        home / "osa-enforcement" / "adapter",
        home / "osa-enforcement" / ".adapter-staging",
        home / "osa-enforcement" / "installed_manifest.json",
    )


def _install(home: Path, candidates: list[Path], action: str = "install") -> subprocess.CompletedProcess:
    env = os.environ.copy()
    env["OSA_ENFORCEMENT_CLAUDE_HOME"] = str(home)
    env["OSA_ENFORCEMENT_PYTHON_CANDIDATES"] = os.pathsep.join(str(entry) for entry in candidates)
    return subprocess.run(
        [sys.executable, str(HOOKS_DIR / "install_osa_enforcement.py"), action],
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )


def _assert_nothing_activated(home: Path) -> None:
    settings, adapter, staging, manifest = _paths(home)
    assert not settings.exists(), "settings.json must not be written when the preflight fails"
    assert not adapter.exists(), "no adapter may be left behind"
    assert not staging.exists(), "no staging directory may be left behind"
    assert not manifest.exists(), "no manifest may be left behind"


def _state(state_path: Path) -> dict:
    return json.loads(state_path.read_text(encoding="utf-8"))


# --------------------------------------------------------------------------
# Interpreter resolution -- `python3` is never assumed to be 3.12
# --------------------------------------------------------------------------


def test_incompatible_default_python_is_detected_before_activation(home, tmp_path):
    settings, adapter, _, _ = _paths(home)
    old, old_state = _make_shim(
        tmp_path,
        "python3-old",
        version=(3, 11, 15),
        missing=[],
        settings_path=settings,
        adapter_path=adapter,
    )

    result = _install(home, [old])

    assert result.returncode == 1, result.stdout
    assert "REFUSING TO INSTALL" in result.stdout
    assert "3.12" in result.stdout
    _assert_nothing_activated(home)
    # An interpreter below the floor must never be asked to install anything.
    assert _state(old_state)["pip_calls"] == 0


def test_compatible_interpreter_is_selected_when_default_is_too_old(home, tmp_path):
    settings, adapter, _, manifest = _paths(home)
    old, old_state = _make_shim(
        tmp_path,
        "python3-old",
        version=(3, 11, 15),
        missing=[],
        settings_path=settings,
        adapter_path=adapter,
    )
    new, _ = _make_shim(
        tmp_path,
        "python3-new",
        version=(3, 12, 3),
        missing=[],
        settings_path=settings,
        adapter_path=adapter,
    )

    result = _install(home, [old, new])

    assert result.returncode == 0, result.stdout + result.stderr
    recorded = json.loads(manifest.read_text(encoding="utf-8"))
    assert recorded["interpreter"] == str(new)
    # The hooks themselves must run under the verified interpreter, not a
    # bare `python3` that may not even satisfy the floor.
    hook_commands = [entry["command"] for entry in recorded["hooks"]]
    assert all(command.startswith(f'"{new}"') for command in hook_commands), hook_commands
    assert _state(old_state)["pip_calls"] == 0


# --------------------------------------------------------------------------
# Install-then-verify, strictly before settings.json
# --------------------------------------------------------------------------


def test_missing_dependencies_are_installed_before_settings_are_activated(home, tmp_path):
    settings, adapter, _, manifest = _paths(home)
    shim, shim_state = _make_shim(
        tmp_path,
        "python3-bare",
        version=(3, 12, 3),
        missing=["mcp", "alembic"],
        settings_path=settings,
        adapter_path=adapter,
    )

    result = _install(home, [shim])

    assert result.returncode == 0, result.stdout + result.stderr
    state = _state(shim_state)
    assert state["pip_calls"] == 1
    assert state["missing"] == []
    # The ordering guarantee, observed from inside the install itself:
    # neither the adapter nor settings.json existed yet when dependencies
    # were installed.
    assert state["settings_existed_at_install"] is False
    assert state["adapter_existed_at_install"] is False
    assert settings.exists()
    recorded = json.loads(manifest.read_text(encoding="utf-8"))
    assert recorded["bootstrap"]["dependencies_installed"] is True
    assert recorded["bootstrap"]["ok"] is True


def test_dependency_verification_is_separate_from_installation(home, tmp_path):
    # pip exits 0 but the modules still do not import. A zero exit code is
    # not evidence; the post-install verification must catch this.
    settings, adapter, _, _ = _paths(home)
    shim, shim_state = _make_shim(
        tmp_path,
        "python3-lying-pip",
        version=(3, 12, 3),
        missing=["mcp"],
        settings_path=settings,
        adapter_path=adapter,
        install_leaves_missing=["mcp"],
    )

    result = _install(home, [shim])

    assert result.returncode == 1, result.stdout
    assert "REFUSING TO INSTALL" in result.stdout
    assert "mcp" in result.stdout
    assert _state(shim_state)["pip_calls"] == 1
    _assert_nothing_activated(home)


# --------------------------------------------------------------------------
# Failure leaves enforcement inactive and the previous state untouched
# --------------------------------------------------------------------------


def test_failed_dependency_install_leaves_enforcement_inactive(home, tmp_path):
    settings, adapter, _, _ = _paths(home)
    shim, shim_state = _make_shim(
        tmp_path,
        "python3-broken-pip",
        version=(3, 12, 3),
        missing=["mcp", "yaml"],
        settings_path=settings,
        adapter_path=adapter,
        install_fails=True,
    )

    result = _install(home, [shim])

    assert result.returncode == 1, result.stdout
    assert "REFUSING TO INSTALL" in result.stdout
    assert _state(shim_state)["pip_calls"] == 1
    _assert_nothing_activated(home)


def test_settings_json_is_unchanged_when_bootstrap_fails(home, tmp_path):
    settings, adapter, _, _ = _paths(home)
    original = json.dumps(
        {
            "theme": "dark",
            "hooks": {"PreToolUse": [{"matcher": "Bash", "hooks": [{"type": "command", "command": "mine"}]}]},
        },
        indent=2,
    )
    settings.write_text(original, encoding="utf-8")
    shim, _ = _make_shim(
        tmp_path,
        "python3-broken-pip",
        version=(3, 12, 3),
        missing=["mcp"],
        settings_path=settings,
        adapter_path=adapter,
        install_fails=True,
    )

    assert _install(home, [shim]).returncode == 1
    assert settings.read_text(encoding="utf-8") == original


def test_bootstrap_failure_leaves_no_half_installed_adapter(home, tmp_path):
    settings, adapter, staging, manifest = _paths(home)
    shim, _ = _make_shim(
        tmp_path,
        "python3-broken-pip",
        version=(3, 12, 3),
        missing=["mcp"],
        settings_path=settings,
        adapter_path=adapter,
        install_fails=True,
    )

    assert _install(home, [shim]).returncode == 1

    assert not adapter.exists()
    assert not staging.exists()
    assert not manifest.exists()
    enforcement_dir = home / "osa-enforcement"
    assert not enforcement_dir.exists() or not any(enforcement_dir.iterdir())


def test_no_compatible_interpreter_anywhere_refuses_cleanly(home, tmp_path):
    settings, adapter, _, _ = _paths(home)
    shims = [
        _make_shim(
            tmp_path,
            f"python3-old-{minor}",
            version=(3, minor, 0),
            missing=[],
            settings_path=settings,
            adapter_path=adapter,
        )[0]
        for minor in (9, 10, 11)
    ]

    result = _install(home, shims)

    assert result.returncode == 1
    assert "Python floor" in result.stdout
    _assert_nothing_activated(home)


# --------------------------------------------------------------------------
# Idempotence
# --------------------------------------------------------------------------


def test_already_prepared_environment_is_idempotent(home, tmp_path):
    settings, adapter, _, _ = _paths(home)
    shim, shim_state = _make_shim(
        tmp_path,
        "python3-ready",
        version=(3, 12, 3),
        missing=[],
        settings_path=settings,
        adapter_path=adapter,
    )

    first = _install(home, [shim])
    assert first.returncode == 0, first.stdout + first.stderr
    settings_after_first = settings.read_text(encoding="utf-8")

    second = _install(home, [shim])
    assert second.returncode == 0, second.stdout + second.stderr

    # No reinstall, no duplicated hook registrations, no settings churn.
    assert _state(shim_state)["pip_calls"] == 0
    assert settings.read_text(encoding="utf-8") == settings_after_first
    registered = json.loads(settings_after_first)["hooks"]
    for event in ("PreToolUse", "PostToolUse", "Stop"):
        assert len(registered[event]) == 1, event

    verify = _install(home, [shim], action="verify")
    assert verify.returncode == 0, verify.stdout
    report = json.loads(verify.stdout)
    assert report["healthy"] is True
    assert report["environment_healthy"] is True
    assert report["interpreter"] == str(shim)


def test_verify_reports_an_environment_that_degraded_after_install(home, tmp_path):
    settings, adapter, _, _ = _paths(home)
    shim, shim_state = _make_shim(
        tmp_path,
        "python3-degrading",
        version=(3, 12, 3),
        missing=[],
        settings_path=settings,
        adapter_path=adapter,
    )
    assert _install(home, [shim]).returncode == 0

    # Something removed a dependency after activation.
    state = _state(shim_state)
    state["missing"] = ["mcp"]
    shim_state.write_text(json.dumps(state), encoding="utf-8")

    verify = _install(home, [shim], action="verify")
    assert verify.returncode == 1
    report = json.loads(verify.stdout)
    assert report["healthy"] is False
    assert report["environment_healthy"] is False
    assert any("mcp" in problem for problem in report["problems"])


# --------------------------------------------------------------------------
# SessionStart is advisory, not the activation mechanism
# --------------------------------------------------------------------------


PROJECT_DIR = Path(__file__).resolve().parents[2]
SESSION_START = PROJECT_DIR / ".claude" / "hooks" / "session-start.sh"


def _run_session_start(home: Path, candidates: list[Path]) -> subprocess.CompletedProcess:
    env = os.environ.copy()
    env["CLAUDE_PROJECT_DIR"] = str(PROJECT_DIR)
    env["OSA_ENFORCEMENT_CLAUDE_HOME"] = str(home)
    env["OSA_ENFORCEMENT_PYTHON_CANDIDATES"] = os.pathsep.join(str(entry) for entry in candidates)
    bash = "bash"
    if os.name == "nt":
        git = shutil.which("git")
        git_bash = Path(git).resolve().parents[1] / "bin" / "bash.exe" if git else None
        if git_bash is not None and git_bash.is_file():
            bash = str(git_bash)
    return subprocess.run([bash, str(SESSION_START)], capture_output=True, text=True, env=env, check=False)


def test_session_start_never_activates_enforcement(home, tmp_path):
    settings, adapter, _, manifest = _paths(home)
    shim, _ = _make_shim(
        tmp_path,
        "python3-ready",
        version=(3, 12, 3),
        missing=[],
        settings_path=settings,
        adapter_path=adapter,
    )

    result = _run_session_start(home, [shim])

    assert result.returncode == 0, result.stderr
    # Even on a perfectly healthy environment, SessionStart writes nothing:
    # activation is the installer's job and only the installer's.
    assert not settings.exists()
    assert not adapter.exists()
    assert not manifest.exists()


def test_failed_session_start_leaves_no_active_but_broken_installation(home, tmp_path):
    settings, adapter, _, manifest = _paths(home)
    broken, _ = _make_shim(
        tmp_path,
        "python3-broken-pip",
        version=(3, 12, 3),
        missing=["mcp"],
        settings_path=settings,
        adapter_path=adapter,
        install_fails=True,
    )

    result = _run_session_start(home, [broken])

    # A failing health check must surface as a message, never as a wedged
    # session and never as a half-activated installation.
    assert result.returncode == 0, result.stderr
    assert "NOT healthy" in result.stdout
    _assert_nothing_activated(home)


def test_session_start_reports_an_incompatible_default_python_instead_of_failing_silently(home, tmp_path):
    settings, adapter, _, _ = _paths(home)
    old, _ = _make_shim(
        tmp_path,
        "python3-old",
        version=(3, 11, 15),
        missing=[],
        settings_path=settings,
        adapter_path=adapter,
    )

    result = _run_session_start(home, [old])

    assert result.returncode == 0
    assert "NOT healthy" in result.stdout
    assert "3.12" in result.stdout
    _assert_nothing_activated(home)
