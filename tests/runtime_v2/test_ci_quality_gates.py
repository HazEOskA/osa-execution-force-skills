"""Behavioral tests for the ci.quality-gates native migration.

Pattern-A (real, read-only execution): the inventory is parsed from the
repository's own .github/workflows/ci.yml. The independent mechanical
postcondition reparses that same file and requires byte-exact equality, so
an inventory listing a gate the workflow does not declare -- or claiming a
gate passed -- cannot reach MECHANICALLY_VERIFIED.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from app.runtime_v2.contracts import (
    EvidenceAuthority,
    ExecutionMode,
    MissionContext,
    MissionState,
    Permission,
)
from app.runtime_v2.engine import (
    CiQualityGatesExecutor,
    ExecutorRegistry,
    RuntimeV2,
)

CI_TASK = "ci quality gates: inventory the pipeline lint and coverage"

CI_WORKFLOW = """name: CI
on: [push]
jobs:
  quality:
    name: Quality gates
    runs-on: ubuntu-24.04
    steps:
      - uses: actions/checkout@v4
      - name: Lint
        run: ruff check .
      - name: Types
        run: mypy app
  tests:
    name: Test suite
    runs-on: ubuntu-24.04
    needs: quality
    steps:
      - name: Pytest
        run: |
          pytest -q
          pytest --cov=app --cov-fail-under=100
"""


def _git_commit(repository: Path, message: str) -> str:
    subprocess.run(["git", "add", "-A"], cwd=repository, check=True)
    subprocess.run(
        [
            "git",
            "-c",
            "user.name=OSA Tests",
            "-c",
            "user.email=osa-tests@example.invalid",
            "commit",
            "-m",
            message,
        ],
        cwd=repository,
        check=True,
        capture_output=True,
        text=True,
    )
    return subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=repository, text=True).strip()


def _init_repository(root: Path, name: str, workflow: str | None) -> tuple[Path, str, str]:
    repository = root / name
    repository.mkdir()
    subprocess.run(
        ["git", "init", "--initial-branch", "ci-proof"],
        cwd=repository,
        check=True,
        capture_output=True,
        text=True,
    )
    if workflow is not None:
        workflow_dir = repository / ".github" / "workflows"
        workflow_dir.mkdir(parents=True)
        (workflow_dir / "ci.yml").write_text(workflow, encoding="utf-8")
    else:
        (repository / "README.md").write_text("no workflow\n", encoding="utf-8")
    commit_sha = _git_commit(repository, "ci fixture")
    return repository, "ci-proof", commit_sha


@pytest.fixture
def ci_repository(tmp_path: Path) -> tuple[Path, str, str]:
    return _init_repository(tmp_path, "ci-source", CI_WORKFLOW)


def _context(ci_repository: tuple[Path, str, str]) -> MissionContext:
    repository, branch, commit_sha = ci_repository
    return MissionContext(
        goal="Inventory CI gates",
        original_intent=CI_TASK,
        repository=str(repository),
        branch=branch,
        commit_sha=commit_sha,
    )


def _runtime_with_ci(executor) -> RuntimeV2:
    executors = ExecutorRegistry()
    executors.register("ci.quality-gates", executor)
    return RuntimeV2(executors=executors)


# A. contract shape ------------------------------------------------------------


def test_contract_is_native_and_cannot_run_tests():
    runtime = RuntimeV2()
    contract = runtime.catalog["ci.quality-gates"]
    assert contract.execution_mode is ExecutionMode.NATIVE
    assert contract.allowed_tools == ["evidence.append"]
    assert contract.permission is Permission.GREEN
    # An inventory skill must not hold the tool that would let it claim a run.
    assert "tests.run" not in contract.allowed_tools


# B. the inventory mirrors the real workflow ------------------------------------


def test_inventory_reflects_every_declared_job(ci_repository):
    runtime = RuntimeV2()
    result = runtime.run(_context(ci_repository))
    assert result.state == MissionState.COMPLETED
    inventory = result.context.known_facts["ci.quality-gates.inventory"]
    assert inventory["workflow_name"] == "CI"
    assert inventory["job_count"] == 2
    job_ids = [job["job_id"] for job in inventory["jobs"]]
    assert job_ids == ["quality", "tests"]


def test_inventory_records_real_command_lines(ci_repository):
    runtime = RuntimeV2()
    result = runtime.run(_context(ci_repository))
    inventory = result.context.known_facts["ci.quality-gates.inventory"]
    quality = next(job for job in inventory["jobs"] if job["job_id"] == "quality")
    lint = next(step for step in quality["steps"] if step["name"] == "Lint")
    assert lint["runs_command"] is True
    assert lint["command_lines"] == ["ruff check ."]

    tests = next(job for job in inventory["jobs"] if job["job_id"] == "tests")
    pytest_step = tests["steps"][0]
    assert pytest_step["command_lines"] == [
        "pytest -q",
        "pytest --cov=app --cov-fail-under=100",
    ]


def test_inventory_records_uses_steps_without_claiming_a_command(ci_repository):
    runtime = RuntimeV2()
    result = runtime.run(_context(ci_repository))
    inventory = result.context.known_facts["ci.quality-gates.inventory"]
    quality = next(job for job in inventory["jobs"] if job["job_id"] == "quality")
    checkout = quality["steps"][0]
    assert checkout["uses"] == "actions/checkout@v4"
    assert checkout["runs_command"] is False
    assert checkout["command_lines"] == []


def test_inventory_records_job_dependencies(ci_repository):
    runtime = RuntimeV2()
    result = runtime.run(_context(ci_repository))
    inventory = result.context.known_facts["ci.quality-gates.inventory"]
    tests = next(job for job in inventory["jobs"] if job["job_id"] == "tests")
    assert tests["needs"] == ["quality"]
    quality = next(job for job in inventory["jobs"] if job["job_id"] == "quality")
    assert quality["needs"] == []


def test_inventory_never_claims_a_gate_passed(ci_repository):
    runtime = RuntimeV2()
    result = runtime.run(_context(ci_repository))
    inventory = result.context.known_facts["ci.quality-gates.inventory"]
    assert inventory["capability_scope"] == "read_only_workflow_inventory_only"
    assert any(
        "nie deklaruje" in item.lower() or "Nie zadeklarowano" in item for item in inventory["non_actions"]
    )
    # No field anywhere in the inventory reports an execution result.
    serialized = str(inventory)
    assert "PASSED" not in serialized
    assert "conclusion" not in serialized


# C. fail-closed ----------------------------------------------------------------


def test_missing_repository_asks_user_instead_of_guessing():
    runtime = RuntimeV2()
    context = MissionContext(goal="Inventory CI gates", original_intent=CI_TASK)
    result = runtime.run(context)
    assert result.state == MissionState.WAITING_FOR_USER
    assert result.context.open_questions[0].id == "ci-quality-gates-repository-path"


def test_absent_workflow_aborts_instead_of_inventing_typical_gates(tmp_path):
    repository, _, _ = _init_repository(tmp_path, "no-workflow", None)
    runtime = RuntimeV2()
    context = MissionContext(
        goal="Inventory CI gates",
        original_intent=CI_TASK,
        repository=str(repository),
    )
    result = runtime.run(context)
    assert result.state == MissionState.FAILED
    assert result.context.blockers[0].id == "ci-quality-gates-workflow-unavailable"
    assert "ci.quality-gates.inventory" not in result.context.known_facts


def test_workflow_without_jobs_mapping_aborts(tmp_path):
    repository, _, _ = _init_repository(tmp_path, "no-jobs", "name: CI\non: [push]\n")
    runtime = RuntimeV2()
    context = MissionContext(
        goal="Inventory CI gates",
        original_intent=CI_TASK,
        repository=str(repository),
    )
    result = runtime.run(context)
    assert result.state == MissionState.FAILED
    assert result.context.blockers[0].id == "ci-quality-gates-workflow-unavailable"


def test_job_without_steps_reports_zero_not_invented_steps(tmp_path):
    repository, branch, commit_sha = _init_repository(
        tmp_path,
        "empty-job",
        "name: CI\non: [push]\njobs:\n  placeholder:\n    runs-on: ubuntu-24.04\n",
    )
    runtime = RuntimeV2()
    context = MissionContext(
        goal="Inventory CI gates",
        original_intent=CI_TASK,
        repository=str(repository),
        branch=branch,
        commit_sha=commit_sha,
    )
    result = runtime.run(context)
    assert result.state == MissionState.COMPLETED
    inventory = result.context.known_facts["ci.quality-gates.inventory"]
    assert inventory["jobs"][0]["step_count"] == 0
    assert inventory["jobs"][0]["steps"] == []
    assert inventory["declared_step_count"] == 0


@pytest.mark.parametrize(
    ("name", "workflow"),
    [
        ("unparseable", "name: CI\njobs: [\n"),
        ("job-not-a-mapping", "name: CI\non: [push]\njobs:\n  broken: not-a-mapping\n"),
    ],
)
def test_malformed_workflow_aborts_fail_closed(tmp_path, name, workflow):
    """A workflow the inventory cannot trust must stop the mission rather
    than be partially interpreted into a plausible-looking gate list."""
    repository, _, _ = _init_repository(tmp_path, name, workflow)
    runtime = RuntimeV2()
    context = MissionContext(
        goal="Inventory CI gates",
        original_intent=CI_TASK,
        repository=str(repository),
    )
    result = runtime.run(context)
    assert result.state == MissionState.FAILED
    assert result.context.blockers[0].id == "ci-quality-gates-workflow-unavailable"
    assert "ci.quality-gates.inventory" not in result.context.known_facts


def test_non_mapping_step_is_skipped_not_invented(tmp_path):
    """A malformed step entry is omitted rather than guessed into shape."""
    repository, branch, commit_sha = _init_repository(
        tmp_path,
        "odd-step",
        "name: CI\non: [push]\njobs:\n  quality:\n    runs-on: ubuntu-24.04\n"
        "    steps:\n      - just-a-string\n      - name: Lint\n        run: ruff check .\n",
    )
    runtime = RuntimeV2()
    context = MissionContext(
        goal="Inventory CI gates",
        original_intent=CI_TASK,
        repository=str(repository),
        branch=branch,
        commit_sha=commit_sha,
    )
    result = runtime.run(context)
    assert result.state == MissionState.COMPLETED
    inventory = result.context.known_facts["ci.quality-gates.inventory"]
    steps = inventory["jobs"][0]["steps"]
    assert [step["name"] for step in steps] == ["Lint"]
    assert inventory["declared_step_count"] == 1


def test_list_and_scalar_needs_are_both_normalised(tmp_path):
    repository, branch, commit_sha = _init_repository(
        tmp_path,
        "needs-shapes",
        "name: CI\non: [push]\njobs:\n"
        "  a:\n    runs-on: ubuntu-24.04\n"
        "  b:\n    runs-on: ubuntu-24.04\n"
        "  listed:\n    runs-on: ubuntu-24.04\n    needs: [a, b]\n"
        "  scalar:\n    runs-on: ubuntu-24.04\n    needs: 1\n",
    )
    runtime = RuntimeV2()
    context = MissionContext(
        goal="Inventory CI gates",
        original_intent=CI_TASK,
        repository=str(repository),
        branch=branch,
        commit_sha=commit_sha,
    )
    result = runtime.run(context)
    assert result.state == MissionState.COMPLETED
    jobs = {job["job_id"]: job for job in result.context.known_facts["ci.quality-gates.inventory"]["jobs"]}
    assert jobs["listed"]["needs"] == ["a", "b"]
    assert jobs["scalar"]["needs"] == ["1"]
    assert jobs["a"]["needs"] == []


# D. evidence authority and independent replay ----------------------------------


def test_evidence_reaches_mechanically_verified(ci_repository):
    runtime = RuntimeV2()
    result = runtime.run(_context(ci_repository))
    evidence = [item for item in result.evidence if item.check_id == "ci.quality-gates.complete"]
    assert evidence
    assert evidence[0].authority is EvidenceAuthority.MECHANICALLY_VERIFIED
    assert evidence[0].verification_method == "builtin_postcondition:ci.quality-gates.complete"


def test_invented_gate_cannot_reach_mechanically_verified(ci_repository):
    """An inventory listing a job the workflow does not declare must not verify."""

    class InventingExecutor:
        identity = "test:ci-quality-gates-invented"

        def execute(self, context, contract):
            result = CiQualityGatesExecutor().execute(context, contract)
            inventory = dict(result.outputs["ci_gate_inventory"])
            inventory["jobs"] = list(inventory["jobs"]) + [
                {
                    "job_id": "security-scan",
                    "name": "Security scan",
                    "runs_on": "ubuntu-24.04",
                    "needs": [],
                    "step_count": 0,
                    "steps": [],
                }
            ]
            inventory["job_count"] = len(inventory["jobs"])
            return result.model_copy(update={"outputs": {"ci_gate_inventory": inventory}})

    runtime = _runtime_with_ci(InventingExecutor())
    result = runtime.run(_context(ci_repository))
    assert result.state == MissionState.FAILED


def test_altered_command_line_cannot_reach_mechanically_verified(ci_repository):
    class AlteringExecutor:
        identity = "test:ci-quality-gates-altered"

        def execute(self, context, contract):
            result = CiQualityGatesExecutor().execute(context, contract)
            inventory = dict(result.outputs["ci_gate_inventory"])
            jobs = [dict(job) for job in inventory["jobs"]]
            steps = [dict(step) for step in jobs[0]["steps"]]
            steps[1]["command_lines"] = ["ruff check . --fix"]
            jobs[0]["steps"] = steps
            inventory["jobs"] = jobs
            return result.model_copy(update={"outputs": {"ci_gate_inventory": inventory}})

    runtime = _runtime_with_ci(AlteringExecutor())
    result = runtime.run(_context(ci_repository))
    assert result.state == MissionState.FAILED


def test_engine_rejects_tampered_evidence_assertion(ci_repository):
    class BadEvidenceExecutor:
        identity = "test:ci-quality-gates-bad-evidence"

        def execute(self, context, contract):
            result = CiQualityGatesExecutor().execute(context, contract)
            tampered = result.evidence[0].model_copy(update={"exact_assertion": "fabricated assertion"})
            return result.model_copy(update={"evidence": [tampered]})

    runtime = _runtime_with_ci(BadEvidenceExecutor())
    result = runtime.run(_context(ci_repository))
    assert result.state == MissionState.FAILED


def test_commit_sha_drift_is_rejected_by_the_postcondition(ci_repository):
    runtime = RuntimeV2()
    context = _context(ci_repository)
    context.commit_sha = "f" * 40
    result = runtime.run(context)
    assert result.state == MissionState.FAILED


def test_inventory_is_deterministic_across_runs(ci_repository):
    runtime = RuntimeV2()
    first = runtime.run(_context(ci_repository))
    second = runtime.run(_context(ci_repository))
    assert (
        first.context.known_facts["ci.quality-gates.inventory"]
        == second.context.known_facts["ci.quality-gates.inventory"]
    )
