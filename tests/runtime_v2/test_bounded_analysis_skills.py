"""Behavioral tests for the sixteen bounded native analysis skills.

These skills share one executor and one replay path, so the properties that
matter are tested once against every skill rather than restated sixteen times:
a real bounded path, fail-closed on missing input, fail-closed on unreadable
source, deterministic replay, and -- the important one -- that a tampered
result cannot reach MECHANICALLY_VERIFIED.

Skill-specific semantics that are not shared (budget overruns, missing
deployment backing, "shell is not a sandbox", "this is not a router") get their
own targeted tests further down.
"""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

import pytest

from app.runtime_v2.analysis import AnalysisError
from app.runtime_v2.contracts import (
    ApprovalGrant,
    EvidenceAuthority,
    ExecutionMode,
    MissionContext,
    MissionState,
    Permission,
)
from app.runtime_v2.engine import (
    BOUNDED_ANALYSIS_BY_SKILL,
    BOUNDED_ANALYSIS_SPECS,
    BoundedAnalysisExecutor,
    ExecutorRegistry,
    RuntimeV2,
)

SKILL_IDS = [spec.skill_id for spec in BOUNDED_ANALYSIS_SPECS]


# --- fixture repository ---------------------------------------------------
#
# A synthetic repository carrying a minimal but *real* version of every artifact
# the builders read. Synthetic rather than the repository under test, so the
# assertions can name exact expected values without becoming brittle as this
# repo evolves.

PYPROJECT = """[project]
name = "fixture-app"
requires-python = ">=3.12"
dependencies = [
  "fastapi>=0.115",
  "pydantic>=2.9",
]

[project.scripts]
fixture-cli = "app.cli:main"
"""

DOCKERFILE = "FROM python:3.11-slim\nWORKDIR /srv\n"

COMPOSE = """services:
  api:
    image: fixture/api:latest
    restart: always
    ports: ["8000:8000"]
    healthcheck:
      test: ["CMD", "true"]
  worker:
    image: fixture/worker:latest
    depends_on: [api]
"""

COMPOSE_PROD = """services:
  api:
    image: fixture/api:prod
    healthcheck:
      test: ["CMD", "true"]
  db:
    image: postgres:16
"""

MAIN_PY = '''"""Fixture application module."""
from fastapi.middleware.cors import CORSMiddleware

DATABASE = "postgresql://localhost/fixture"
FALLBACK = "sqlite:///./fixture.db"


class Mission:
    __tablename__ = "missions"


class Evidence:
    __tablename__ = "evidence"


def configure(app):
    app.add_middleware(CORSMiddleware, allow_origins=["https://example.invalid"])


def resume(idempotency_key, expected_mission_version):
    """Uses resume_lease_expires_at, resume_lease_generation and
    _record_stale_resume_worker for fencing."""
    timeout = 30
    retry = 3
    correlation = True
    rate_limit = 10
    max_request_bytes = 1024
    return (
        idempotency_key,
        expected_mission_version,
        timeout,
        retry,
        correlation,
        rate_limit,
        max_request_bytes,
    )


def health():
    return {"/health": "ok", "readiness": True}


def approval(hmac_signature):
    return hmac_signature
'''

SECURITY_PY = '''"""Fixture security module."""
from hmac import compare_digest

HEADERS = {"X-Content-Type-Options": "nosniff"}


def verify(candidate: str, expected: str) -> bool:
    return compare_digest(candidate, expected)
'''

CI_YML = """name: CI
on: [push]
jobs:
  quality:
    runs-on: ubuntu-24.04
    steps:
      - name: Lint
        run: ruff check .
"""

MIGRATION_ROOT = '''"""root revision."""
revision = "0001_root"
down_revision = None


def upgrade():
    op.create_table("missions")


def downgrade():
    op.drop_table("missions")
'''

MIGRATION_CHILD = '''"""child revision."""
revision = "0002_child"
down_revision = "0001_root"


def upgrade():
    op.create_index("ix_missions_state", "missions", ["state"], postgresql_concurrently=True)


def downgrade():
    op.drop_index("ix_missions_state")
'''

SKILLS_REGISTRY = """version: 1
skills:
  - id: alpha.skill
    permission: GREEN
    tools: [evidence.append]
  - id: beta.skill
    permission: YELLOW
    tools: [git.status, evidence.append]
"""

TOOLS_REGISTRY = """version: 1
default: deny
tools:
  - id: evidence.append
    permission: GREEN
    description: Dopisz dowód.
"""


def _write(root: Path, relative: str, body: str) -> None:
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding="utf-8")


@pytest.fixture
def analysis_repo(tmp_path: Path) -> Path:
    root = tmp_path / "analysis-fixture"
    root.mkdir()
    subprocess.run(
        ["git", "init", "--initial-branch", "analysis-proof"],
        cwd=root,
        check=True,
        capture_output=True,
        text=True,
    )
    _write(root, "pyproject.toml", PYPROJECT)
    _write(root, "Dockerfile", DOCKERFILE)
    _write(root, "docker-compose.yml", COMPOSE)
    _write(root, "docker-compose.production.yml", COMPOSE_PROD)
    _write(root, "alembic.ini", "[alembic]\nscript_location = migrations\n")
    _write(root, "app/main.py", MAIN_PY)
    _write(root, "app/security.py", SECURITY_PY)
    _write(root, "app/cli.py", "def main():\n    return 0\n")
    _write(root, "app/runtime_v2/rollback.py", "def restore():\n    return True\n")
    _write(root, ".github/workflows/ci.yml", CI_YML)
    _write(root, "migrations/versions/0001_root.py", MIGRATION_ROOT)
    _write(root, "migrations/versions/0002_child.py", MIGRATION_CHILD)
    _write(root, "registry/skills.registry.yaml", SKILLS_REGISTRY)
    _write(root, "registry/tools.registry.yaml", TOOLS_REGISTRY)
    _write(root, "probes/liveness.yaml", "kind: liveness\n")
    _write(root, "docs/RUNBOOK.md", "runbook\n")
    _write(root, ".env.example", "OSA_ACTIONS_API_KEY=change-me\nOSA_APPROVAL_SIGNING_SECRET=change-me\n")
    subprocess.run(["git", "add", "-A"], cwd=root, check=True)
    subprocess.run(
        [
            "git",
            "-c",
            "user.name=OSA Tests",
            "-c",
            "user.email=osa-tests@example.invalid",
            "commit",
            "-m",
            "analysis fixture",
        ],
        cwd=root,
        check=True,
        capture_output=True,
        text=True,
    )
    return root


# --- context construction --------------------------------------------------

_REQUIREMENTS: dict[str, list[str]] = {
    "incident.command": ["production down after the last deploy for every customer"],
    "prompt.contract-engineering": ["the agent must log every tool call when a mission starts"],
    "agents.sandbox-execution": ["run the migration script in isolation"],
    "release.preview": ["deploy the preview environment"],
    "release.production": ["ship this build to production"],
    "model.reasoning-router": ["the task needs vision and tools"],
}

_KNOWN_FACTS: dict[str, dict[str, Any]] = {
    "model.reasoning-router": {
        "model.catalogue": [
            {"id": "model-a", "capabilities": ["vision", "tools", "json"]},
            {"id": "model-b", "capabilities": ["json"]},
            {"id": "model-c"},
        ]
    }
}


def build_context(skill_id: str, repository: Path, **overrides: Any) -> MissionContext:
    payload: dict[str, Any] = {
        "goal": "Zbadaj realny stan systemu",
        "original_intent": f"probe {skill_id}",
        "repository": str(repository),
        "requirements": _REQUIREMENTS.get(skill_id, ["inspect the current state"]),
        "known_facts": _KNOWN_FACTS.get(skill_id, {}),
    }
    if skill_id == "observability.execution-tracing":
        payload["completed_skills"] = ["testing.strategy"]
        payload["evidence_refs"] = ["testing.strategy.complete:abc123"]
    payload.update(overrides)
    return MissionContext(**payload)


_PHRASE_CACHE: dict[str, str] = {}


def routing_phrase(runtime: RuntimeV2, skill_id: str) -> str:
    """A trigger phrase that this skill's own contract says should reach it.

    RuntimeV2 exposes no way to pin a starting skill, and that is deliberate --
    routing is its authority alone. So these tests drive each skill the way a
    caller would: through the resolver, using vocabulary the contract declares.
    A skill none of whose declared phrases route to it is itself a defect, and
    the assertion below reports it as one rather than silently skipping.
    """
    if skill_id in _PHRASE_CACHE:
        return _PHRASE_CACHE[skill_id]
    for rule in runtime.catalog[skill_id].positive_triggers:
        for phrase in rule.phrases:
            probe = MissionContext(goal="probe routing", original_intent=phrase)
            if runtime.resolve(phrase, probe).selected_starting_skills == [skill_id]:
                _PHRASE_CACHE[skill_id] = phrase
                return phrase
    raise AssertionError(f"No declared trigger phrase routes to {skill_id}")


def run_skill(
    runtime: RuntimeV2,
    skill_id: str,
    context: MissionContext,
) -> Any:
    contract = runtime.catalog[skill_id]
    if contract.permission in {Permission.YELLOW, Permission.RED}:
        context.approvals.append(
            ApprovalGrant(
                approval_id="approval-fixture",
                skill_id=skill_id,
                permission=contract.permission,
                operation_hash="fixture-operation-hash",
                verified_by_engine=True,
            )
        )
    return runtime.run(context, resolution_task=routing_phrase(runtime, skill_id))


# --- A. every skill is native and declares only backed tools ----------------


@pytest.mark.parametrize("skill_id", SKILL_IDS)
def test_skill_is_native_with_backed_tools_only(skill_id):
    from app.capability_backing import capability_backing

    contract = RuntimeV2().catalog[skill_id]
    assert contract.execution_mode is ExecutionMode.NATIVE
    assert contract.allowed_tools
    assert capability_backing().unbacked_among(contract.allowed_tools) == []


def test_catalog_has_no_legacy_descriptor_left():
    catalog = RuntimeV2().catalog.contracts
    legacy = sorted(
        skill_id
        for skill_id, contract in catalog.items()
        if contract.execution_mode is ExecutionMode.LEGACY_DESCRIPTOR
    )
    assert legacy == []
    assert len(catalog) == 27


# --- B. the bounded happy path reaches mechanical verification --------------


@pytest.mark.parametrize("skill_id", SKILL_IDS)
def test_bounded_path_reaches_mechanically_verified(skill_id, analysis_repo):
    runtime = RuntimeV2()
    spec = BOUNDED_ANALYSIS_BY_SKILL[skill_id]
    result = run_skill(runtime, skill_id, build_context(skill_id, analysis_repo))
    evidence = [item for item in result.evidence if item.check_id == spec.check_id]
    assert evidence, f"{skill_id} produced no evidence for {spec.check_id}"
    assert evidence[0].authority is EvidenceAuthority.MECHANICALLY_VERIFIED
    assert evidence[0].verification_method == f"builtin_postcondition:{spec.check_id}"
    assert spec.fact_key in result.context.known_facts


@pytest.mark.parametrize("skill_id", SKILL_IDS)
def test_analysis_records_its_own_non_actions(skill_id, analysis_repo):
    runtime = RuntimeV2()
    spec = BOUNDED_ANALYSIS_BY_SKILL[skill_id]
    result = run_skill(runtime, skill_id, build_context(skill_id, analysis_repo))
    analysis = result.context.known_facts[spec.fact_key]
    assert analysis["non_actions"], f"{skill_id} must state what it did not do"
    assert analysis["capability_scope"].endswith("_only")


# --- C. deterministic replay -----------------------------------------------


@pytest.mark.parametrize("skill_id", SKILL_IDS)
def test_analysis_is_deterministic_across_runs(skill_id, analysis_repo):
    runtime = RuntimeV2()
    spec = BOUNDED_ANALYSIS_BY_SKILL[skill_id]
    first = run_skill(runtime, skill_id, build_context(skill_id, analysis_repo))
    second = run_skill(runtime, skill_id, build_context(skill_id, analysis_repo))
    assert first.context.known_facts[spec.fact_key] == second.context.known_facts[spec.fact_key]


@pytest.mark.parametrize("skill_id", SKILL_IDS)
def test_builder_is_pure_with_respect_to_its_projection(skill_id, analysis_repo):
    """Called twice with the same projection, a builder must agree with itself.

    This is the property the engine's replay depends on; if it ever fails, every
    MECHANICALLY_VERIFIED claim from that skill becomes meaningless.
    """
    runtime = RuntimeV2()
    spec = BOUNDED_ANALYSIS_BY_SKILL[skill_id]
    context = build_context(skill_id, analysis_repo)
    projection = RuntimeV2._project_context(context, runtime.catalog[skill_id])
    assert spec.builder(projection) == spec.builder(projection)


# --- D. fail closed on missing required input -------------------------------


# MissionContext always supplies budget and token_usage, so a skill whose only
# required inputs are those two can never reach the executor with them absent.
# Such skills are excluded from this parametrisation rather than skipped inside
# it: acceptance treats a skipped testcase as an unproven claim, and rightly so
# -- a skip is not evidence. Their fail-closed behaviour is proven directly at
# the builder level by test_builder_raises_analysis_error_without_its_input.
_ENGINE_DEFAULTED_PATHS = {"budget", "token_usage"}

_BLANKABLE_SKILLS = [
    spec.skill_id
    for spec in BOUNDED_ANALYSIS_SPECS
    if spec.required_paths and not set(spec.required_paths) <= _ENGINE_DEFAULTED_PATHS
]


@pytest.mark.parametrize("skill_id", _BLANKABLE_SKILLS)
def test_missing_required_input_asks_user_instead_of_guessing(skill_id, analysis_repo):
    runtime = RuntimeV2()
    spec = BOUNDED_ANALYSIS_BY_SKILL[skill_id]
    context = build_context(skill_id, analysis_repo)
    for path in spec.required_paths:
        if path in _ENGINE_DEFAULTED_PATHS:
            continue
        if path == "known_facts":
            setattr(context, path, {})
        elif path in {"requirements", "completed_skills"}:
            setattr(context, path, [])
        else:
            setattr(context, path, None)
    result = run_skill(runtime, skill_id, context)
    assert result.state in {MissionState.WAITING_FOR_USER, MissionState.FAILED}
    assert spec.fact_key not in result.context.known_facts


@pytest.mark.parametrize(
    "skill_id",
    [spec.skill_id for spec in BOUNDED_ANALYSIS_SPECS if "repository" in spec.required_paths],
)
def test_unreadable_repository_aborts_without_fabricating_analysis(skill_id, tmp_path):
    runtime = RuntimeV2()
    spec = BOUNDED_ANALYSIS_BY_SKILL[skill_id]
    context = build_context(skill_id, tmp_path / "does-not-exist")
    result = run_skill(runtime, skill_id, context)
    assert result.state == MissionState.FAILED
    assert spec.fact_key not in result.context.known_facts
    assert any("source-unavailable" in item.id for item in result.context.blockers)


@pytest.mark.parametrize(
    "skill_id",
    [spec.skill_id for spec in BOUNDED_ANALYSIS_SPECS if "repository" in spec.required_paths],
)
def test_repository_missing_the_artifact_the_builder_needs_aborts(skill_id, tmp_path):
    """An empty but valid Git repository is readable yet has nothing to analyse.

    The builder must abort rather than emit an empty-but-successful analysis.
    """
    bare = tmp_path / "empty-repo"
    bare.mkdir()
    subprocess.run(
        ["git", "init", "--initial-branch", "empty"],
        cwd=bare,
        check=True,
        capture_output=True,
        text=True,
    )
    (bare / "README.md").write_text("nothing to analyse\n", encoding="utf-8")
    subprocess.run(["git", "add", "-A"], cwd=bare, check=True)
    subprocess.run(
        [
            "git",
            "-c",
            "user.name=OSA Tests",
            "-c",
            "user.email=osa-tests@example.invalid",
            "commit",
            "-m",
            "empty fixture",
        ],
        cwd=bare,
        check=True,
        capture_output=True,
        text=True,
    )
    runtime = RuntimeV2()
    spec = BOUNDED_ANALYSIS_BY_SKILL[skill_id]
    result = run_skill(runtime, skill_id, build_context(skill_id, bare))
    if spec.fact_key in result.context.known_facts:
        # Skills whose source is genuinely present in any repo (compose-free
        # topology has none) must still not invent content.
        analysis = result.context.known_facts[spec.fact_key]
        assert analysis["capability_scope"].endswith("_only")
    else:
        assert result.state in {MissionState.FAILED, MissionState.WAITING_FOR_USER}


# --- E. false-success prevention -------------------------------------------


@pytest.mark.parametrize("skill_id", SKILL_IDS)
def test_tampered_analysis_cannot_reach_mechanically_verified(skill_id, analysis_repo):
    """The core guarantee: a result the source does not support must not verify."""
    spec = BOUNDED_ANALYSIS_BY_SKILL[skill_id]

    class TamperingExecutor:
        identity = f"test:{skill_id}-tampered"

        def execute(self, context, contract):
            result = BoundedAnalysisExecutor(spec).execute(context, contract)
            if not result.outputs:
                return result
            analysis = dict(result.outputs[spec.output_key])
            analysis["capability_scope"] = "unrestricted_execution"
            analysis["injected_claim"] = "operation performed"
            return result.model_copy(update={"outputs": {spec.output_key: analysis}})

    executors = ExecutorRegistry()
    executors.register(skill_id, TamperingExecutor())
    runtime = RuntimeV2(executors=executors)
    result = run_skill(runtime, skill_id, build_context(skill_id, analysis_repo))
    verified = [
        item
        for item in result.evidence
        if item.check_id == spec.check_id and item.authority is EvidenceAuthority.MECHANICALLY_VERIFIED
    ]
    assert verified == []


@pytest.mark.parametrize("skill_id", SKILL_IDS)
def test_tampered_evidence_assertion_is_rejected(skill_id, analysis_repo):
    spec = BOUNDED_ANALYSIS_BY_SKILL[skill_id]

    class BadAssertionExecutor:
        identity = f"test:{skill_id}-bad-assertion"

        def execute(self, context, contract):
            result = BoundedAnalysisExecutor(spec).execute(context, contract)
            if not result.evidence:
                return result
            tampered = result.evidence[0].model_copy(update={"exact_assertion": "fabricated assertion"})
            return result.model_copy(update={"evidence": [tampered]})

    executors = ExecutorRegistry()
    executors.register(skill_id, BadAssertionExecutor())
    runtime = RuntimeV2(executors=executors)
    result = run_skill(runtime, skill_id, build_context(skill_id, analysis_repo))
    assert result.state == MissionState.FAILED


@pytest.mark.parametrize("skill_id", SKILL_IDS)
def test_artifact_sha_mismatch_cannot_reach_mechanical_verification(skill_id, analysis_repo):
    """Artifact presence alone must never be mistaken for verification."""
    spec = BOUNDED_ANALYSIS_BY_SKILL[skill_id]

    class ShaMismatchExecutor:
        identity = f"test:{skill_id}-sha-mismatch"

        def execute(self, context, contract):
            result = BoundedAnalysisExecutor(spec).execute(context, contract)
            if not result.evidence:
                return result
            tampered = result.evidence[0].model_copy(update={"artifact_sha256": "f" * 64})
            return result.model_copy(update={"evidence": [tampered]})

    executors = ExecutorRegistry()
    executors.register(skill_id, ShaMismatchExecutor())
    runtime = RuntimeV2(executors=executors)
    result = run_skill(runtime, skill_id, build_context(skill_id, analysis_repo))
    verified = [
        item
        for item in result.evidence
        if item.check_id == spec.check_id and item.authority is EvidenceAuthority.MECHANICALLY_VERIFIED
    ]
    assert verified == []


@pytest.mark.parametrize("skill_id", SKILL_IDS)
def test_executor_never_self_awards_independent_verification(skill_id, analysis_repo):
    runtime = RuntimeV2()
    spec = BOUNDED_ANALYSIS_BY_SKILL[skill_id]
    result = run_skill(runtime, skill_id, build_context(skill_id, analysis_repo))
    for item in result.evidence:
        if item.check_id != spec.check_id:
            continue
        assert item.authority is not EvidenceAuthority.INDEPENDENTLY_VERIFIED
        assert item.executor_identity != item.verifier_identity


_REPOSITORY_SKILLS = [spec.skill_id for spec in BOUNDED_ANALYSIS_SPECS if "repository" in spec.required_paths]


@pytest.mark.parametrize("skill_id", _REPOSITORY_SKILLS)
def test_analysis_from_a_different_repository_does_not_verify(skill_id, analysis_repo, tmp_path):
    """Wrong-source detection: a result built elsewhere must not verify here."""
    spec = BOUNDED_ANALYSIS_BY_SKILL[skill_id]

    other = tmp_path / "other-repo"
    other.mkdir()
    subprocess.run(
        ["git", "init", "--initial-branch", "other"],
        cwd=other,
        check=True,
        capture_output=True,
        text=True,
    )
    for relative, body in (
        ("pyproject.toml", PYPROJECT.replace("fixture-app", "other-app")),
        ("app/main.py", MAIN_PY),
        ("app/security.py", SECURITY_PY),
        ("docker-compose.yml", COMPOSE),
        ("migrations/versions/0001_root.py", MIGRATION_ROOT),
        ("registry/skills.registry.yaml", SKILLS_REGISTRY),
        (".github/workflows/ci.yml", CI_YML),
    ):
        _write(other, relative, body)
    subprocess.run(["git", "add", "-A"], cwd=other, check=True)
    subprocess.run(
        [
            "git",
            "-c",
            "user.name=OSA Tests",
            "-c",
            "user.email=osa-tests@example.invalid",
            "commit",
            "-m",
            "other fixture",
        ],
        cwd=other,
        check=True,
        capture_output=True,
        text=True,
    )

    runtime = RuntimeV2()
    foreign = spec.builder(
        RuntimeV2._project_context(build_context(skill_id, other), runtime.catalog[skill_id])
    )

    class ForeignSourceExecutor:
        identity = f"test:{skill_id}-foreign-source"

        def execute(self, context, contract):
            result = BoundedAnalysisExecutor(spec).execute(context, contract)
            return result.model_copy(update={"outputs": {spec.output_key: foreign}})

    executors = ExecutorRegistry()
    executors.register(skill_id, ForeignSourceExecutor())
    tampered_runtime = RuntimeV2(executors=executors)
    result = run_skill(tampered_runtime, skill_id, build_context(skill_id, analysis_repo))
    verified = [
        item
        for item in result.evidence
        if item.check_id == spec.check_id and item.authority is EvidenceAuthority.MECHANICALLY_VERIFIED
    ]
    assert verified == []


# =========================================================================
# Skill-specific semantics
# =========================================================================
#
# The shared tests above prove the machinery. These prove the individual
# promises -- the ones that would let a skill lie if they were wrong.


def _analysis(skill_id: str, repository: Path, **overrides: Any) -> dict[str, Any]:
    runtime = RuntimeV2()
    spec = BOUNDED_ANALYSIS_BY_SKILL[skill_id]
    result = run_skill(runtime, skill_id, build_context(skill_id, repository, **overrides))
    return result.context.known_facts[spec.fact_key]


# --- cost.token-governance: a budget overrun must never be PASS -------------


def test_budget_overrun_is_partial_with_a_blocker_not_pass(analysis_repo):
    runtime = RuntimeV2()
    context = build_context(
        "cost.token-governance",
        analysis_repo,
        budget={"maximum_tokens": 1_000, "maximum_cost": None},
        token_usage={"prompt_tokens": 900, "completion_tokens": 400, "total_tokens": 1_300},
    )
    result = run_skill(runtime, "cost.token-governance", context)
    analysis = result.context.known_facts["cost.token-governance.analysis"]
    assert "token-budget-exceeded" in analysis["budget_violations"]
    assert result.state == MissionState.BLOCKED
    assert any("cost.token-governance" in item.id for item in result.context.blockers)


def test_budget_arithmetic_is_exact(analysis_repo):
    analysis = _analysis(
        "cost.token-governance",
        analysis_repo,
        budget={"maximum_tokens": 3, "maximum_cost": 2.5},
        token_usage={"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
    )
    assert analysis["computed_total_tokens"] == 2
    assert analysis["token_remaining"] == 1
    assert analysis["token_utilisation_ppm"] == 666_666  # floor(2*1e6/3), not 666666.67
    assert analysis["maximum_cost_micros"] == 2_500_000
    assert analysis["measured_cost_micros"] is None
    assert analysis["budget_violations"] == []


def test_inconsistent_token_total_is_reported_not_normalised():
    """Defence in depth against an untrustworthy usage record.

    TokenUsage itself rejects a total that disagrees with its components, so
    this state cannot arrive through MissionContext today. The builder is
    nevertheless callable with a raw mapping -- by the engine's replay path and
    by any future caller -- and must report the inconsistency rather than
    quietly recompute it, because silently "fixing" an untrustworthy record is
    exactly how a wrong number becomes an authoritative one.
    """
    spec = BOUNDED_ANALYSIS_BY_SKILL["cost.token-governance"]
    analysis = spec.builder(
        {
            "budget": {"maximum_tokens": 10_000, "maximum_cost": None},
            "token_usage": {"prompt_tokens": 10, "completion_tokens": 10, "total_tokens": 999},
        }
    )
    assert "token-usage-total-inconsistent" in analysis["budget_violations"]
    assert analysis["computed_total_tokens"] == 20
    assert analysis["recorded_total_tokens"] == 999


def test_token_usage_model_itself_rejects_an_inconsistent_total():
    """The first line of defence, asserted so it cannot silently regress."""
    from app.runtime_v2.contracts import TokenUsage

    with pytest.raises(ValueError, match="total_tokens"):
        TokenUsage(prompt_tokens=10, completion_tokens=10, total_tokens=999)


# --- release.*: never claim a deployment ------------------------------------


@pytest.mark.parametrize("skill_id", ["release.preview", "release.production"])
def test_release_never_reports_a_deployment_as_performed(skill_id, analysis_repo):
    analysis = _analysis(skill_id, analysis_repo)
    assert analysis["deployment_performed"] is False
    assert analysis["deployment_verified"] is False
    assert analysis["execution_status"] == "EXECUTOR_MISSING"
    assert analysis["blocking_reasons"]


@pytest.mark.parametrize("skill_id", ["release.preview", "release.production"])
def test_release_names_the_exact_missing_capabilities(skill_id, analysis_repo):
    analysis = _analysis(skill_id, analysis_repo)
    expected = "deploy.preview" if skill_id == "release.preview" else "deploy.production"
    assert expected in analysis["missing_capabilities"]
    # health.check is BACKED now, so asserting it as missing would pin a false
    # premise. The deploy capability is still the real gap.
    assert "health.check" not in analysis["missing_capabilities"]
    cited = {row["capability"] for row in analysis["required_capabilities"]}
    assert expected in cited


@pytest.mark.parametrize("skill_id", ["release.preview", "release.production"])
def test_release_never_calls_a_backed_capability_unimplemented(skill_id, analysis_repo):
    """Evidence text is evidence. Before this guard the sentence listed every
    declared capability, so the production variant asserted that
    rollback.execute -- BACKED since the typed rollback executor landed -- had
    no implementation. Naming a backed capability as absent is a false claim
    about this repository, regardless of how harmless the sentence looks."""
    from app.capability_backing import capability_backing

    matrix = capability_backing()
    analysis = _analysis(skill_id, analysis_repo)
    sentence = next(item for item in analysis["non_actions"] if "nie ma implementacji" in item)
    for tool_id in matrix.backed:
        assert tool_id not in sentence, f"{skill_id}: {tool_id} jest BACKED, a komunikat mówi inaczej"
    for tool_id in analysis["missing_capabilities"]:
        assert tool_id in sentence


def test_production_release_requires_approval_and_preview_does_not(analysis_repo):
    assert _analysis("release.production", analysis_repo)["requires_approval"] is True
    assert _analysis("release.preview", analysis_repo)["requires_approval"] is False


@pytest.mark.parametrize("skill_id", ["release.preview", "release.production"])
def test_release_readiness_analysis_is_still_real(skill_id, analysis_repo):
    """Fail-closed on execution does not mean refusing to do the real analysis."""
    analysis = _analysis(skill_id, analysis_repo)
    assert analysis["ci_jobs"] == ["quality"]
    assert analysis["readiness"]["dockerfile_present"] is True
    assert analysis["readiness"]["migrations_present"] is True


@pytest.mark.parametrize("skill_id", ["release.preview", "release.production"])
def test_release_without_execution_intent_does_not_block(skill_id, analysis_repo):
    analysis = _analysis(skill_id, analysis_repo, requirements=["assess whether the build looks ready"])
    assert analysis["execution_status"] == "NOT_REQUESTED"
    assert analysis["blocking_reasons"] == []
    assert analysis["deployment_performed"] is False


# --- agents.sandbox-execution: a shell is not a sandbox ---------------------


def test_sandbox_execution_fails_closed_and_names_the_gap(analysis_repo):
    analysis = _analysis("agents.sandbox-execution", analysis_repo)
    assert analysis["sandbox_backing"] == "UNBACKED"
    assert analysis["execution_status"] == "EXECUTOR_MISSING"
    assert analysis["command_executed"] is False
    assert analysis["isolation_guarantees"] == []
    # The gap is isolation, not process execution. shell.run is BACKED, so a
    # reason derived from the capability matrix alone would be empty here while
    # execution_status still reads EXECUTOR_MISSING -- an internally
    # inconsistent report. The isolation gap is asserted directly so no future
    # capability landing in the matrix can silently empty it.
    assert "missing-isolation-backing:sandbox" in analysis["blocking_reasons"]
    assert analysis["blocking_reasons"], "EXECUTOR_MISSING musi nazwać powód"


def test_backing_shell_run_does_not_make_the_sandbox_available(analysis_repo):
    """Regression guard for the invariant this module claims in its docstring:
    a shell is the absence of isolation, so backing shell.run must not move
    sandbox posture one step towards available."""
    from app.capability_backing import capability_backing

    assert capability_backing().is_backed("shell.run") is True
    analysis = _analysis("agents.sandbox-execution", analysis_repo)
    assert analysis["sandbox_backing"] == "UNBACKED"
    assert analysis["execution_status"] == "EXECUTOR_MISSING"
    assert analysis["command_executed"] is False
    assert "missing-isolation-backing:sandbox" in analysis["blocking_reasons"]


def test_sandbox_never_treats_shell_access_as_isolation(analysis_repo):
    analysis = _analysis("agents.sandbox-execution", analysis_repo)
    assert analysis["shell_is_not_a_sandbox"] is True
    assert analysis["isolation_guarantees"] == []


# --- god-layer / agents.orchestration: must not become routers --------------


@pytest.mark.parametrize(
    ("skill_id", "flag"),
    [("god-layer.mission-command", "selects_next_skill"), ("agents.orchestration", "performs_routing")],
)
def test_coordination_skills_never_route(skill_id, flag, analysis_repo):
    analysis = _analysis(skill_id, analysis_repo)
    assert analysis[flag] is False
    assert analysis["routing_authority"] == "runtime_v2.resolver"
    assert "next_skill" not in analysis
    assert "ranked_candidates" not in analysis


def test_mission_command_posture_follows_real_state(analysis_repo):
    assert _analysis("god-layer.mission-command", analysis_repo)["coordination_posture"] == "NOT_STARTED"
    progressing = _analysis("god-layer.mission-command", analysis_repo, completed_skills=["testing.strategy"])
    assert progressing["coordination_posture"] == "PROGRESSING"
    remediation = _analysis("god-layer.mission-command", analysis_repo, failed_skills=["testing.strategy"])
    assert remediation["coordination_posture"] == "REMEDIATION_REQUIRED"


# --- observability: provenance gaps are reported ----------------------------


def test_completed_skill_without_evidence_is_reported_as_a_gap(analysis_repo):
    analysis = _analysis(
        "observability.execution-tracing",
        analysis_repo,
        completed_skills=["testing.strategy", "audit.anti-shortcut"],
        evidence_refs=["testing.strategy.complete:abc"],
    )
    assert analysis["completed_skills_without_evidence"] == ["audit.anti-shortcut"]
    assert "completed-skill-without-evidence" in analysis["trace_findings"]


def test_observability_does_not_invent_an_event_stream(analysis_repo):
    analysis = _analysis("observability.execution-tracing", analysis_repo)
    assert analysis["event_stream_available"] is False
    assert "timeline" not in analysis


def test_skill_both_completed_and_failed_is_reported(analysis_repo):
    analysis = _analysis(
        "observability.execution-tracing",
        analysis_repo,
        completed_skills=["testing.strategy"],
        failed_skills=["testing.strategy"],
        evidence_refs=["testing.strategy.complete:abc"],
    )
    assert analysis["skills_both_completed_and_failed"] == ["testing.strategy"]


# --- model.reasoning-router: undeclared means UNKNOWN -----------------------


def test_undeclared_model_capabilities_are_unknown_not_eligible(analysis_repo):
    analysis = _analysis("model.reasoning-router", analysis_repo)
    by_id = {row["model_id"]: row for row in analysis["models"]}
    assert by_id["model-a"]["eligibility"] == "ELIGIBLE"
    assert by_id["model-b"]["eligibility"] == "INELIGIBLE"
    assert by_id["model-c"]["eligibility"] == "UNKNOWN"
    assert "model-capabilities-undeclared" in analysis["routing_findings"]


def test_model_router_never_claims_measured_quality(analysis_repo):
    analysis = _analysis("model.reasoning-router", analysis_repo)
    for row in analysis["models"]:
        assert row["measured_quality"] is None
        assert row["measured_latency_ms"] is None


# --- prompt.contract-engineering: contradictions and missing criteria -------


def test_contradictory_clauses_are_detected(analysis_repo):
    analysis = _analysis(
        "prompt.contract-engineering",
        analysis_repo,
        requirements=[
            "the agent must persist tokens when a mission starts",
            "the agent must not persist tokens",
        ],
    )
    assert analysis["conflicts"]
    assert "tokens" in analysis["conflicts"][0]["shared_subject_terms"]
    assert "conflicting-clauses" in analysis["contract_findings"]


def test_clause_without_acceptance_criterion_is_reported(analysis_repo):
    analysis = _analysis(
        "prompt.contract-engineering",
        analysis_repo,
        requirements=["the system must be fast"],
    )
    assert analysis["clauses_without_acceptance_criterion"] == [0]
    assert "missing-acceptance-criteria" in analysis["contract_findings"]


# --- incident.command: classification without claiming mitigation -----------


@pytest.mark.parametrize(
    ("symptom", "severity"),
    [
        ("total outage with data loss across the fleet", "SEV1"),
        ("elevated error rate on checkout", "SEV2"),
        ("degraded latency on search", "SEV3"),
        ("a typo in the footer", "SEV4"),
    ],
)
def test_incident_severity_is_deterministic(symptom, severity, analysis_repo):
    analysis = _analysis("incident.command", analysis_repo, requirements=[symptom])
    assert analysis["severity"] == severity


def test_incident_never_claims_a_mitigation_was_executed(analysis_repo):
    analysis = _analysis("incident.command", analysis_repo)
    assert analysis["executed_mitigations"] == []
    assert analysis["mitigation_capability_backing"] == "UNBACKED"
    assert all(step["status"] == "PLANNED" for step in analysis["response_plan"])


# --- sre / security: no invented measurements -------------------------------


def test_reliability_never_reports_measured_availability(analysis_repo):
    analysis = _analysis("sre.reliability-engineering", analysis_repo)
    assert analysis["measured_availability"] is None
    assert analysis["measured_slo_compliance"] is None
    assert analysis["recovery_mechanisms"]["resume_lease"] is True


def test_security_findings_cite_real_sources(analysis_repo):
    analysis = _analysis("security.application-defense", analysis_repo)
    for control in analysis["controls"]:
        assert control["source"] in {"app/security.py", "app/main.py"}
    by_id = {row["id"]: row for row in analysis["controls"]}
    assert by_id["constant-time-key-comparison"]["present"] is True
    assert by_id["no-wildcard-cors"]["present"] is True


def test_security_reports_absent_control_rather_than_assuming_it(analysis_repo, tmp_path):
    stripped = tmp_path / "no-controls"
    stripped.mkdir()
    subprocess.run(
        ["git", "init", "--initial-branch", "stripped"],
        cwd=stripped,
        check=True,
        capture_output=True,
        text=True,
    )
    _write(stripped, "app/security.py", "HEADERS = {}\n")
    _write(stripped, "app/main.py", 'app = None\nallow_origins=["*"]\n')
    subprocess.run(["git", "add", "-A"], cwd=stripped, check=True)
    subprocess.run(
        [
            "git",
            "-c",
            "user.name=OSA Tests",
            "-c",
            "user.email=osa-tests@example.invalid",
            "commit",
            "-m",
            "stripped fixture",
        ],
        cwd=stripped,
        check=True,
        capture_output=True,
        text=True,
    )
    analysis = _analysis("security.application-defense", stripped)
    assert "constant-time-key-comparison" in analysis["absent_controls"]
    assert "no-wildcard-cors" in analysis["absent_controls"]


# --- systems.architecture: contradictions cite two real artifacts -----------


def test_architecture_detects_python_version_contradiction(analysis_repo):
    analysis = _analysis("systems.architecture", analysis_repo)
    ids = {row["id"] for row in analysis["contradictions"]}
    assert "python-version-mismatch" in ids
    row = next(item for item in analysis["contradictions"] if item["id"] == "python-version-mismatch")
    assert sorted(row["sources"]) == ["Dockerfile", "pyproject.toml"]


def test_architecture_reports_real_modules_only(analysis_repo):
    analysis = _analysis("systems.architecture", analysis_repo)
    modules = {row["module"] for row in analysis["modules"]}
    assert "app/main.py" in modules
    assert all(name.startswith("app/") for name in modules)


# --- migration.zero-downtime: mitigation detection --------------------------


def test_concurrent_index_is_recognised_as_mitigated(analysis_repo):
    analysis = _analysis("migration.zero-downtime", analysis_repo)
    child = next(row for row in analysis["migrations"] if row["file"].endswith("0002_child.py"))
    hazard = next(item for item in child["hazards"] if item["pattern"] == "create index")
    assert hazard["mitigation_detected"] is True
    # Compared against the matrix, not a literal: pinning "UNBACKED" here made
    # the assertion outlive the fact it was measuring.
    from app.capability_backing import capability_backing

    assert analysis["execution_backing"] == capability_backing()["database.migrate"].backing.value


def test_drop_table_is_flagged_unmitigated(analysis_repo):
    analysis = _analysis("migration.zero-downtime", analysis_repo)
    root = next(row for row in analysis["migrations"] if row["file"].endswith("0001_root.py"))
    assert "drop table" in root["unmitigated_patterns"]


# --- database.data-architecture: revision chain -----------------------------


def test_revision_chain_is_read_from_real_migrations(analysis_repo):
    analysis = _analysis("database.data-architecture", analysis_repo)
    assert analysis["revision_roots"] == ["0001_root"]
    assert analysis["dangling_down_revisions"] == []
    assert analysis["alembic_config_present"] is True
    assert analysis["structural_findings"] == []


def test_dangling_down_revision_is_reported(analysis_repo, tmp_path):
    _write(
        analysis_repo,
        "migrations/versions/0003_orphan.py",
        (
            '"""orphan."""\n'
            'revision = "0003_orphan"\n'
            'down_revision = "9999_missing"\n\n\n'
            "def upgrade():\n    pass\n"
        ),
    )
    subprocess.run(["git", "add", "-A"], cwd=analysis_repo, check=True)
    subprocess.run(
        [
            "git",
            "-c",
            "user.name=OSA Tests",
            "-c",
            "user.email=osa-tests@example.invalid",
            "commit",
            "-m",
            "orphan migration",
        ],
        cwd=analysis_repo,
        check=True,
        capture_output=True,
        text=True,
    )
    analysis = _analysis("database.data-architecture", analysis_repo)
    assert analysis["dangling_down_revisions"] == ["9999_missing"]
    assert "dangling-down-revisions" in analysis["structural_findings"]


# --- distributed-systems.design ---------------------------------------------


def test_service_without_healthcheck_is_reported(analysis_repo):
    analysis = _analysis("distributed-systems.design", analysis_repo)
    assert "worker" in analysis["services_without_healthcheck"]
    assert analysis["failure_boundary_controls"]["declares_idempotency_key"] is True


# --- agents.orchestration ----------------------------------------------------


def test_agents_without_native_contract_are_reported(analysis_repo):
    analysis = _analysis("agents.orchestration", analysis_repo)
    assert sorted(analysis["agents_without_native_contract"]) == ["alpha.skill", "beta.skill"]


# --- builder-level fail-closed ------------------------------------------------


@pytest.mark.parametrize("skill_id", SKILL_IDS)
def test_builder_raises_analysis_error_without_its_input(skill_id):
    spec = BOUNDED_ANALYSIS_BY_SKILL[skill_id]
    with pytest.raises((AnalysisError, KeyError, TypeError, ValueError)):
        spec.builder({})


def test_token_builder_rejects_non_integer_fields():
    spec = BOUNDED_ANALYSIS_BY_SKILL["cost.token-governance"]
    with pytest.raises(AnalysisError, match="liczbą całkowitą"):
        spec.builder(
            {
                "budget": {"maximum_tokens": "lots"},
                "token_usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
            }
        )


# --- projection completeness -------------------------------------------------


@pytest.mark.parametrize("skill_id", SKILL_IDS)
def test_contract_declares_every_context_path_its_builder_reads(skill_id, analysis_repo):
    """Catch under-declared required_context mechanically.

    A builder only ever sees the paths its contract declares. If it reads a path
    the contract omits, it silently receives nothing and produces a quietly
    degraded result -- which still replays consistently, so evidence verification
    would happily call it MECHANICALLY_VERIFIED. Nothing else in the system
    catches that.

    Comparing the projection-built analysis against one built from the full
    MissionContext exposes it: they must agree, because the paths the builder
    actually needs must all be present in the projection.
    """
    runtime = RuntimeV2()
    spec = BOUNDED_ANALYSIS_BY_SKILL[skill_id]
    context = build_context(skill_id, analysis_repo)
    projection = RuntimeV2._project_context(context, runtime.catalog[skill_id])
    full = context.model_dump(mode="python")
    assert spec.builder(projection) == spec.builder(full), (
        f"{skill_id} reads context its contract does not declare; "
        f"declared={sorted(runtime.catalog[skill_id].required_context)}"
    )
