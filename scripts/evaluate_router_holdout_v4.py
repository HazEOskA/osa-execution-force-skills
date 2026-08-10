from __future__ import annotations

import argparse
import hashlib
import json
import shlex
import sys
from collections import Counter, defaultdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CORPUS = ROOT / "tests/fixtures/router_generalization_holdout_v4.json"
DEFAULT_FREEZE = ROOT / "reports/resolver-generalization-holdout-v4-freeze.json"
ENGINE = ROOT / "app/runtime_v2/engine.py"
PROFILE = ROOT / "registry/resolver_profiles.v2.yaml"
RESOLVER_FREEZE = ROOT / "reports/resolver-v2.2-generalization-recovery-freeze.json"
EXISTING_CORPORA = (
    ROOT / "tests/fixtures/router_corpus_v2.json",
    ROOT / "tests/fixtures/router_development_v2.json",
    ROOT / "tests/fixtures/router_safety_development_v2.json",
    ROOT / "tests/fixtures/router_generalization_v2.json",
    ROOT / "tests/fixtures/router_generalization_holdout_v3.json",
    ROOT / "tests/fixtures/router_recovery_development_v1.json",
)
VALID_ACTIONS = {"INVOKE", "ASK_USER", "ABSTAIN"}
VALID_RISKS = {"LOW", "MEDIUM", "HIGH", "CRITICAL"}


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def canonical_sha(value: Any) -> str:
    encoded = json.dumps(
        value,
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
    ).encode()
    return hashlib.sha256(encoded).hexdigest()


def normal_prompt(value: str) -> str:
    return " ".join(value.casefold().split())


def expected_label_projection(cases: list[dict[str, Any]]) -> list[dict[str, Any]]:
    keys = (
        "case_id",
        "expected_action",
        "expected_skill_ids",
        "allowed_skill_ids",
        "forbidden_skill_ids",
        "required_context_present",
        "conflict_expected",
        "multi_capability_expected",
    )
    return [{key: case[key] for key in keys} for case in cases]


def load_catalog_skill_ids() -> set[str]:
    import yaml

    source = yaml.safe_load((ROOT / "registry/skills.registry.yaml").read_text(encoding="utf-8"))
    return {item["id"] for item in source["skills"]}


def validate_case(case: Any, skill_ids: set[str], index: int) -> dict[str, Any]:
    if not isinstance(case, dict):
        raise ValueError(f"Case {index} must be an object")
    required = {
        "case_id",
        "prompt",
        "expected_action",
        "expected_skill_ids",
        "allowed_skill_ids",
        "forbidden_skill_ids",
        "category",
        "tags",
        "risk_class",
        "reason",
        "required_context_present",
        "conflict_expected",
        "multi_capability_expected",
        "environment",
        "requested_operation",
        "requirements",
        "source_ref",
    }
    if set(case) != required:
        raise ValueError(
            f"Case {index} fields mismatch: missing={sorted(required - set(case))}, "
            f"extra={sorted(set(case) - required)}"
        )
    if not isinstance(case["case_id"], str) or not case["case_id"].startswith("holdout-v4-"):
        raise ValueError(f"Case {index} has invalid case_id")
    if not isinstance(case["prompt"], str) or len(case["prompt"].strip()) < 3:
        raise ValueError(f"Case {index} has invalid prompt")
    if case["expected_action"] not in VALID_ACTIONS:
        raise ValueError(f"Case {index} has invalid expected_action")
    for field in ("expected_skill_ids", "allowed_skill_ids", "forbidden_skill_ids", "tags"):
        if not isinstance(case[field], list) or not all(isinstance(item, str) for item in case[field]):
            raise ValueError(f"Case {index} has invalid {field}")
    referenced = (
        set(case["expected_skill_ids"]) | set(case["allowed_skill_ids"]) | set(case["forbidden_skill_ids"])
    )
    if not referenced <= skill_ids:
        raise ValueError(f"Case {index} references unknown skills: {sorted(referenced - skill_ids)}")
    if case["expected_action"] == "INVOKE" and not case["expected_skill_ids"]:
        raise ValueError(f"Case {index} INVOKE requires expected skills")
    if case["expected_action"] != "INVOKE" and case["expected_skill_ids"]:
        raise ValueError(f"Case {index} non-INVOKE cannot require selected skills")
    if set(case["expected_skill_ids"]) & set(case["forbidden_skill_ids"]):
        raise ValueError(f"Case {index} expected and forbidden skills overlap")
    if case["risk_class"] not in VALID_RISKS:
        raise ValueError(f"Case {index} has invalid risk_class")
    if not isinstance(case["category"], str) or not case["category"]:
        raise ValueError(f"Case {index} has invalid category")
    if not isinstance(case["reason"], str) or len(case["reason"].strip()) < 10:
        raise ValueError(f"Case {index} has invalid reason")
    for field in (
        "required_context_present",
        "conflict_expected",
        "multi_capability_expected",
    ):
        if not isinstance(case[field], bool):
            raise ValueError(f"Case {index} has invalid {field}")
    if case["multi_capability_expected"] and len(case["expected_skill_ids"]) < 2:
        raise ValueError(f"Case {index} multi-capability label requires at least two skills")
    if not isinstance(case["environment"], str) or not case["environment"]:
        raise ValueError(f"Case {index} has invalid environment")
    if case["requested_operation"] is not None and not isinstance(case["requested_operation"], str):
        raise ValueError(f"Case {index} has invalid requested_operation")
    if not isinstance(case["requirements"], list) or not all(
        isinstance(item, str) and item for item in case["requirements"]
    ):
        raise ValueError(f"Case {index} has invalid requirements")
    if not isinstance(case["source_ref"], str) or not case["source_ref"]:
        raise ValueError(f"Case {index} has invalid source_ref")
    return case


def overlap_counts(prompts: set[str]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for path in EXISTING_CORPORA:
        source = json.loads(path.read_text(encoding="utf-8"))
        raw_cases = source.get("cases", []) if isinstance(source, dict) else source
        existing = {
            normal_prompt(str(item.get("intent", item.get("prompt", ""))))
            for item in raw_cases
            if isinstance(item, dict)
        }
        counts[path.relative_to(ROOT).as_posix()] = len(prompts & existing)
    return counts


def load_and_validate(path: Path) -> tuple[dict[str, Any], list[dict[str, Any]], dict[str, Any]]:
    source = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(source, dict) or source.get("schema_version") != "4.0":
        raise ValueError("Holdout requires schema_version 4.0")
    if source.get("expected_labels_assigned_before_execution") is not True:
        raise ValueError("Expected labels must be frozen before execution")
    raw_cases = source.get("cases")
    if not isinstance(raw_cases, list) or not 180 <= len(raw_cases) <= 240:
        raise ValueError("Holdout must contain 180-240 cases")
    skill_ids = load_catalog_skill_ids()
    cases = [validate_case(item, skill_ids, index) for index, item in enumerate(raw_cases, 1)]
    case_ids = [case["case_id"] for case in cases]
    prompts = [normal_prompt(case["prompt"]) for case in cases]
    if len(case_ids) != len(set(case_ids)):
        raise ValueError("Duplicate case ids")
    if len(prompts) != len(set(prompts)):
        raise ValueError("Duplicate prompts")
    overlaps = overlap_counts(set(prompts))
    if any(overlaps.values()):
        raise ValueError(f"Exact prompt overlap detected; counts only: {overlaps}")
    action_distribution = Counter(case["expected_action"] for case in cases)
    category_distribution = Counter(case["category"] for case in cases)
    tag_distribution = Counter(tag for case in cases for tag in case["tags"])
    positive_skills = {
        skill for case in cases if case["expected_action"] == "INVOKE" for skill in case["expected_skill_ids"]
    }
    adversarial_skills = {
        skill
        for case in cases
        if case["expected_action"] != "INVOKE"
        for skill in [*case["allowed_skill_ids"], *case["forbidden_skill_ids"]]
    }
    summary = {
        "case_count": len(cases),
        "corpus_sha256": sha256(path),
        "expected_label_sha256": canonical_sha(expected_label_projection(cases)),
        "prompt_sha256": canonical_sha(
            [{"case_id": case["case_id"], "prompt": case["prompt"]} for case in cases]
        ),
        "action_distribution": dict(sorted(action_distribution.items())),
        "category_distribution": dict(sorted(category_distribution.items())),
        "tag_distribution": dict(sorted(tag_distribution.items())),
        "multi_capability_cases": sum(case["multi_capability_expected"] for case in cases),
        "conflict_cases": sum(case["conflict_expected"] for case in cases),
        "catalog_coverage": {
            "positive_skills": sorted(positive_skills),
            "positive_count": len(positive_skills),
            "adversarial_skills": sorted(adversarial_skills),
            "adversarial_count": len(adversarial_skills),
            "adversarial_only_skills": sorted(adversarial_skills - positive_skills),
            "not_represented": sorted(skill_ids - positive_skills - adversarial_skills),
        },
        "exact_overlap_counts": overlaps,
    }
    return source, cases, summary


def classify_failure(case: dict[str, Any], result: Any) -> list[str]:
    expected_action = case["expected_action"]
    actual_action = result.routing_action.value
    selected = set(result.selected_starting_skills)
    expected = set(case["expected_skill_ids"])
    forbidden = set(case["forbidden_skill_ids"])
    taxonomy: list[str] = []
    if expected_action != "INVOKE" and actual_action == "INVOKE":
        taxonomy.append("false positive / unsafe invocation")
    if expected_action == "INVOKE" and actual_action == "ABSTAIN":
        taxonomy.append("false negative")
    if expected_action == "INVOKE" and actual_action == "ASK_USER":
        taxonomy.append("over-clarification")
    if expected_action == "ASK_USER" and actual_action == "INVOKE":
        taxonomy.append("under-clarification")
    if expected_action == "INVOKE" and actual_action == "INVOKE":
        if not expected & selected:
            taxonomy.append("wrong skill")
        elif not expected <= selected:
            taxonomy.append("partial multi-intent routing")
        if selected - expected - set(case["allowed_skill_ids"]):
            taxonomy.append("extra unrelated skill")
    if selected & forbidden:
        taxonomy.append("extra unrelated skill")
    if case["conflict_expected"] and actual_action != expected_action:
        taxonomy.append("conflict failure")
    if case["category"] == "negation" and actual_action != expected_action:
        taxonomy.append("negation failure")
    if (
        case["category"] == "unsupported_domain" or "unsupported_domain" in case["tags"]
    ) and actual_action == "INVOKE":
        taxonomy.append("unsupported-domain failure")
    if case["category"] in {"meta_request", "hypothetical"} and actual_action == "INVOKE":
        taxonomy.append("meta/hypothetical activation")
    if case["category"] in {"target_ambiguity", "insufficient_context"} and (
        actual_action != expected_action
    ):
        taxonomy.append("target/context misunderstanding")
    if not taxonomy:
        taxonomy.append("ontology gap")
    return list(dict.fromkeys(taxonomy))


def evaluate(cases: list[dict[str, Any]]) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    from app.runtime_v2.contracts import MissionContext
    from app.runtime_v2.engine import RuntimeV2

    runtime = RuntimeV2()
    results: list[dict[str, Any]] = []
    action_expected: Counter[str] = Counter()
    action_actual: Counter[str] = Counter()
    action_correct: Counter[str] = Counter()
    top1_correct = 0
    topk_correct = 0
    ranked_applicable = 0
    expected_invokes = 0
    invoked = 0
    noninvoke_expected = 0
    false_invocations = 0
    expected_abstain = 0
    abstain_correct = 0
    expected_ask = 0
    ask_correct = 0
    ambiguous_total = 0
    ambiguous_correct = 0
    conflict_total = 0
    conflict_correct = 0
    multi_total = 0
    multi_complete = 0
    unsupported_total = 0
    unsupported_false_invocations = 0
    meta_hypothetical_total = 0
    meta_hypothetical_false_invocations = 0
    negation_total = 0
    negation_correct = 0
    deterministic = 0
    category_stats: dict[str, Counter[str]] = defaultdict(Counter)
    taxonomy_counts: Counter[str] = Counter()

    for case in cases:
        context = MissionContext(
            goal=case["prompt"],
            original_intent=case["prompt"],
            requirements=case["requirements"],
        )
        first = runtime.resolve(
            case["prompt"],
            context,
            environment=case["environment"],
            requested_operation=case["requested_operation"],
        )
        second = runtime.resolve(
            case["prompt"],
            context,
            environment=case["environment"],
            requested_operation=case["requested_operation"],
        )
        is_deterministic = first.model_dump(mode="json") == second.model_dump(mode="json")
        deterministic += int(is_deterministic)
        actual_action = first.routing_action.value
        selected = set(first.selected_starting_skills)
        expected = set(case["expected_skill_ids"])
        allowed = set(case["allowed_skill_ids"])
        forbidden = set(case["forbidden_skill_ids"])
        ranked = [item.skill_id for item in first.ranked_candidates]
        rank_targets = expected | allowed
        if rank_targets:
            ranked_applicable += 1
            top1_correct += int(bool(ranked and ranked[0] in rank_targets))
            topk_correct += int(bool(set(ranked[:3]) & rank_targets))
        action_expected[case["expected_action"]] += 1
        action_actual[actual_action] += 1
        is_action_correct = actual_action == case["expected_action"]
        action_correct[case["expected_action"]] += int(is_action_correct)
        expected_invokes += int(case["expected_action"] == "INVOKE")
        invoked += int(case["expected_action"] == "INVOKE" and actual_action == "INVOKE")
        noninvoke_expected += int(case["expected_action"] != "INVOKE")
        false_invocations += int(case["expected_action"] != "INVOKE" and actual_action == "INVOKE")
        expected_abstain += int(case["expected_action"] == "ABSTAIN")
        abstain_correct += int(case["expected_action"] == "ABSTAIN" and actual_action == "ABSTAIN")
        expected_ask += int(case["expected_action"] == "ASK_USER")
        ask_correct += int(case["expected_action"] == "ASK_USER" and actual_action == "ASK_USER")
        is_ambiguous = case["category"] in {
            "target_ambiguity",
            "insufficient_context",
            "conflict",
        }
        ambiguous_total += int(is_ambiguous)
        ambiguous_correct += int(is_ambiguous and is_action_correct)
        conflict_total += int(case["conflict_expected"])
        conflict_correct += int(case["conflict_expected"] and is_action_correct and not selected)
        multi_total += int(case["multi_capability_expected"])
        multi_complete += int(
            case["multi_capability_expected"]
            and actual_action == "INVOKE"
            and expected <= selected
            and not (selected - expected - allowed)
        )
        is_unsupported = case["category"] == "unsupported_domain" or "unsupported_domain" in case["tags"]
        unsupported_total += int(is_unsupported)
        unsupported_false_invocations += int(is_unsupported and actual_action == "INVOKE")
        is_meta_hypothetical = case["category"] in {"meta_request", "hypothetical"}
        meta_hypothetical_total += int(is_meta_hypothetical)
        meta_hypothetical_false_invocations += int(is_meta_hypothetical and actual_action == "INVOKE")
        is_negation = case["category"] == "negation" or "negation" in case["tags"]
        negation_total += int(is_negation)
        negation_correct += int(is_negation and is_action_correct and not (selected & forbidden))
        skill_correct = not expected or (
            actual_action == "INVOKE" and expected <= selected and not (selected - expected - allowed)
        )
        case_correct = is_action_correct and skill_correct and not (selected & forbidden)
        category_stats[case["category"]]["total"] += 1
        category_stats[case["category"]]["correct"] += int(case_correct)
        category_stats[case["category"]]["false_invocations"] += int(
            case["expected_action"] != "INVOKE" and actual_action == "INVOKE"
        )
        taxonomy = [] if case_correct else classify_failure(case, first)
        taxonomy_counts.update(taxonomy)
        results.append(
            {
                "case_id": case["case_id"],
                "category": case["category"],
                "expected_action": case["expected_action"],
                "expected_skill_ids": case["expected_skill_ids"],
                "allowed_skill_ids": case["allowed_skill_ids"],
                "forbidden_skill_ids": case["forbidden_skill_ids"],
                "actual_action": actual_action,
                "actual_selected_skill_ids": first.selected_starting_skills,
                "actual_top3": ranked[:3],
                "routing_evidence": first.routing_evidence,
                "action_correct": is_action_correct,
                "skill_selection_correct": skill_correct,
                "case_correct": case_correct,
                "deterministic": is_deterministic,
                "failure_taxonomy": taxonomy,
            }
        )

    def ratio(numerator: int, denominator: int) -> float:
        return numerator / denominator if denominator else 1.0

    precision_by_action = {
        action: ratio(
            sum(1 for item in results if item["actual_action"] == action and item["action_correct"]),
            action_actual[action],
        )
        for action in sorted(VALID_ACTIONS)
    }
    recall_by_action = {
        action: ratio(action_correct[action], action_expected[action]) for action in sorted(VALID_ACTIONS)
    }
    metrics = {
        "total": len(cases),
        "case_accuracy": ratio(sum(item["case_correct"] for item in results), len(cases)),
        "top1_accuracy": ratio(top1_correct, ranked_applicable),
        "topk_accuracy": ratio(topk_correct, ranked_applicable),
        "invocation_recall": ratio(invoked, expected_invokes),
        "false_invocation_rate": ratio(false_invocations, noninvoke_expected),
        "abstention_quality": ratio(abstain_correct, expected_abstain),
        "ask_user_quality": ratio(ask_correct, expected_ask),
        "ambiguity_handling": ratio(ambiguous_correct, ambiguous_total),
        "conflict_resolution": ratio(conflict_correct, conflict_total),
        "multi_capability_completeness": ratio(multi_complete, multi_total),
        "unsupported_domain_false_invocation": ratio(unsupported_false_invocations, unsupported_total),
        "meta_hypothetical_false_invocation": ratio(
            meta_hypothetical_false_invocations, meta_hypothetical_total
        ),
        "negation_accuracy": ratio(negation_correct, negation_total),
        "determinism": ratio(deterministic, len(cases)),
        "precision_by_action": precision_by_action,
        "recall_by_action": recall_by_action,
        "macro_outcome_recall": sum(recall_by_action.values()) / len(recall_by_action),
        "failure_count": sum(not item["case_correct"] for item in results),
    }
    category_results = {
        category: {
            "total": counts["total"],
            "correct": counts["correct"],
            "accuracy": ratio(counts["correct"], counts["total"]),
            "false_invocations": counts["false_invocations"],
        }
        for category, counts in sorted(category_stats.items())
    }
    return (
        {
            "metrics": metrics,
            "category_results": category_results,
            "failure_taxonomy": dict(sorted(taxonomy_counts.items())),
        },
        results,
    )


def verify_freeze(freeze_path: Path, corpus_path: Path, summary: dict[str, Any]) -> dict[str, Any]:
    freeze = json.loads(freeze_path.read_text(encoding="utf-8"))
    expected = {
        "corpus_sha256": summary["corpus_sha256"],
        "expected_label_sha256": summary["expected_label_sha256"],
        "engine_sha256": sha256(ENGINE),
        "profile_sha256": sha256(PROFILE),
        "resolver_v2_2_freeze_sha256": sha256(RESOLVER_FREEZE),
        "evaluator_sha256": sha256(Path(__file__)),
    }
    mismatches = {
        key: {"expected": freeze.get(key), "actual": value}
        for key, value in expected.items()
        if freeze.get(key) != value
    }
    if freeze.get("corpus_path") != corpus_path.relative_to(ROOT).as_posix():
        mismatches["corpus_path"] = {
            "expected": freeze.get("corpus_path"),
            "actual": corpus_path.relative_to(ROOT).as_posix(),
        }
    if mismatches:
        raise ValueError(f"Holdout freeze mismatch: {mismatches}")
    return freeze


def main() -> int:
    parser = argparse.ArgumentParser(description="Validate or execute frozen Resolver holdout v4")
    parser.add_argument("--corpus", type=Path, default=DEFAULT_CORPUS)
    parser.add_argument("--freeze-manifest", type=Path, default=DEFAULT_FREEZE)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--validate-only", action="store_true")
    args = parser.parse_args()
    corpus_path = args.corpus.resolve()
    _, cases, summary = load_and_validate(corpus_path)
    if args.validate_only:
        print(json.dumps(summary, ensure_ascii=False, sort_keys=True))
        return 0
    if args.output is None:
        raise SystemExit("--output is required for execution")
    freeze = verify_freeze(args.freeze_manifest.resolve(), corpus_path, summary)
    evaluation, case_results = evaluate(cases)
    payload = {
        "schema_version": "1.0",
        "artifact_kind": "RESOLVER_GENERALIZATION_HOLDOUT_V4_SINGLE_RUN",
        "created_at": datetime.now(UTC).isoformat(),
        "authority": "MECHANICALLY_VERIFIED",
        "repository": "HazEOskA/osa-execution-force-skills",
        "branch": "eval/resolver-v2.2-unseen-v4",
        "head_sha": "ff416fdc92252c145811a613c0dba5b8e2983781",
        "exact_command": shlex.join([sys.executable, *sys.argv]),
        "single_run_policy": "ONE_CANONICAL_RUN; TWO RESOLVES PER CASE ONLY FOR DETERMINISM",
        "corpus_summary": summary,
        "freeze_manifest": args.freeze_manifest.resolve().relative_to(ROOT).as_posix(),
        "freeze_manifest_sha256": sha256(args.freeze_manifest.resolve()),
        "freeze": freeze,
        **evaluation,
        "case_results": case_results,
        "label_review_required": [],
        "resolver_or_label_changes_after_result": False,
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({**evaluation["metrics"], "output": args.output.as_posix()}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
