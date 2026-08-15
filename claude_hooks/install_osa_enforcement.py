#!/usr/bin/env python3
"""Installer for OSA Claude Code host enforcement (user scope).

Copies the stdlib-only adapter scripts to ~/.claude/osa-enforcement/adapter/
and registers PreToolUse / PostToolUse / Stop hooks in ~/.claude/settings.json,
merging into whatever hooks the user already has -- never overwriting or
removing anything OSA did not itself add. Every hook block this installer
adds is recorded verbatim in ~/.claude/osa-enforcement/installed_manifest.json
so `uninstall` can remove exactly those entries and nothing else.

Bootstrap safety, in order:

    dependency preflight  (resolve a compatible interpreter, install, verify)
      -> stage adapter scripts in a temporary directory
      -> self-check them (each hook really runs, and must exit 0)
      -> atomically swap the staged directory into place
      -> write settings.json LAST
      -> enforcement active

The preflight comes first because activation is irreversible from inside a
session: once PreToolUse is live it denies `pip install`, so an environment
that was never prepared can never repair itself. The installer -- not a
SessionStart hook running after the fact -- is what establishes the
environment. Any failure at any stage leaves the previous state (installed
or not) completely untouched: there is no window where enforcement is
half-wired, and no path to an active-but-broken installation.

Subcommands: install, verify, uninstall.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import osa_bootstrap  # noqa: E402

ADAPTER_FILES = (
    "osa_gate_state.py",
    "osa_bash_classify.py",
    "osa_mcp_tool_classify.py",
    "osa_pretooluse.py",
    "osa_posttooluse.py",
    "osa_stop.py",
)

# (script, benign self-check payload) -- these must round-trip through the
# real hook entrypoint without crashing before install() will activate them.
_SELF_CHECK_PAYLOADS: tuple[tuple[str, dict], ...] = (
    ("osa_pretooluse.py", {"session_id": "osa-install-selfcheck", "tool_name": "Read", "tool_input": {}}),
    (
        "osa_posttooluse.py",
        {
            "session_id": "osa-install-selfcheck",
            "tool_name": "Read",
            "tool_input": {},
            "tool_response": {"ok": True},
        },
    ),
    ("osa_stop.py", {"session_id": "osa-install-selfcheck", "stop_hook_active": False}),
)

MANIFEST_VERSION = 2


def claude_home() -> Path:
    override = os.environ.get("OSA_ENFORCEMENT_CLAUDE_HOME")
    if override:
        return Path(override)
    return Path.home() / ".claude"


def _source_dir() -> Path:
    """Directory the adapter scripts are staged FROM. Overridable so tests
    can point install() at a deliberately-broken copy without touching the
    real claude_hooks/ package."""
    override = os.environ.get("OSA_ENFORCEMENT_SOURCE_DIR")
    if override:
        return Path(override)
    return Path(__file__).resolve().parent


def _settings_path(home: Path) -> Path:
    return home / "settings.json"


def _enforcement_dir(home: Path) -> Path:
    return home / "osa-enforcement"


def _adapter_dir(home: Path) -> Path:
    return _enforcement_dir(home) / "adapter"


def _staging_dir(home: Path) -> Path:
    return _enforcement_dir(home) / ".adapter-staging"


def _manifest_path(home: Path) -> Path:
    return _enforcement_dir(home) / "installed_manifest.json"


def _load_json(path: Path) -> dict:
    if not path.exists():
        return {}
    raw = path.read_text(encoding="utf-8")
    if not raw.strip():
        return {}
    return json.loads(raw)


def _atomic_write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".osa-tmp")
    tmp.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def _hook_block(command: str, matcher: str | None) -> dict:
    block: dict = {"hooks": [{"type": "command", "command": command}]}
    if matcher is not None:
        block["matcher"] = matcher
    return block


def _planned_hooks(adapter_dir: Path, interpreter: str) -> list[tuple[str, str | None, str]]:
    """Returns (event, matcher, command) tuples this installer manages.
    PreToolUse deliberately has NO matcher restriction -- it must see every
    tool call (including MCP tools like mcp__github__*), so the hook
    script's own classification logic decides, not a name-regex filter that
    would silently exempt anything it doesn't literally name.

    The interpreter is the one the preflight resolved and verified, not a
    bare `python3` that may not even satisfy the project's Python floor."""
    pretooluse_cmd = f'"{interpreter}" "{adapter_dir / "osa_pretooluse.py"}"'
    posttooluse_cmd = f'"{interpreter}" "{adapter_dir / "osa_posttooluse.py"}"'
    stop_cmd = f'"{interpreter}" "{adapter_dir / "osa_stop.py"}"'
    return [
        ("PreToolUse", None, pretooluse_cmd),
        ("PostToolUse", None, posttooluse_cmd),
        ("Stop", None, stop_cmd),
    ]


def _entry_matches(entry: dict, matcher: str | None, command: str) -> bool:
    if matcher is not None and entry.get("matcher") != matcher:
        return False
    if matcher is None and "matcher" in entry and entry.get("matcher") not in (None, ""):
        return False
    hooks = entry.get("hooks")
    return isinstance(hooks, list) and any(
        isinstance(item, dict) and item.get("type") == "command" and item.get("command") == command
        for item in hooks
    )


def _stage_adapter_files(source_dir: Path, staging_dir: Path) -> list[str]:
    """Copy ADAPTER_FILES into a fresh staging directory. Returns a list of
    problems (empty on success); never touches the live adapter directory."""
    if staging_dir.exists():
        shutil.rmtree(staging_dir, ignore_errors=True)
    staging_dir.mkdir(parents=True)
    problems: list[str] = []
    for filename in ADAPTER_FILES:
        source = source_dir / filename
        if not source.is_file():
            problems.append(f"missing source adapter file: {filename}")
            continue
        try:
            shutil.copy2(source, staging_dir / filename)
        except OSError as exc:
            problems.append(f"could not stage {filename}: {exc}")
    return problems


def _self_check_staged_adapter(staging_dir: Path, interpreter: str | None = None) -> list[str]:
    """Actually invoke each hook script (from staging, not live) with a
    benign payload and require exit 0. This is what makes 'validate before
    activate' real rather than a paper check."""
    problems: list[str] = []
    for filename, payload in _SELF_CHECK_PAYLOADS:
        script = staging_dir / filename
        if not script.is_file():
            problems.append(f"{filename} missing from staged adapter; cannot self-check")
            continue
        try:
            completed = subprocess.run(
                [interpreter or sys.executable, str(script)],
                input=json.dumps(payload),
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            problems.append(f"{filename} failed to execute during self-check: {exc}")
            continue
        if completed.returncode != 0:
            problems.append(
                f"{filename} self-check exited {completed.returncode}: {completed.stderr.strip()}"
            )
    return problems


def install() -> int:
    # Step 0: prepare and verify the environment BEFORE anything is staged
    # or activated. Enforcement that is live in an environment missing the
    # project's dependencies is a deadlock, not a partial success: the gate
    # denies the very `pip install` that would fix it. Nothing on disk has
    # been touched yet, so a failure here is a clean no-op.
    bootstrap = osa_bootstrap.prepare_environment()
    for action in bootstrap.actions:
        print(f"  preflight: {action}")
    if not bootstrap.ok or not bootstrap.interpreter:
        print("REFUSING TO INSTALL: environment preflight failed; nothing was activated:")
        for problem in bootstrap.problems:
            print(f"  - {problem}")
        return 1
    interpreter = bootstrap.interpreter

    home = claude_home()
    home.mkdir(parents=True, exist_ok=True)
    adapter_dir = _adapter_dir(home)
    staging_dir = _staging_dir(home)
    source_dir = _source_dir()

    # Step 1: stage the adapter scripts somewhere inert -- nothing reads
    # from here yet, so a partial/broken copy can never be half-active.
    problems = _stage_adapter_files(source_dir, staging_dir)
    if problems:
        shutil.rmtree(staging_dir, ignore_errors=True)
        print("REFUSING TO INSTALL: could not stage adapter files:")
        for problem in problems:
            print(f"  - {problem}")
        return 1

    # Step 2: validate the staged copy actually runs before it is ever
    # wired into settings.json.
    problems = _self_check_staged_adapter(staging_dir, interpreter)
    if problems:
        shutil.rmtree(staging_dir, ignore_errors=True)
        print("REFUSING TO INSTALL: adapter self-check failed; nothing was activated:")
        for problem in problems:
            print(f"  - {problem}")
        return 1

    # Step 3: prepare the settings.json merge fully in memory. Nothing on
    # disk changes yet -- a bad existing settings.json aborts cleanly here.
    settings_path = _settings_path(home)
    try:
        settings = _load_json(settings_path)
    except json.JSONDecodeError as exc:
        shutil.rmtree(staging_dir, ignore_errors=True)
        print(f"REFUSING TO INSTALL: {settings_path} is not valid JSON ({exc}); fix or remove it first.")
        return 1
    if not isinstance(settings, dict):
        shutil.rmtree(staging_dir, ignore_errors=True)
        print(f"REFUSING TO INSTALL: {settings_path} does not contain a JSON object.")
        return 1

    hooks_section = settings.setdefault("hooks", {})
    planned = _planned_hooks(adapter_dir, interpreter)
    installed_manifest_entries = []
    for event, matcher, command in planned:
        event_list = hooks_section.setdefault(event, [])
        if not isinstance(event_list, list):
            shutil.rmtree(staging_dir, ignore_errors=True)
            print(f"REFUSING TO INSTALL: settings.json hooks.{event} is not a list.")
            return 1
        if not any(_entry_matches(entry, matcher, command) for entry in event_list):
            event_list.append(_hook_block(command, matcher))
        installed_manifest_entries.append({"event": event, "matcher": matcher, "command": command})

    # Step 4: activate. Swap the validated staging directory into place
    # (single atomic rename), THEN -- and only then -- write settings.json,
    # which is the one file that actually turns enforcement on. If the
    # process dies between these two lines, the adapter directory exists
    # but settings.json doesn't reference it yet, so nothing is gated.
    if adapter_dir.exists():
        shutil.rmtree(adapter_dir)
    os.replace(staging_dir, adapter_dir)

    _atomic_write_json(settings_path, settings)
    _atomic_write_json(
        _manifest_path(home),
        {
            "manifest_version": MANIFEST_VERSION,
            "installed_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "adapter_dir": str(adapter_dir),
            "interpreter": interpreter,
            "bootstrap": bootstrap.as_dict(),
            "hooks": installed_manifest_entries,
        },
    )
    print(f"OSA Claude Code host enforcement installed at {adapter_dir}")
    return 0


def verify() -> int:
    home = claude_home()
    adapter_dir = _adapter_dir(home)
    manifest_path = _manifest_path(home)
    problems = []

    for filename in ADAPTER_FILES:
        if not (adapter_dir / filename).is_file():
            problems.append(f"missing adapter file: {filename}")

    if not manifest_path.is_file():
        problems.append("missing installed_manifest.json")
        manifest = {}
    else:
        try:
            manifest = _load_json(manifest_path)
        except json.JSONDecodeError:
            problems.append("installed_manifest.json is not valid JSON")
            manifest = {}

    settings_path = _settings_path(home)
    try:
        settings = _load_json(settings_path)
    except json.JSONDecodeError:
        problems.append(f"{settings_path} is not valid JSON")
        settings = {}
    hooks_section = settings.get("hooks", {}) if isinstance(settings, dict) else {}

    for entry in manifest.get("hooks", []):
        event = entry.get("event")
        matcher = entry.get("matcher")
        command = entry.get("command")
        event_list = hooks_section.get(event, []) if isinstance(hooks_section, dict) else []
        if not isinstance(event_list, list) or not any(
            _entry_matches(item, matcher, command) for item in event_list
        ):
            problems.append(f"settings.json is missing the registered {event} hook")

    # An installation is only healthy if the environment it was activated
    # into is still usable -- an adapter wired to an interpreter that can no
    # longer import the project's dependencies is exactly the broken state
    # the preflight exists to prevent.
    interpreter = manifest.get("interpreter")
    env_ok, env_problems = osa_bootstrap.verify_environment(interpreter)
    problems.extend(env_problems)

    report = {
        "healthy": not problems,
        "problems": problems,
        "adapter_dir": str(adapter_dir),
        "interpreter": interpreter,
        "environment_healthy": env_ok,
    }
    print(json.dumps(report, indent=2))
    return 0 if not problems else 1


def uninstall() -> int:
    home = claude_home()
    manifest_path = _manifest_path(home)
    staging_dir = _staging_dir(home)
    if staging_dir.exists():
        shutil.rmtree(staging_dir, ignore_errors=True)
    if not manifest_path.is_file():
        print("Nothing to uninstall: no installed_manifest.json found.")
        return 0
    manifest = _load_json(manifest_path)

    settings_path = _settings_path(home)
    if settings_path.is_file():
        settings = _load_json(settings_path)
        hooks_section = settings.get("hooks") if isinstance(settings, dict) else None
        if isinstance(hooks_section, dict):
            for entry in manifest.get("hooks", []):
                event = entry.get("event")
                matcher = entry.get("matcher")
                command = entry.get("command")
                event_list = hooks_section.get(event)
                if not isinstance(event_list, list):
                    continue
                kept = []
                for block in event_list:
                    if not isinstance(block, dict):
                        kept.append(block)
                        continue
                    if matcher is not None and block.get("matcher") != matcher:
                        kept.append(block)
                        continue
                    hook_items = block.get("hooks")
                    if not isinstance(hook_items, list):
                        kept.append(block)
                        continue
                    remaining_items = [
                        item
                        for item in hook_items
                        if not (
                            isinstance(item, dict)
                            and item.get("type") == "command"
                            and item.get("command") == command
                        )
                    ]
                    if remaining_items:
                        new_block = dict(block)
                        new_block["hooks"] = remaining_items
                        kept.append(new_block)
                    # else: this block only ever contained the OSA command -- drop it entirely.
                hooks_section[event] = kept
                if not hooks_section[event]:
                    del hooks_section[event]
            if isinstance(settings.get("hooks"), dict) and not settings["hooks"]:
                del settings["hooks"]
            _atomic_write_json(settings_path, settings)

    adapter_dir = Path(manifest.get("adapter_dir") or _adapter_dir(home))
    if adapter_dir.is_dir() and adapter_dir.name == "adapter":
        shutil.rmtree(adapter_dir, ignore_errors=True)
    state_dir = _enforcement_dir(home) / "state"
    if state_dir.is_dir():
        shutil.rmtree(state_dir, ignore_errors=True)
    manifest_path.unlink(missing_ok=True)
    print("OSA Claude Code host enforcement uninstalled.")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="OSA Claude Code host enforcement installer")
    parser.add_argument("action", choices=["install", "verify", "uninstall"])
    args = parser.parse_args(argv)
    if args.action == "install":
        return install()
    if args.action == "verify":
        return verify()
    return uninstall()


if __name__ == "__main__":
    sys.exit(main())
