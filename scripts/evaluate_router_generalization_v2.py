from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

from app.runtime_v2.engine import RuntimeV2
from app.runtime_v2.evals import evaluate_router, load_generalization_corpus


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Ewaluuje odrębny, zamrożony generalization/adversarial corpus resolvera v2."
    )
    parser.add_argument(
        "--corpus",
        type=Path,
        default=Path("tests/fixtures/router_generalization_v2.json"),
    )
    parser.add_argument(
        "--regression-corpus",
        type=Path,
        default=Path("tests/fixtures/router_corpus_v2.json"),
    )
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument(
        "--freeze-manifest",
        type=Path,
        default=Path("reports/resolver-development-freeze-v2.json"),
    )
    args = parser.parse_args()
    freeze = json.loads(args.freeze_manifest.read_text(encoding="utf-8"))
    for relative_path, expected_sha in freeze["frozen_files"].items():
        actual_sha = hashlib.sha256(Path(relative_path).read_bytes()).hexdigest()
        if actual_sha != expected_sha:
            raise SystemExit(f"Resolver freeze mismatch: {relative_path}")
    cases, corpus_sha256 = load_generalization_corpus(args.corpus, args.regression_corpus)
    metrics = evaluate_router(RuntimeV2(), cases)
    payload = {
        "corpus_kind": "CURATED_REPOSITORY_GROUNDED_GENERALIZATION_V1",
        "corpus_path": args.corpus.as_posix(),
        "corpus_sha256": corpus_sha256,
        "frozen_before_first_evaluation": True,
        "evaluation_policy": "BLIND_SINGLE_RUN_AFTER_DEVELOPMENT_FREEZE",
        "resolver_freeze_manifest": args.freeze_manifest.as_posix(),
        "resolver_freeze_sha256": hashlib.sha256(args.freeze_manifest.read_bytes()).hexdigest(),
        "metrics": metrics.model_dump(mode="json"),
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(json.dumps(payload, ensure_ascii=False))
    passed = (
        metrics.top1_accuracy >= 0.70
        and metrics.topk_accuracy >= 0.85
        and metrics.invocation_recall >= 0.80
        and metrics.false_invocation_rate <= 0.20
        and metrics.abstention_quality >= 0.80
        and metrics.ambiguity_handling >= 0.80
        and metrics.conflict_resolution_accuracy >= 0.70
        and metrics.routing_determinism == 1.0
    )
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
