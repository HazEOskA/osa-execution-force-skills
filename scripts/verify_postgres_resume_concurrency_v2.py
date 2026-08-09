from __future__ import annotations

import argparse
import json
import os
import subprocess
from pathlib import Path


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Run the destructive Runtime v2 lease probe only on an explicit disposable PostgreSQL DB."
    )
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    database_url = os.environ.get("OSA_POSTGRES_TEST_URL")
    if not database_url:
        payload = {
            "status": "UNKNOWN",
            "reason": "OSA_POSTGRES_TEST_URL is not configured",
            "postgres_multi_process": "UNKNOWN",
            "emulated": False,
        }
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        print(json.dumps(payload, sort_keys=True))
        return 2

    environment = os.environ.copy()
    environment["OSA_DATABASE_URL"] = database_url
    environment["OSA_POSTGRES_PROBE_REPORT"] = str(args.output.resolve())
    command = [
        ".venv/bin/pytest",
        "-q",
        "probes/test_postgres_resume_multiprocess.py",
        "-x",
    ]
    completed = subprocess.run(
        command,
        env=environment,
        capture_output=True,
        text=True,
        check=False,
        timeout=180,
    )
    if completed.returncode != 0:
        payload = {
            "status": "FAILED",
            "postgres_multi_process": "FAILED",
            "command": command,
            "exit_code": completed.returncode,
            "stdout": completed.stdout,
            "stderr": completed.stderr,
            "emulated": False,
        }
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        print(json.dumps(payload, sort_keys=True))
        return 1
    payload = json.loads(args.output.read_text(encoding="utf-8"))
    payload["command"] = command
    payload["exit_code"] = completed.returncode
    payload["pytest_stdout"] = completed.stdout
    args.output.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps(payload, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
