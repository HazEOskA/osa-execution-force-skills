from __future__ import annotations

import argparse
import json
import os
import platform
import shlex
import shutil
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from time import perf_counter
from typing import Any

# Running this file directly makes ``scripts/`` sys.path[0]. Bind imports to
# the checkout that owns the evaluator so an unrelated editable installation
# cannot impersonate the runtime under test.
REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
if str(REPOSITORY_ROOT) not in sys.path:
    sys.path.insert(0, str(REPOSITORY_ROOT))

from app.runtime_v2.contracts import MissionContext  # noqa: E402
from app.runtime_v2.engine import RuntimeV2  # noqa: E402

TASK = "Create a test strategy for natural-language routing and verify every completion claim"
REQUIREMENTS = [
    "natural-language intent selects a capability without caller-provided skill IDs",
    "completion requires mechanically verified evidence",
]


def _runtime_probe() -> dict[str, Any]:
    started = perf_counter()
    result = RuntimeV2().run(
        MissionContext(
            goal="Prove the in-process OSA Runtime v2 behavioral host path",
            original_intent=TASK,
            requirements=REQUIREMENTS,
        )
    )
    duration_ms = (perf_counter() - started) * 1000
    behavioral_pass = bool(
        result.state.value == "COMPLETED"
        and result.resolution.selected_starting_skills == ["testing.strategy"]
        and result.context.completed_skills == ["testing.strategy", "audit.anti-shortcut"]
        and result.evidence
        and all(result.completion_checks.values())
    )
    return {
        "host": "OSA Runtime",
        "availability": "AVAILABLE",
        "behavioral_integration": "MECHANICALLY_VERIFIED" if behavioral_pass else "FAILED",
        "reason": "In-process RuntimeV2 authority jest importowalne i wykonało rzeczywisty graph."
        if behavioral_pass
        else "In-process RuntimeV2 nie spełniło mechanicznego pass rule.",
        "natural_language_request": TASK,
        "exact_command": "RuntimeV2.run(MissionContext(original_intent=<TASK>))",
        "exit_code": 0 if behavioral_pass else 1,
        "duration_ms": duration_ms,
        "pass_fail_rule": (
            "COMPLETED + testing.strategy resolved + two native skills completed + all evidence gates true"
        ),
        "selected_capabilities": result.resolution.capability_paths,
        "selected_skills": result.resolution.selected_starting_skills,
        "observable_result": {
            "completed_skills": result.context.completed_skills,
            "known_fact_keys": sorted(result.context.known_facts),
            "completion_checks": result.completion_checks,
        },
        "evidence": [item.model_dump(mode="json") for item in result.evidence],
        "execution_trace": [item.model_dump(mode="json") for item in result.events],
        "raw_result": result.model_dump(mode="json"),
    }


def _cli_probe() -> dict[str, Any]:
    command = [
        sys.executable,
        "-m",
        "app.cli",
        "run-mission-v2",
        TASK,
        "--goal",
        "Prove the actual repository CLI behavioral bridge",
    ]
    for requirement in REQUIREMENTS:
        command.extend(["--requirement", requirement])
    started = perf_counter()
    completed = subprocess.run(
        command,
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    duration_ms = (perf_counter() - started) * 1000
    try:
        raw_result = json.loads(completed.stdout)
    except json.JSONDecodeError:
        raw_result = {}
    resolution = raw_result.get("resolution", {}) if isinstance(raw_result, dict) else {}
    context = raw_result.get("context", {}) if isinstance(raw_result, dict) else {}
    evidence = raw_result.get("evidence", []) if isinstance(raw_result, dict) else []
    behavioral_pass = bool(
        completed.returncode == 0
        and raw_result.get("state") == "COMPLETED"
        and resolution.get("selected_starting_skills") == ["testing.strategy"]
        and context.get("completed_skills") == ["testing.strategy", "audit.anti-shortcut"]
        and evidence
    )
    return {
        "host": "CLI",
        "availability": "AVAILABLE",
        "behavioral_integration": "MECHANICALLY_VERIFIED" if behavioral_pass else "FAILED",
        "reason": "Repozytoryjny CLI wykonał resolver, graph, executory i evidence."
        if behavioral_pass
        else "Repozytoryjny CLI nie spełnił mechanicznego pass rule.",
        "natural_language_request": TASK,
        "exact_command": shlex.join(command),
        "exit_code": completed.returncode,
        "duration_ms": duration_ms,
        "pass_fail_rule": (
            "exit 0 + COMPLETED + testing.strategy resolved + two native skills + non-empty evidence"
        ),
        "selected_capabilities": resolution.get("capability_paths", []),
        "selected_skills": resolution.get("selected_starting_skills", []),
        "observable_result": {
            "completed_skills": context.get("completed_skills", []),
            "known_fact_keys": sorted(context.get("known_facts", {})),
            "completion_checks": raw_result.get("completion_checks", {}),
        },
        "evidence": evidence,
        "execution_trace": raw_result.get("events", []),
        "raw_result": raw_result,
        "stderr": completed.stderr,
    }


def evaluate_hosts() -> dict[str, Any]:
    binaries = {
        "codex": shutil.which("codex"),
        "claude": shutil.which("claude"),
        "cursor": shutil.which("cursor"),
        "osa": shutil.which("osa") or shutil.which("osa-runtime"),
    }
    unavailable = [
        {
            "host": "Codex",
            "availability": "UNKNOWN",
            "behavioral_integration": "UNKNOWN",
            "reason": (
                "Brak callable Codex binary/bridge w PATH; obecność sesji Work Mode "
                "nie dowodzi integracji hosta."
            ),
            "binary": binaries["codex"],
        },
        {
            "host": "Claude Code",
            "availability": "UNKNOWN",
            "behavioral_integration": "UNKNOWN",
            "reason": "Brak callable Claude Code binary oraz autoryzowanego runnera.",
            "binary": binaries["claude"],
        },
        {
            "host": "Cursor",
            "availability": "UNKNOWN",
            "behavioral_integration": "UNKNOWN",
            "reason": "Brak callable Cursor host binary/automation bridge.",
            "binary": binaries["cursor"],
        },
    ]
    return {
        "schema_version": "2.0",
        "generated_at": datetime.now(UTC).isoformat(),
        "environment": {
            "cwd": str(Path.cwd()),
            "python": platform.python_version(),
            "platform": platform.platform(),
            "binary_detection": binaries,
            "credential_signals": {
                "OPENAI_API_KEY_present": bool(os.environ.get("OPENAI_API_KEY")),
                "ANTHROPIC_API_KEY_present": bool(os.environ.get("ANTHROPIC_API_KEY")),
            },
        },
        "hosts": [*unavailable, _runtime_probe(), _cli_probe()],
        "filesystem_installation_is_not_behavioral_integration": True,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Mechanicznie ewaluuje dostępne hosty Runtime v2.")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = evaluate_hosts()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    summary = {
        item["host"]: {
            "availability": item["availability"],
            "behavioral_integration": item["behavioral_integration"],
        }
        for item in result["hosts"]
    }
    print(json.dumps(summary, ensure_ascii=False))
    available = [item for item in result["hosts"] if item["availability"] == "AVAILABLE"]
    return (
        0
        if available and all(item["behavioral_integration"] == "MECHANICALLY_VERIFIED" for item in available)
        else 1
    )


if __name__ == "__main__":
    raise SystemExit(main())
