"""The bootstrap must not be able to poison its own dependency install.

Background, and the defect this closes: the MCP launcher declared
``SETUPTOOLS_USE_DISTUTILS=stdlib`` (in ``.mcp.json`` and again in the
virtualenv recovery path). That was a workaround for setuptools on Python
below 3.12. This project's floor *is* 3.12, where distutils is gone from the
standard library, and on current setuptools the variable makes
``setuptools.build_meta`` unimportable inside pip's isolated build
environment -- so ``pip install -e .[dev]`` fails, the bootstrap gives up, and
a session can end up with an active PreToolUse gate and no OSA control plane
at all. That is the exact deadlock the enforcement design forbids.

These tests pin the fix from both ends: the variable is not declared anywhere
in the launch configuration, and it is actively stripped from the environment
handed to pip so a host that exports it globally cannot deadlock us either.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

PROJECT_DIR = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROJECT_DIR / "claude_hooks"))

import osa_bootstrap  # noqa: E402
import osa_mcp_launch  # noqa: E402

HOSTILE = "SETUPTOOLS_USE_DISTUTILS"


def test_mcp_configuration_declares_no_build_hostile_environment_variables():
    config = json.loads((PROJECT_DIR / ".mcp.json").read_text(encoding="utf-8"))
    env = config["mcpServers"]["osa"].get("env", {})
    for name in osa_bootstrap._HOSTILE_BUILD_ENV_VARS:
        assert name not in env, f".mcp.json must not declare {name}"


def test_launcher_source_does_not_reintroduce_the_variable():
    source = (PROJECT_DIR / "claude_hooks" / "osa_mcp_launch.py").read_text(encoding="utf-8")
    assert HOSTILE not in source


def test_install_environment_strips_the_hostile_variable(monkeypatch):
    monkeypatch.setenv(HOSTILE, "stdlib")
    environment = osa_bootstrap.install_environment()
    assert HOSTILE not in environment
    # everything else is preserved: this is a scrub, not a sanitized shell
    monkeypatch.setenv("OSA_UNRELATED_MARKER", "kept")
    assert osa_bootstrap.install_environment()["OSA_UNRELATED_MARKER"] == "kept"


def test_install_environment_is_a_no_op_when_the_variable_is_absent(monkeypatch):
    monkeypatch.delenv(HOSTILE, raising=False)
    assert HOSTILE not in osa_bootstrap.install_environment()


def test_pip_is_invoked_with_the_scrubbed_environment(monkeypatch, tmp_path):
    monkeypatch.setenv(HOSTILE, "stdlib")
    captured: dict = {}

    class _Completed:
        returncode = 0
        stdout = ""
        stderr = ""

    def _fake_run(argv, **kwargs):
        captured["argv"] = argv
        captured["env"] = kwargs.get("env")
        return _Completed()

    monkeypatch.setattr(osa_bootstrap.subprocess, "run", _fake_run)
    installed, error = osa_bootstrap.install_dependencies(sys.executable, tmp_path)
    assert installed is True
    assert error == ""
    assert captured["argv"][:5] == [sys.executable, "-m", "pip", "install", "--disable-pip-version-check"]
    assert captured["env"] is not None
    assert HOSTILE not in captured["env"]


def test_the_variable_really_does_break_the_build_backend(monkeypatch):
    """Not a style rule -- the variable is genuinely fatal on this setuptools.

    Run in-process against the interpreter the suite itself uses: with the
    variable set, importing the PEP 517 backend fails, which is exactly what
    pip reports as ``BackendUnavailable: Cannot import 'setuptools.build_meta'``.
    """
    import importlib
    import subprocess

    probe = "import setuptools.build_meta"
    clean = subprocess.run(
        [sys.executable, "-c", probe],
        capture_output=True,
        text=True,
        check=False,
        env=osa_bootstrap.install_environment(),
    )
    assert clean.returncode == 0, clean.stderr

    poisoned_env = dict(osa_bootstrap.install_environment(), **{HOSTILE: "stdlib"})
    poisoned = subprocess.run(
        [sys.executable, "-c", probe],
        capture_output=True,
        text=True,
        check=False,
        env=poisoned_env,
    )
    assert poisoned.returncode != 0, (
        "the workaround variable is harmless on this setuptools; re-check whether "
        "the scrub is still the right fix before relaxing it"
    )
    assert importlib.util.find_spec("setuptools") is not None


def test_recovery_path_still_exists_for_a_distro_owned_interpreter():
    """The venv recovery is the sanctioned escape when a distribution-managed
    interpreter cannot be installed into; removing the env var must not have
    removed it."""
    result = osa_bootstrap.BootstrapResult()
    result.ok = False
    result.interpreter = None
    assert osa_mcp_launch._recover_with_project_venv(result) is result

    already_ok = osa_bootstrap.BootstrapResult()
    already_ok.ok = True
    already_ok.interpreter = sys.executable
    assert osa_mcp_launch._recover_with_project_venv(already_ok) is already_ok


def test_project_virtualenv_is_never_committed():
    tracked = (PROJECT_DIR / ".gitignore").read_text(encoding="utf-8")
    assert ".venv/" in tracked


@pytest.mark.parametrize("module", osa_bootstrap.REQUIRED_MODULES)
def test_every_required_module_imports_under_the_running_interpreter(module):
    import importlib.util

    assert importlib.util.find_spec(module) is not None
