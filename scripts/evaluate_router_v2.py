from __future__ import annotations

import argparse
import json
from pathlib import Path

from app.runtime_v2.engine import RuntimeV2
from app.runtime_v2.evals import evaluate_router, load_router_corpus


def main() -> int:
    parser = argparse.ArgumentParser(description="Ewaluuje deterministyczny SkillResolver v2.")
    parser.add_argument(
        "--corpus",
        type=Path,
        default=Path("tests/fixtures/router_corpus_v2.json"),
    )
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    metrics = evaluate_router(RuntimeV2(), load_router_corpus(args.corpus))
    payload = metrics.model_dump(mode="json")
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
    print(json.dumps(payload, ensure_ascii=False))
    passed = (
        metrics.top1_accuracy >= 0.90
        and metrics.topk_accuracy >= 0.95
        and metrics.invocation_recall >= 0.90
        and metrics.false_invocation_rate <= 0.10
        and metrics.abstention_quality >= 0.90
        and metrics.routing_determinism == 1.0
        and metrics.conflict_resolution_accuracy >= 0.80
        and metrics.ambiguity_handling >= 0.90
    )
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
