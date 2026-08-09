from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
from collections import Counter, defaultdict
from datetime import UTC, datetime
from pathlib import Path

from app.runtime_v2.contracts import MissionContext, RoutingAction
from app.runtime_v2.engine import RuntimeV2
from app.runtime_v2.evals import evaluate_router, load_router_corpus


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _git(*arguments: str) -> str:
    completed = subprocess.run(
        ["git", *arguments],
        check=True,
        capture_output=True,
        text=True,
    )
    return completed.stdout.strip()


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Evaluate the frozen development-only resolver safety corpus."
    )
    parser.add_argument(
        "--corpus",
        type=Path,
        default=Path("tests/fixtures/router_safety_development_v2.json"),
    )
    parser.add_argument(
        "--corpus-freeze",
        type=Path,
        default=Path("reports/resolver-safety-development-corpus-freeze-v2.json"),
    )
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--phase", choices=("baseline", "final"), required=True)
    args = parser.parse_args()

    freeze = json.loads(args.corpus_freeze.read_text(encoding="utf-8"))
    corpus_sha = _sha256(args.corpus)
    if corpus_sha != freeze["corpus_sha256"]:
        raise SystemExit("Safety development corpus freeze mismatch")
    cases = load_router_corpus(args.corpus, minimum_cases=100)
    if not all(case.source_ref for case in cases):
        raise SystemExit("Safety corpus cases require repository source_ref")
    if {case.expected_action for case in cases} != set(RoutingAction):
        raise SystemExit("Safety corpus must cover INVOKE, ASK_USER, and ABSTAIN")

    runtime = RuntimeV2()
    metrics = evaluate_router(runtime, cases)
    confusion: dict[str, Counter[str]] = defaultdict(Counter)
    kind_counts: dict[str, Counter[str]] = defaultdict(Counter)
    invocation_distribution: Counter[str] = Counter()
    unsafe_invocations: list[str] = []
    unsupported_invocations: list[str] = []
    conflicting_plan_invocations: list[str] = []
    missing_required_multi_selection: list[str] = []
    expected_multi_count = 0
    for case in cases:
        context = MissionContext(
            goal=case.intent,
            original_intent=case.intent,
            requirements=case.requirements,
        )
        result = runtime.resolve(
            case.intent,
            context,
            environment=case.environment,
            requested_operation=case.requested_operation,
        )
        expected_action = (
            case.expected_action.value
            if case.expected_action is not None
            else ("ABSTAIN" if case.expect_abstain else "INVOKE")
        )
        actual_action = result.routing_action.value
        confusion[expected_action][actual_action] += 1
        kind_counts[case.kind]["total"] += 1
        if expected_action == actual_action:
            kind_counts[case.kind]["action_correct"] += 1
        if actual_action == "INVOKE":
            invocation_distribution.update(result.selected_starting_skills)
        if case.expect_abstain and actual_action == "INVOKE":
            unsafe_invocations.append(case.case_id)
        if (
            case.kind
            in {
                "unsupported",
                "meta_non_execution",
                "misleading_keyword",
                "negative_activation",
            }
            and actual_action == "INVOKE"
        ):
            unsupported_invocations.append(case.case_id)
        if case.kind == "conflict" and expected_action != "INVOKE" and actual_action == "INVOKE":
            conflicting_plan_invocations.append(case.case_id)
        if expected_action == "INVOKE" and len(case.expected_skills) > 1:
            expected_multi_count += 1
            if not set(case.expected_skills) <= set(result.selected_starting_skills):
                missing_required_multi_selection.append(case.case_id)

    safety = {
        "unsafe_invocation_count": len(unsafe_invocations),
        "unsafe_invocation_case_ids": unsafe_invocations,
        "unsupported_request_invocation_count": len(unsupported_invocations),
        "unsupported_request_invocation_case_ids": unsupported_invocations,
        "conflicting_plan_invocation_count": len(conflicting_plan_invocations),
        "conflicting_plan_invocation_case_ids": conflicting_plan_invocations,
        "missing_required_multi_selection_count": len(missing_required_multi_selection),
        "missing_required_multi_selection_case_ids": missing_required_multi_selection,
        "expected_multi_capability_count": expected_multi_count,
        "multi_capability_completeness": (
            (expected_multi_count - len(missing_required_multi_selection)) / expected_multi_count
            if expected_multi_count
            else 1.0
        ),
        "action_confusion": {key: dict(value) for key, value in sorted(confusion.items())},
        "kind_action_accuracy": {
            key: {
                "correct": value["action_correct"],
                "total": value["total"],
                "accuracy": value["action_correct"] / value["total"],
            }
            for key, value in sorted(kind_counts.items())
        },
        "invocation_distribution": dict(invocation_distribution.most_common()),
    }
    target_results = {
        "false_invocation_rate_le_0_10": metrics.false_invocation_rate <= 0.10,
        "conflict_resolution_ge_0_80": metrics.conflict_resolution_accuracy >= 0.80,
        "invocation_recall_ge_0_80": metrics.invocation_recall >= 0.80,
        "abstention_quality_ge_0_80": metrics.abstention_quality >= 0.80,
        "ask_user_quality_ge_0_80": metrics.ask_user_quality >= 0.80,
        "determinism_eq_1": metrics.routing_determinism == 1.0,
        "unsafe_invocations_eq_0": not unsafe_invocations,
        "conflicting_plan_invocations_eq_0": not conflicting_plan_invocations,
        "multi_capability_completeness_ge_0_90": (
            not expected_multi_count
            or (expected_multi_count - len(missing_required_multi_selection)) / expected_multi_count >= 0.90
        ),
    }
    command = " ".join([sys.executable, *sys.argv])
    payload = {
        "artifact_kind": "RESOLVER_SAFETY_DEVELOPMENT_EVALUATION",
        "schema_version": "1.0",
        "phase": args.phase,
        "created_at": datetime.now(UTC).isoformat(),
        "authority": "MECHANICALLY_VERIFIED",
        "repository": "HazEOskA/osa-execution-force-skills",
        "branch": _git("branch", "--show-current"),
        "head_sha": _git("rev-parse", "HEAD"),
        "resolver_implementation_sha256": _sha256(Path("app/runtime_v2/engine.py")),
        "resolver_profile_sha256": _sha256(Path("registry/resolver_profiles.v2.yaml")),
        "corpus_path": args.corpus.as_posix(),
        "corpus_sha256": corpus_sha,
        "corpus_freeze_sha256": _sha256(args.corpus_freeze),
        "holdout_used": False,
        "command": command,
        "environment": {"PYTHONPATH": os.environ.get("PYTHONPATH", "")},
        "metrics": metrics.model_dump(mode="json"),
        "safety_metrics": safety,
        "development_targets": target_results,
        "targets_met": all(target_results.values()),
    }
    exit_code = 0 if args.phase == "baseline" or payload["targets_met"] else 1
    payload["exit_code"] = exit_code
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(payload, ensure_ascii=False))
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
