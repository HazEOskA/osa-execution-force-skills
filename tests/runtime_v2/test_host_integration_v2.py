from __future__ import annotations

import json
import subprocess
import sys


def _run_host_eval(tmp_path):
    output = tmp_path / "host-integration.json"
    completed = subprocess.run(
        [
            sys.executable,
            "scripts/evaluate_host_integration_v2.py",
            "--output",
            str(output),
        ],
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )
    assert completed.returncode == 0, completed.stderr
    return json.loads(output.read_text(encoding="utf-8"))


def test_available_hosts_execute_behavior_not_only_filesystem_installation(tmp_path):
    result = _run_host_eval(tmp_path)
    by_host = {item["host"]: item for item in result["hosts"]}
    assert by_host["Codex"]["availability"] == "UNKNOWN"
    assert by_host["Claude Code"]["availability"] == "UNKNOWN"
    assert by_host["Cursor"]["availability"] == "UNKNOWN"
    for host in ("OSA Runtime", "CLI"):
        record = by_host[host]
        assert record["availability"] == "AVAILABLE"
        assert record["behavioral_integration"] == "MECHANICALLY_VERIFIED"
        assert record["selected_capabilities"] == ["mission.quality.testing"]
        assert record["selected_skills"] == ["testing.strategy"]
        assert record["observable_result"]["completed_skills"] == [
            "testing.strategy",
            "audit.anti-shortcut",
        ]
        assert record["execution_trace"]
        assert record["evidence"]
    assert result["filesystem_installation_is_not_behavioral_integration"] is True


def test_host_integration_script_writes_machine_readable_artifact(tmp_path):
    payload = _run_host_eval(tmp_path)
    assert payload["schema_version"] == "2.0"
    assert len(payload["hosts"]) == 5
