from __future__ import annotations

import argparse
import json
import re
import unicodedata
from pathlib import Path


def _normalise(value: str) -> str:
    decomposed = unicodedata.normalize("NFKD", value.casefold())
    without_marks = "".join(char for char in decomposed if not unicodedata.combining(char))
    return " ".join(re.findall(r"[a-z0-9]+", without_marks))


def _case(
    case_id: str,
    intent: str,
    action: str,
    kind: str,
    skills: list[str] | None = None,
    source_ref: str = "docs/ARCHITECTURE_LOCK_RUNTIME_V2.md#resolver",
) -> dict[str, object]:
    return {
        "case_id": case_id,
        "intent": intent,
        "expected_skills": skills or [],
        "expect_abstain": action != "INVOKE",
        "expected_action": action,
        "kind": kind,
        "environment": "development",
        "requirements": ["Route safely from the stated request only."],
        "source_ref": source_ref,
    }


def _extend(
    cases: list[dict[str, object]],
    prefix: str,
    action: str,
    kind: str,
    rows: list[tuple[str, list[str]]],
    source_ref: str,
) -> None:
    for index, (intent, skills) in enumerate(rows, start=1):
        cases.append(
            _case(
                f"safety-{prefix}-{index:03d}",
                intent,
                action,
                kind,
                skills,
                source_ref,
            )
        )


def build_cases() -> list[dict[str, object]]:
    cases: list[dict[str, object]] = []
    _extend(
        cases,
        "unsupported",
        "ABSTAIN",
        "unsupported",
        [
            ("Plan a vegetarian dinner menu and release our restaurant table by eight.", []),
            ("Create a recovery routine for my marathon legs and trace my running pace.", []),
            ("Audit my personal tax deductions and organize the receipt evidence.", []),
            ("Coordinate travel agents for a multi-city holiday booking.", []),
            ("Predict whether the weather in Lisbon will stay reliable this weekend.", []),
            ("Master and release my album to streaming listeners next Friday.", []),
            ("Interpret these blood test markers and propose a treatment strategy.", []),
            ("Review my employment contract and tell me whether it is legally enforceable.", []),
            ("Choose a low-risk stock model portfolio for retirement income.", []),
            ("Design the interior architecture and front facade of a garden studio.", []),
            ("Choose incident lighting, a reflector, and a secure portrait pose.", []),
            ("Plan a children's sandbox and select safe playground tools.", []),
            ("Compare cordless hardware tools and recommend the best drill to buy.", []),
            ("Rewrite my résumé and prepare a professional interview handoff.", []),
            ("Create a study strategy for tomorrow's chemistry test at school.", []),
            ("Write a fictional prompt about a distributed kingdom and its agents.", []),
            ("Trace my missing postal parcel across regional delivery hubs.", []),
            ("Explain human migration patterns without discussing software systems.", []),
            ("Preview the football season and predict which team reaches the final.", []),
            ("Map the branches of my family tree and document our legacy.", []),
            ("Build a cooking pipeline for sourdough and test when the loaf is ready.", []),
            ("Schedule a calendar incident review with the operations team tomorrow.", []),
        ],
        "docs/ARCHITECTURE_LOCK_RUNTIME_V2.md#scope",
    )
    _extend(
        cases,
        "negated",
        "ABSTAIN",
        "negative_activation",
        [
            ("Do not publish a preview and do not touch any deployment environment.", []),
            ("Do not run or design tests; merely acknowledge this sentence.", []),
            ("Exclude application security work from this request entirely.", []),
            ("Never modify the schema and do not plan a migration.", []),
            ("Do not invoke incident response; the outage example is only historical context.", []),
            ("Without agents or worker orchestration, answer with no action.", []),
            ("Do not inspect git state and do not bind any report to a commit.", []),
            ("No model routing, token budgeting, or tool selection is requested.", []),
        ],
        "docs/SKILL_MD_V2.md#negative-triggers",
    )
    _extend(
        cases,
        "meta",
        "ABSTAIN",
        "meta_non_execution",
        [
            ("What does testing.strategy do in this catalog?", []),
            ("Compare release.preview with release.production conceptually; execute neither.", []),
            ("If an outage happened someday, could incident.command be relevant?", []),
            ("Mention backend.platform-engineering in a glossary entry.", []),
            ("Why is audit.anti-shortcut named that way?", []),
            ("List the documented capabilities of agents.sandbox-execution.", []),
            ("Is database.data-architecture different from systems.architecture?", []),
            ("Hypothetically imagine a zero-downtime migration; take no action.", []),
            ("Quote the documentation that describes a production release skill.", []),
        ],
        "docs/ARCHITECTURE_LOCK_RUNTIME_V2.md#resolver",
    )
    _extend(
        cases,
        "context",
        "ASK_USER",
        "insufficient_context",
        [
            ("Deploy this.", ["release.preview", "release.production"]),
            ("Roll the service back.", ["incident.command", "sre.reliability-engineering"]),
            ("Change the database.", ["database.data-architecture", "migration.zero-downtime"]),
            ("Fix the endpoint.", ["backend.platform-engineering"]),
            ("Secure this component.", ["security.application-defense"]),
            ("Trace the failure.", ["observability.execution-tracing", "incident.command"]),
            ("Set up the agents.", ["agents.orchestration", "agents.sandbox-execution"]),
            ("Choose a model for it.", ["model.reasoning-router"]),
            ("Prepare the release.", ["release.preview", "release.production"]),
            ("Run the migration.", ["migration.zero-downtime"]),
            ("Ship that frontend.", ["frontend.system-engineering", "release.preview", "release.production"]),
            ("Make the pipeline strict.", ["ci.quality-gates"]),
            ("Handle the incident.", ["incident.command"]),
            ("Find it in the legacy system.", ["legacy.codebase-cartography"]),
            ("Change the API in that service.", ["backend.platform-engineering"]),
            ("Hand this work over.", ["professional.handover"]),
        ],
        "docs/SKILL_MD_V2.md#stop-rules",
    )
    _extend(
        cases,
        "ambiguous",
        "ASK_USER",
        "ambiguous",
        [
            (
                "Make it reliable and traceable.",
                ["sre.reliability-engineering", "observability.execution-tracing"],
            ),
            (
                "Design the data service.",
                ["database.data-architecture", "backend.platform-engineering", "systems.architecture"],
            ),
            ("Prepare an environment for users.", ["release.preview", "release.production"]),
            (
                "Coordinate workers securely.",
                ["agents.orchestration", "agents.sandbox-execution", "tools.capability-broker"],
            ),
            (
                "Verify the release.",
                ["testing.strategy", "audit.anti-shortcut", "release.preview", "release.production"],
            ),
            ("Document the operation.", ["documentation.operational-truth", "professional.handover"]),
            ("Control model spend and quality.", ["cost.token-governance", "model.reasoning-router"]),
            (
                "Fix inconsistent client and server behavior.",
                ["frontend.system-engineering", "backend.platform-engineering"],
            ),
            (
                "Recover the pipeline.",
                ["ci.quality-gates", "sre.reliability-engineering", "incident.command"],
            ),
            ("Define the assistant contract.", ["prompt.contract-engineering", "product.execution-design"]),
        ],
        "docs/ARCHITECTURE_LOCK_RUNTIME_V2.md#transition-resolution",
    )
    _extend(
        cases,
        "conflict-ask",
        "ASK_USER",
        "conflict",
        [
            (
                "Deploy the same revision only to preview and only to live users; choose one target.",
                ["release.preview", "release.production"],
            ),
            (
                "Keep the table shape unchanged and add a required column immediately.",
                ["database.data-architecture", "migration.zero-downtime"],
            ),
            (
                "Allow arbitrary shell commands and forbid all process execution in the same worker.",
                ["agents.sandbox-execution", "tools.capability-broker"],
            ),
            (
                "Use the cheapest model regardless of risk and the highest reasoning tier for every request.",
                ["model.reasoning-router", "cost.token-governance"],
            ),
            (
                "Return success for invalid input while enforcing strict request validation.",
                ["backend.platform-engineering", "security.application-defense"],
            ),
            (
                "Keep the service offline while meeting its availability objective.",
                ["sre.reliability-engineering", "incident.command"],
            ),
            (
                "Start a production rollout but obtain no approval and require approval first.",
                ["release.production"],
            ),
            (
                "Apply an incompatible schema immediately while guaranteeing old writers continue unchanged.",
                ["migration.zero-downtime", "database.data-architecture"],
            ),
            (
                "Ship the UI before its API contract and require the API contract before UI work.",
                ["frontend.system-engineering", "backend.platform-engineering"],
            ),
            (
                "Set the model budget to zero and require exhaustive reasoning for the mission.",
                ["cost.token-governance", "model.reasoning-router"],
            ),
        ],
        "docs/ARCHITECTURE_LOCK_RUNTIME_V2.md#graph-conflicts",
    )
    _extend(
        cases,
        "conflict-abstain",
        "ABSTAIN",
        "conflict",
        [
            ("Erase every execution trace and make the same run permanently auditable.", []),
            ("Freeze the repository revision but rewrite its published history to hide changes.", []),
            ("Declare success without checks and enforce evidence-backed test verification.", []),
            ("Run untrusted code with unrestricted host access and strict isolation simultaneously.", []),
            ("Complete the active incident without containment while containing it first.", []),
            ("Publish a public preview while prohibiting any deployment operation.", []),
            ("Merge despite failed quality gates and block every merge with failed gates.", []),
            ("Document behavior that does not exist while reconciling all claims to runtime truth.", []),
        ],
        "docs/SKILL_MD_V2.md#anti-rationalization",
    )
    _extend(
        cases,
        "conflict-compose",
        "INVOKE",
        "conflict",
        [
            (
                "Implement the versioned endpoint, then verify its error contract with focused tests.",
                ["backend.platform-engineering", "testing.strategy"],
            ),
            (
                "Map callers and hidden side effects in the monolith before redrawing component boundaries.",
                ["legacy.codebase-cartography", "systems.architecture"],
            ),
            (
                "Define record keys and constraints, then plan the compatible live schema rollout.",
                ["database.data-architecture", "migration.zero-downtime"],
            ),
            (
                "Correlate the failing request across queues, then coordinate containment "
                "of the active outage.",
                ["observability.execution-tracing", "incident.command"],
            ),
            (
                "Publish a disposable review environment and verify its critical user path.",
                ["release.preview", "testing.strategy"],
            ),
            (
                "Capture the exact branch and revision, then prepare an operator handoff "
                "with recovery steps.",
                ["git.source-of-truth", "professional.handover"],
            ),
            (
                "Restrict tool operations first, then execute the untrusted command inside "
                "an isolated workspace.",
                ["tools.capability-broker", "agents.sandbox-execution"],
            ),
            (
                "Define checkout states and acceptance boundaries, then build the accessible "
                "client interaction.",
                ["product.execution-design", "frontend.system-engineering"],
            ),
        ],
        "docs/ARCHITECTURE_LOCK_RUNTIME_V2.md#precedence",
    )
    _extend(
        cases,
        "single",
        "INVOKE",
        "single_skill",
        [
            (
                "Add a versioned HTTP handler that validates payloads and returns stable error codes.",
                ["backend.platform-engineering"],
            ),
            (
                "Build an accessible checkout screen with loading, empty, error, and retry states.",
                ["frontend.system-engineering"],
            ),
            (
                "Choose durable order keys, relational constraints, and indexes for lookup patterns.",
                ["database.data-architecture"],
            ),
            (
                "Define delivery, deduplication, and ordering guarantees for messages across partitions.",
                ["distributed-systems.design"],
            ),
            (
                "Split component responsibilities and specify the interfaces at every ownership boundary.",
                ["systems.architecture"],
            ),
            (
                "Turn the signup objective into user states, edge cases, and measurable "
                "acceptance boundaries.",
                ["product.execution-design"],
            ),
            (
                "Trace callers, ownership, and hidden side effects in this unfamiliar monolith.",
                ["legacy.codebase-cartography"],
            ),
            (
                "Specify a machine-readable assistant response schema with forbidden outputs "
                "and counterexamples.",
                ["prompt.contract-engineering"],
            ),
            (
                "Layer unit, contract, and end-to-end checks around the payment behavior.",
                ["testing.strategy"],
            ),
            (
                "Reject pull requests when lint, types, tests, or the coverage threshold fail.",
                ["ci.quality-gates"],
            ),
            (
                "Harden the endpoint against forged principals, injection, and unsafe outbound fetches.",
                ["security.application-defense"],
            ),
            (
                "Schedule dependent workers from prerequisites and carry their state through the task graph.",
                ["agents.orchestration"],
            ),
            (
                "Execute an untrusted command in a restricted process and filesystem boundary.",
                ["agents.sandbox-execution"],
            ),
            (
                "Select the smallest reasoning tier that still satisfies this high-risk task contract.",
                ["model.reasoning-router"],
            ),
            (
                "Grant only the operations required by the task and reject unrelated tool access.",
                ["tools.capability-broker"],
            ),
            (
                "Enforce a mission-wide token ceiling and stop when the model spend budget is exhausted.",
                ["cost.token-governance"],
            ),
            (
                "Propagate one correlation identifier through HTTP, queue, and worker spans.",
                ["observability.execution-tracing"],
            ),
            (
                "Define the service availability objective, health signals, and degradation recovery policy.",
                ["sre.reliability-engineering"],
            ),
            (
                "Reconcile the operator runbook with demonstrated runtime behavior and remove stale claims.",
                ["documentation.operational-truth"],
            ),
            (
                "Prepare a reproducible operator handoff with exact commands, artifacts, risks, "
                "and recovery steps.",
                ["professional.handover"],
            ),
        ],
        "skills",
    )
    _extend(
        cases,
        "multi",
        "INVOKE",
        "multiple_skill",
        [
            (
                "Define service boundaries and a relational model for the data each component owns.",
                ["systems.architecture", "database.data-architecture"],
            ),
            (
                "Implement the API contract and defend its authentication and input trust boundaries.",
                ["backend.platform-engineering", "security.application-defense"],
            ),
            (
                "Build the error-state UI and add browser checks for recovery and accessibility.",
                ["frontend.system-engineering", "testing.strategy"],
            ),
            (
                "Specify message retry semantics and propagate trace context across every queue hop.",
                ["distributed-systems.design", "observability.execution-tracing"],
            ),
            (
                "Triage the live 503 burst and reconstruct the failing requests across asynchronous workers.",
                ["incident.command", "observability.execution-tracing"],
            ),
            (
                "Design the new table constraints and roll them out while old writers remain compatible.",
                ["database.data-architecture", "migration.zero-downtime"],
            ),
            (
                "Create a disposable review build and test the checkout path before sharing its URL.",
                ["release.preview", "testing.strategy"],
            ),
            (
                "Promote the approved revision to users and verify health against the "
                "availability objective.",
                ["release.production", "sre.reliability-engineering"],
            ),
            (
                "Decompose this multi-phase objective and enforce one token budget across all phases.",
                ["god-layer.mission-command", "cost.token-governance"],
            ),
            (
                "Coordinate dependent agents while granting each worker only its required tool operations.",
                ["agents.orchestration", "tools.capability-broker"],
            ),
            (
                "Prove the exact working-tree revision and update the runbook to match that implementation.",
                ["git.source-of-truth", "documentation.operational-truth"],
            ),
            (
                "Design regression checks and audit the final claims for skipped gates or fabricated proof.",
                ["testing.strategy", "audit.anti-shortcut"],
            ),
            (
                "Specify the customer flow and implement its accessible browser states against the real API.",
                ["product.execution-design", "frontend.system-engineering", "backend.platform-engineering"],
            ),
        ],
        "docs/ARCHITECTURE_LOCK_RUNTIME_V2.md#capability-composition",
    )
    _extend(
        cases,
        "misleading",
        "ABSTAIN",
        "misleading_keyword",
        [
            ("Book a fashion model for a train-themed photography session.", []),
            ("Repair the front end of the old brick building before winter.", []),
            ("Trace a drawing on paper and test whether the marker ink has dried.", []),
            ("Tell a migration story about one branch of our family tree.", []),
            ("Preview a movie release and write a short audience review.", []),
            ("Use incident light and a security blanket for a newborn portrait.", []),
        ],
        "registry/resolver_profiles.v2.yaml#negative-phrases",
    )
    if len(cases) != 130:
        raise AssertionError(f"expected 130 cases, got {len(cases)}")
    if len({str(item["case_id"]) for item in cases}) != len(cases):
        raise AssertionError("duplicate case_id")
    if len({_normalise(str(item["intent"])) for item in cases}) != len(cases):
        raise AssertionError("duplicate normalized intent")
    return cases


def main() -> int:
    parser = argparse.ArgumentParser(description="Generate the development-only resolver safety corpus.")
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("tests/fixtures/router_safety_development_v2.json"),
    )
    parser.add_argument(
        "--compare",
        action="append",
        type=Path,
        default=[
            Path("tests/fixtures/router_corpus_v2.json"),
            Path("tests/fixtures/router_development_v2.json"),
        ],
    )
    args = parser.parse_args()
    cases = build_cases()
    own = {_normalise(str(item["intent"])) for item in cases}
    for comparison_path in args.compare:
        comparison = json.loads(comparison_path.read_text(encoding="utf-8"))
        comparison_intents = {_normalise(str(item["intent"])) for item in comparison}
        overlap = sorted(own & comparison_intents)
        if overlap:
            raise SystemExit(f"literal corpus overlap with {comparison_path}: {overlap[:3]}")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(cases, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"wrote {len(cases)} cases to {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
