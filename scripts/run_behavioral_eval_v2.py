from __future__ import annotations

import argparse
import hashlib
import json
import platform
import shlex
import sys
from pathlib import Path
from typing import Any

from app.runtime_v2.engine import RuntimeV2
from app.runtime_v2.evals import BehavioralEvalHarness, BehavioralScenario, EvalVariant


def main() -> int:
    parser = argparse.ArgumentParser(description="Uruchamia behavioral eval A/B/C/D dla jednego scenariusza.")
    parser.add_argument("scenario", type=Path)
    parser.add_argument("--variant-input", type=Path)
    parser.add_argument("--commit-sha")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    scenario = BehavioralScenario.model_validate_json(args.scenario.read_text(encoding="utf-8"))
    if args.commit_sha:
        if len(args.commit_sha) != 40 or any(char not in "0123456789abcdef" for char in args.commit_sha):
            raise SystemExit("Commit SHA musi mieć 40 znaków hex")
        scenario = scenario.model_copy(update={"commit_sha": args.commit_sha})
    runners = {}
    if args.variant_input:
        supplied: dict[str, dict[str, Any]] = json.loads(args.variant_input.read_text(encoding="utf-8"))
        for variant in (EvalVariant.A_NO_SKILL, EvalVariant.B_OSA_V1, EvalVariant.C_COMPETITOR):
            if variant.value in supplied:
                payload = supplied[variant.value]
                runners[variant] = lambda _scenario, payload=payload: payload
    harness = BehavioralEvalHarness(RuntimeV2())
    scenario_sha256 = hashlib.sha256(args.scenario.read_bytes()).hexdigest()
    exact_command = shlex.join([sys.executable, *sys.argv])
    records = harness.run(
        scenario,
        runners,
        scenario_sha256=scenario_sha256,
        exact_command=exact_command,
        environment={
            "cwd": str(Path.cwd()),
            "python": platform.python_version(),
            "platform": platform.platform(),
        },
    )
    harness.write_report(args.output, records)
    print(
        json.dumps(
            {item.variant.value: item.status for item in records},
            ensure_ascii=False,
        )
    )
    return 0 if records[-1].status == "COMPLETED" else 1


if __name__ == "__main__":
    raise SystemExit(main())
