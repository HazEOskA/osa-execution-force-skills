from __future__ import annotations

import argparse
import json
from pathlib import Path

from app.runtime_v2.engine import RuntimeV2
from app.runtime_v2.evals import evaluate_router, load_development_corpus


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Ewaluuje jawny development corpus SkillResolver v2; nie czyta frozen holdoutu."
    )
    parser.add_argument(
        "--corpus",
        type=Path,
        default=Path("tests/fixtures/router_development_v2.json"),
    )
    parser.add_argument(
        "--regression-corpus",
        type=Path,
        default=Path("tests/fixtures/router_corpus_v2.json"),
    )
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    cases, corpus_sha256 = load_development_corpus(args.corpus, args.regression_corpus)
    metrics = evaluate_router(RuntimeV2(), cases)
    payload = {
        "corpus_kind": "REPOSITORY_GROUNDED_RESOLVER_DEVELOPMENT_V1",
        "corpus_path": args.corpus.as_posix(),
        "corpus_sha256": corpus_sha256,
        "holdout_used_for_iteration": False,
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
        and metrics.ask_user_quality >= 0.75
        and metrics.conflict_resolution_accuracy >= 0.70
        and metrics.routing_determinism == 1.0
    )
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
