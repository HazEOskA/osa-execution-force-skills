#!/usr/bin/env python3
"""Installer for OSA Claude Code host enforcement (user scope).

Copies the stdlib-only adapter scripts to ~/.claude/osa-enforcement/adapter/
and registers PreToolUse / PostToolUse / Stop hooks in ~/.claude/settings.json,
merging into whatever hooks the user already has -- never overwriting or
removing anything OSA did not itself add. Every hook block this installer
adds is recorded verbatim in ~/.claude/osa-enforcement/installed_manifest.json
so `uninstall` can remove exactly those entries and nothing else.

Subcommands: install, verify, uninstall.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import time
from pathlib import Path

ADAPTER_FILES = (
    "osa_gate_state.py",
    "osa_bash_classify.py",
    "osa_pretooluse.py",
    "osa_posttooluse.py",
    "osa_stop.py",
)

MANIFEST_VERSION = 1


def claude_home() -> Path:
    override = os.environ.get("OSA_ENFORCEMENT_CLAUDE_HOME")
    if override:
        return Path(override)
    return Path.home() / ".claude"


def _settings_path(home: Path) -> Path:
    return home / "settings.json"


def _enforcement_dir(home: Path) -> Path:
    return home / "osa-enforcement"


def _adapter_dir(home: Path) -> Path:
    return _enforcement_dir(home) / "adapter"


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


def _planned_hooks(adapter_dir: Path) -> list[tuple[str, str | None, str]]:
    """Returns (event, matcher, command) tuples this installer manages."""
    pretooluse_cmd = f'python3 "{adapter_dir / "osa_pretooluse.py"}"'
    posttooluse_cmd = f'python3 "{adapter_dir / "osa_posttooluse.py"}"'
    stop_cmd = f'python3 "{adapter_dir / "osa_stop.py"}"'
    return [
        ("PreToolUse", "Edit|Write|NotebookEdit|Bash", pretooluse_cmd),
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


def install() -> int:
    home = claude_home()
    home.mkdir(parents=True, exist_ok=True)
    adapter_dir = _adapter_dir(home)
    adapter_dir.mkdir(parents=True, exist_ok=True)

    source_dir = Path(__file__).resolve().parent
    for filename in ADAPTER_FILES:
        shutil.copy2(source_dir / filename, adapter_dir / filename)

    settings_path = _settings_path(home)
    try:
        settings = _load_json(settings_path)
    except json.JSONDecodeError as exc:
        print(f"REFUSING TO INSTALL: {settings_path} is not valid JSON ({exc}); fix or remove it first.")
        return 1
    if not isinstance(settings, dict):
        print(f"REFUSING TO INSTALL: {settings_path} does not contain a JSON object.")
        return 1

    hooks_section = settings.setdefault("hooks", {})
    planned = _planned_hooks(adapter_dir)
    installed_manifest_entries = []
    for event, matcher, command in planned:
        event_list = hooks_section.setdefault(event, [])
        if not isinstance(event_list, list):
            print(f"REFUSING TO INSTALL: settings.json hooks.{event} is not a list.")
            return 1
        if not any(_entry_matches(entry, matcher, command) for entry in event_list):
            event_list.append(_hook_block(command, matcher))
        installed_manifest_entries.append({"event": event, "matcher": matcher, "command": command})

    _atomic_write_json(settings_path, settings)
    _atomic_write_json(
        _manifest_path(home),
        {
            "manifest_version": MANIFEST_VERSION,
            "installed_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "adapter_dir": str(adapter_dir),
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

    report = {"healthy": not problems, "problems": problems, "adapter_dir": str(adapter_dir)}
    print(json.dumps(report, indent=2))
    return 0 if not problems else 1


def uninstall() -> int:
    home = claude_home()
    manifest_path = _manifest_path(home)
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
