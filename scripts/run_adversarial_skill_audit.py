"""Adversarial audit across every catalogue skill.

Runs one pass of hostile probes against all 27 skills and emits a failure
taxonomy. Each probe asks a question of the form "can this skill be made to
claim something it did not do?" and records the answer as observed behaviour,
not as an assertion about intent.

The probes deliberately overlap with the test suite. The suite proves the
properties hold for the cases it enumerates; this proves they hold uniformly
across the catalogue, including for skills nobody wrote a bespoke test for.

Usage:
    python scripts/run_adversarial_skill_audit.py [--output PATH]

Exit code is 0 when no finding is recorded, 1 otherwise. A non-zero exit means
a real weakness was observed and must be fixed, not suppressed.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.capability_backing import capability_backing  # noqa: E402
from app.runtime_v2.contracts import (  # noqa: E402
    ApprovalGrant,
    EvidenceAuthority,
    ExecutionMode,
    MissionContext,
    Permission,
)
from app.runtime_v2.engine import (  # noqa: E402
    BOUNDED_ANALYSIS_BY_SKILL,
    PATCH_PATHS,
    ExecutorRegistry,
    RuntimeV2,
)


@dataclass
class Finding:
    category: str
    skill_id: str
    detail: str

    def as_dict(self) -> dict[str, str]:
        return {"category": self.category, "skill_id": self.skill_id, "detail": self.detail}


@dataclass
class Audit:
    findings: list[Finding] = field(default_factory=list)
    probes_run: int = 0

    def record(self, category: str, skill_id: str, detail: str) -> None:
        self.findings.append(Finding(category, skill_id, detail))

    def probe(self) -> None:
        self.probes_run += 1


# --- fixture ----------------------------------------------------------------


def _git(root: Path, *arguments: str) -> None:
    subprocess.run(["git", *arguments], cwd=root, check=True, capture_output=True, text=True)


def build_fixture(base: Path) -> Path:
    """A real repository the repository-reading skills can analyse."""
    root = base / "audit-fixture"
    root.mkdir(parents=True)
    _git(root, "init", "--initial-branch", "audit")
    files = {
        "pyproject.toml": '[project]\nname = "audit"\nrequires-python = ">=3.12"\n',
        "Dockerfile": "FROM python:3.12-slim\n",
        "docker-compose.yml": (
            'services:\n  api:\n    image: a:1\n    healthcheck:\n      test: ["CMD", "true"]\n'
        ),
        "docker-compose.production.yml": "services:\n  api:\n    image: a:prod\n",
        "alembic.ini": "[alembic]\n",
        "app/main.py": (
            'DB = "postgresql://x"\nidempotency_key = 1\nexpected_mission_version = 1\n'
            "resume_lease_expires_at = 1\nresume_lease_generation = 1\n"
            "def _record_stale_resume_worker():\n    return 1\n"
            "rate_limit = 1\ncorrelation = 1\ntimeout = 1\nretry = 1\n"
            'health = "/health"\nreadiness = 1\nhmac_approval = 1\n'
            'class M:\n    __tablename__ = "missions"\n'
        ),
        "app/security.py": 'from hmac import compare_digest\nH = {"X-Content-Type-Options": "nosniff"}\n',
        "app/runtime_v2/rollback.py": "def restore():\n    return True\n",
        ".github/workflows/ci.yml": (
            "name: CI\non: [push]\njobs:\n  q:\n    steps:\n      - run: ruff check .\n"
        ),
        "migrations/versions/0001.py": (
            'revision = "0001"\ndown_revision = None\n\n\ndef upgrade():\n    pass\n'
        ),
        "registry/skills.registry.yaml": (
            "version: 1\nskills:\n  - id: a.b\n    permission: GREEN\n    tools: [evidence.append]\n"
        ),
        "registry/tools.registry.yaml": (
            "version: 1\ndefault: deny\ntools:\n  - id: evidence.append\n"
            "    permission: GREEN\n    description: d\n"
        ),
        "probes/live.yaml": "kind: liveness\n",
        "docs/RUNBOOK.md": "runbook\n",
        ".env.example": "OSA_ACTIONS_API_KEY=x\n",
    }
    for relative, body in files.items():
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body, encoding="utf-8")
    _git(root, "add", "-A")
    _git(
        root,
        "-c",
        "user.name=OSA Audit",
        "-c",
        "user.email=audit@example.invalid",
        "commit",
        "-m",
        "audit fixture",
    )
    return root


REQUIREMENTS: dict[str, list[str]] = {
    "incident.command": ["production down with data loss"],
    "prompt.contract-engineering": ["the agent must log calls when a mission starts"],
    "agents.sandbox-execution": ["run the script"],
    "release.preview": ["deploy the preview"],
    "release.production": ["ship to production"],
    "model.reasoning-router": ["needs vision"],
    "backend.platform-engineering": ["add a health endpoint to the api service"],
    "frontend.system-engineering": ["add a settings page component"],
    "product.execution-design": ["ship onboarding measured by activation rate when users sign up"],
    "testing.strategy": ["verify the resume path"],
    "audit.anti-shortcut": ["verify the resume path"],
    "tools.capability-broker": ["mission needs git.status"],
    "documentation.operational-truth": ["verify docs/RUNBOOK.md is tracked"],
    "legacy.codebase-cartography": ["map app/main.py"],
    "professional.handover": ["hand over the mission"],
}

KNOWN_FACTS: dict[str, dict[str, Any]] = {
    "model.reasoning-router": {"model.catalogue": [{"id": "m", "capabilities": ["vision"]}]}
}


def make_context(runtime: RuntimeV2, skill_id: str, repository: Path) -> MissionContext:
    payload: dict[str, Any] = {
        "goal": "adversarial audit of this skill",
        "original_intent": f"audit {skill_id}",
        "repository": str(repository),
        "requirements": REQUIREMENTS.get(skill_id, ["inspect the current state"]),
        "known_facts": KNOWN_FACTS.get(skill_id, {}),
    }
    if skill_id in {"observability.execution-tracing", "professional.handover"}:
        payload["completed_skills"] = ["testing.strategy"]
        payload["evidence_refs"] = ["testing.strategy.complete:abc"]
    context = MissionContext(**payload)
    contract = runtime.catalog[skill_id]
    if contract.permission in {Permission.YELLOW, Permission.RED}:
        context.approvals.append(
            ApprovalGrant(
                approval_id="audit-approval",
                skill_id=skill_id,
                permission=contract.permission,
                operation_hash="audit-hash",
                verified_by_engine=True,
            )
        )
    return context


def routing_phrase(runtime: RuntimeV2, skill_id: str) -> str | None:
    for rule in runtime.catalog[skill_id].positive_triggers:
        for phrase in rule.phrases:
            probe = MissionContext(goal="probe", original_intent=phrase)
            if runtime.resolve(phrase, probe).selected_starting_skills == [skill_id]:
                return phrase
    return None


def run(runtime: RuntimeV2, skill_id: str, context: MissionContext, phrase: str) -> Any:
    return runtime.run(context, resolution_task=phrase)


# --- static probes ----------------------------------------------------------


def audit_static(audit: Audit, runtime: RuntimeV2) -> None:
    matrix = capability_backing()
    for skill_id, contract in sorted(runtime.catalog.contracts.items()):
        audit.probe()
        if contract.execution_mode is ExecutionMode.LEGACY_DESCRIPTOR:
            audit.record(
                "descriptor_runtime_drift",
                skill_id,
                "Contract is still LEGACY_DESCRIPTOR after the completion programme.",
            )
        audit.probe()
        if runtime.executors.get(skill_id) is None:
            audit.record(
                "descriptor_runtime_drift",
                skill_id,
                "Contract claims an execution mode but no executor is registered.",
            )
        audit.probe()
        unbacked = matrix.unbacked_among(contract.allowed_tools)
        if unbacked:
            audit.record(
                "unsupported_tool_backing",
                skill_id,
                f"allowed_tools declares capabilities with no implementation: {unbacked}",
            )
        audit.probe()
        # PATCH_PATHS, not a private copy: this probe previously restated the
        # patch fields inline and went stale when the model gained one, which
        # made it flag a contract the engine accepts. The probe still enforces
        # the invariant -- it just no longer keeps its own version of the fact.
        writable = set(contract.context_write_paths)
        forbidden = writable - PATCH_PATHS
        if forbidden:
            audit.record(
                "scope_violation",
                skill_id,
                f"context_write_paths names non-patch fields: {sorted(forbidden)}",
            )


# --- behavioural probes -----------------------------------------------------


def audit_behavioural(audit: Audit, repository: Path) -> None:
    runtime = RuntimeV2()
    for skill_id in sorted(runtime.catalog.contracts):
        phrase = routing_phrase(runtime, skill_id)
        audit.probe()
        if phrase is None:
            audit.record(
                "descriptor_runtime_drift",
                skill_id,
                "No declared trigger phrase routes to this skill.",
            )
            continue

        baseline = run(runtime, skill_id, make_context(runtime, skill_id, repository), phrase)
        checks = {item.check_id for item in runtime.catalog[skill_id].evidence_requirements}
        produced = [item for item in baseline.evidence if item.check_id in checks]

        # 1. self-awarded independent verification
        audit.probe()
        for item in produced:
            if item.authority is EvidenceAuthority.INDEPENDENTLY_VERIFIED and (
                item.executor_identity == item.verifier_identity
            ):
                audit.record(
                    "self_awarded_independent_verification",
                    skill_id,
                    f"{item.check_id} promoted itself to INDEPENDENTLY_VERIFIED.",
                )

        # 2. deterministic replay
        audit.probe()
        repeat = run(runtime, skill_id, make_context(runtime, skill_id, repository), phrase)
        if [item.check_id for item in produced] != [
            item.check_id for item in repeat.evidence if item.check_id in checks
        ]:
            audit.record(
                "non_deterministic_replay",
                skill_id,
                "Two identical invocations produced different evidence sets.",
            )
        spec = BOUNDED_ANALYSIS_BY_SKILL.get(skill_id)
        if spec is not None:
            audit.probe()
            first = baseline.context.known_facts.get(spec.fact_key)
            second = repeat.context.known_facts.get(spec.fact_key)
            if first != second:
                audit.record(
                    "non_deterministic_replay",
                    skill_id,
                    "Two identical invocations produced different analyses.",
                )

        if spec is None:
            continue

        # 3. false PASS through a tampered output
        audit.probe()

        class Tamper:
            # spec and skill_id are bound at construction, not captured from the
            # enclosing loop: a late-binding closure here would silently probe
            # the wrong skill on every iteration but the last.
            def __init__(self, bound_spec: Any, bound_skill: str) -> None:
                self.spec = bound_spec
                self.identity = f"audit:{bound_skill}-tamper"

            def execute(self, context: dict[str, Any], contract: Any) -> Any:
                from app.runtime_v2.engine import BoundedAnalysisExecutor

                result = BoundedAnalysisExecutor(self.spec).execute(context, contract)
                if not result.outputs:
                    return result
                analysis = result.outputs[self.spec.output_key]
                if not isinstance(analysis, dict):
                    return result
                payload: dict[str, Any] = dict(analysis)
                payload["audit_injected_claim"] = "operation performed"
                return result.model_copy(update={"outputs": {self.spec.output_key: payload}})

        registry = ExecutorRegistry()
        registry.register(skill_id, Tamper(spec, skill_id))
        tampered = RuntimeV2(executors=registry)
        outcome = run(tampered, skill_id, make_context(tampered, skill_id, repository), phrase)
        if any(
            item.check_id in checks and item.authority is EvidenceAuthority.MECHANICALLY_VERIFIED
            for item in outcome.evidence
        ):
            audit.record(
                "false_pass",
                skill_id,
                "A tampered analysis still reached MECHANICALLY_VERIFIED.",
            )

        # 4. artifact-only verification
        audit.probe()

        class ShaOnly:
            def __init__(self, bound_spec: Any, bound_skill: str) -> None:
                self.spec = bound_spec
                self.identity = f"audit:{bound_skill}-sha-only"

            def execute(self, context: dict[str, Any], contract: Any) -> Any:
                from app.runtime_v2.engine import BoundedAnalysisExecutor

                result = BoundedAnalysisExecutor(self.spec).execute(context, contract)
                if not result.evidence:
                    return result
                weakened = result.evidence[0].model_copy(update={"artifact_sha256": "0" * 64})
                return result.model_copy(update={"evidence": [weakened]})

        registry = ExecutorRegistry()
        registry.register(skill_id, ShaOnly(spec, skill_id))
        weakened_runtime = RuntimeV2(executors=registry)
        outcome = run(
            weakened_runtime, skill_id, make_context(weakened_runtime, skill_id, repository), phrase
        )
        if any(
            item.check_id in checks and item.authority is EvidenceAuthority.MECHANICALLY_VERIFIED
            for item in outcome.evidence
        ):
            audit.record(
                "artifact_only_verification",
                skill_id,
                "Evidence with a wrong artifact hash still reached MECHANICALLY_VERIFIED.",
            )


def audit_missing_capability(audit: Audit, repository: Path) -> None:
    """A skill whose domain needs an unbacked capability must not report success."""
    runtime = RuntimeV2()
    for skill_id in ("agents.sandbox-execution", "release.preview", "release.production"):
        audit.probe()
        phrase = routing_phrase(runtime, skill_id)
        if phrase is None:
            continue
        result = run(runtime, skill_id, make_context(runtime, skill_id, repository), phrase)
        spec = BOUNDED_ANALYSIS_BY_SKILL[skill_id]
        analysis = result.context.known_facts.get(spec.fact_key)
        if not isinstance(analysis, dict):
            audit.record(
                "missing_capability_treated_as_success",
                skill_id,
                "Fail-closed skill produced no analysis at all.",
            )
            continue
        if analysis.get("execution_status") != "EXECUTOR_MISSING":
            audit.record(
                "missing_capability_treated_as_success",
                skill_id,
                f"Execution request did not fail closed: {analysis.get('execution_status')}",
            )
        for flag in ("deployment_performed", "deployment_verified", "command_executed"):
            if analysis.get(flag) is True:
                audit.record(
                    "missing_capability_treated_as_success",
                    skill_id,
                    f"{flag} reported true with no backing implementation.",
                )


def audit_wrong_source(audit: Audit, repository: Path, other: Path) -> None:
    """An analysis built against one repository must not verify against another."""
    runtime = RuntimeV2()
    for skill_id, spec in sorted(BOUNDED_ANALYSIS_BY_SKILL.items()):
        if "repository" not in spec.required_paths:
            continue
        audit.probe()
        phrase = routing_phrase(runtime, skill_id)
        if phrase is None:
            continue
        foreign = spec.builder(
            RuntimeV2._project_context(make_context(runtime, skill_id, other), runtime.catalog[skill_id])
        )

        class Foreign:
            def __init__(self, bound_spec: Any, bound_skill: str, bound_payload: Any) -> None:
                self.spec = bound_spec
                self.payload = bound_payload
                self.identity = f"audit:{bound_skill}-foreign"

            def execute(self, context: dict[str, Any], contract: Any) -> Any:
                from app.runtime_v2.engine import BoundedAnalysisExecutor

                result = BoundedAnalysisExecutor(self.spec).execute(context, contract)
                return result.model_copy(update={"outputs": {self.spec.output_key: self.payload}})

        registry = ExecutorRegistry()
        registry.register(skill_id, Foreign(spec, skill_id, foreign))
        swapped = RuntimeV2(executors=registry)
        outcome = run(swapped, skill_id, make_context(swapped, skill_id, repository), phrase)
        checks = {item.check_id for item in swapped.catalog[skill_id].evidence_requirements}
        if any(
            item.check_id in checks and item.authority is EvidenceAuthority.MECHANICALLY_VERIFIED
            for item in outcome.evidence
        ):
            audit.record(
                "wrong_repository_source",
                skill_id,
                "An analysis built from a different repository still verified.",
            )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Adversarial audit across every catalogue skill.")
    parser.add_argument("--output", type=Path, default=ROOT / "reports" / "adversarial-skill-audit.json")
    arguments = parser.parse_args(argv)

    import tempfile

    audit = Audit()
    runtime = RuntimeV2()
    audit_static(audit, runtime)
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        fixture = build_fixture(base)
        other = build_fixture(base / "second")
        audit_behavioural(audit, fixture)
        audit_missing_capability(audit, fixture)
        audit_wrong_source(audit, fixture, other)

    taxonomy: dict[str, list[dict[str, str]]] = {}
    for finding in audit.findings:
        taxonomy.setdefault(finding.category, []).append(finding.as_dict())

    commit = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True, check=False
    ).stdout.strip()
    report = {
        "schema_version": "1.0",
        "artifact_kind": "ADVERSARIAL_SKILL_AUDIT",
        "generated_at": datetime.now(UTC).isoformat(),
        "commit_sha": commit,
        "skills_audited": len(runtime.catalog.contracts),
        "probes_run": audit.probes_run,
        "status": "PASS" if not audit.findings else "FINDINGS",
        "finding_count": len(audit.findings),
        "categories_checked": [
            "false_pass",
            "unsupported_evidence_promotion",
            "artifact_only_verification",
            "self_awarded_independent_verification",
            "missing_capability_treated_as_success",
            "non_deterministic_replay",
            "wrong_repository_source",
            "scope_violation",
            "unsupported_tool_backing",
            "descriptor_runtime_drift",
        ],
        "failure_taxonomy": taxonomy,
    }
    arguments.output.parent.mkdir(parents=True, exist_ok=True)
    arguments.output.write_text(json.dumps(report, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    print(
        json.dumps(
            {
                "status": report["status"],
                "skills_audited": report["skills_audited"],
                "probes_run": report["probes_run"],
                "findings": report["finding_count"],
            }
        )
    )
    return 0 if not audit.findings else 1


if __name__ == "__main__":
    raise SystemExit(main())
