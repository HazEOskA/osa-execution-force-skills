"""Behavioral tests for the documentation.operational-truth native migration.

Pattern-A (real, read-only execution): presence of every referenced document
is decided by a literal `git ls-files` result. The independent mechanical
postcondition replays those same lookups and requires byte-exact equality,
so an audit reporting PRESENT for an untracked document cannot reach
MECHANICALLY_VERIFIED.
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
    SkillStatus,
)
from app.runtime_v2.engine import (
    DocumentationOperationalTruthExecutor,
    ExecutorRegistry,
    RuntimeV2,
)

DOCS_TASK = "documentation operational-truth: verify the runbook docs"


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


@pytest.fixture
def docs_repository(tmp_path: Path) -> tuple[Path, str, str]:
    repository = tmp_path / "docs-source"
    repository.mkdir()
    subprocess.run(
        ["git", "init", "--initial-branch", "docs-proof"],
        cwd=repository,
        check=True,
        capture_output=True,
        text=True,
    )
    docs = repository / "docs"
    docs.mkdir()
    (docs / "RUNBOOK.md").write_text("runbook body\n", encoding="utf-8")
    (docs / "RECOVERY.md").write_text("recovery body\n", encoding="utf-8")
    (repository / "README.md").write_text("root readme\n", encoding="utf-8")
    commit_sha = _git_commit(repository, "docs fixture")
    return repository, "docs-proof", commit_sha


def _context(
    docs_repository: tuple[Path, str, str],
    requirements: list[str] | None = None,
) -> MissionContext:
    repository, branch, commit_sha = docs_repository
    return MissionContext(
        goal="Audit operational documentation",
        original_intent=DOCS_TASK,
        repository=str(repository),
        branch=branch,
        commit_sha=commit_sha,
        requirements=requirements or [],
    )


def _runtime_with_docs(executor) -> RuntimeV2:
    executors = ExecutorRegistry()
    executors.register("documentation.operational-truth", executor)
    return RuntimeV2(executors=executors)


# A. contract shape ------------------------------------------------------------


def test_contract_is_native_and_cannot_write():
    runtime = RuntimeV2()
    contract = runtime.catalog["documentation.operational-truth"]
    assert contract.execution_mode is ExecutionMode.NATIVE
    assert contract.allowed_tools == ["evidence.append"]
    assert contract.permission is Permission.GREEN
    # An audit skill must not hold the tool that would let it write the docs
    # it is auditing.
    assert "repository.write" not in contract.allowed_tools


# B. presence comes from real git ls-files --------------------------------------


def test_tracked_document_is_reported_present(docs_repository):
    runtime = RuntimeV2()
    result = runtime.run(_context(docs_repository, requirements=["verify docs/RUNBOOK.md is tracked"]))
    assert result.state == MissionState.COMPLETED
    audit = result.context.known_facts["documentation.operational-truth.audit"]
    reference = audit["references"][0]
    assert reference["reference"] == "docs/RUNBOOK.md"
    assert reference["status"] == "PRESENT"
    assert reference["matched_files"] == ["docs/RUNBOOK.md"]
    assert audit["missing_references"] == []


def test_bare_filename_resolves_against_tracked_docs(docs_repository):
    runtime = RuntimeV2()
    result = runtime.run(_context(docs_repository, requirements=["verify RECOVERY.md is tracked"]))
    audit = result.context.known_facts["documentation.operational-truth.audit"]
    reference = audit["references"][0]
    assert reference["reference"] == "RECOVERY.md"
    assert reference["status"] == "PRESENT"
    assert reference["matched_files"] == ["docs/RECOVERY.md"]


def test_untracked_document_is_reported_missing_not_assumed(docs_repository):
    runtime = RuntimeV2()
    result = runtime.run(_context(docs_repository, requirements=["verify docs/DISASTER_PLAN.md is tracked"]))
    audit = result.context.known_facts["documentation.operational-truth.audit"]
    reference = audit["references"][0]
    assert reference["status"] == "MISSING"
    assert reference["matched_files"] == []
    assert audit["missing_references"] == ["docs/DISASTER_PLAN.md"]


def test_missing_document_surfaces_as_blocker_and_partial_not_pass(docs_repository):
    """A missing operational document blocks the mission rather than passing.

    The audit itself succeeded -- but its finding is that a document the
    mission depends on is not tracked, so the engine's honest terminal state
    is BLOCKED, not COMPLETED. Downstream skills must not proceed on the
    assumption that the document exists.
    """
    runtime = RuntimeV2()
    result = runtime.run(
        _context(
            docs_repository,
            requirements=["verify docs/RUNBOOK.md and docs/DISASTER_PLAN.md are tracked"],
        )
    )
    assert result.state == MissionState.BLOCKED
    blockers = [item for item in result.context.blockers if "missing-docs" in item.id]
    assert blockers
    assert "docs/DISASTER_PLAN.md" in blockers[0].reason
    # The present document is still reported truthfully alongside the gap.
    audit = result.context.known_facts["documentation.operational-truth.audit"]
    assert audit["present_references"] == ["docs/RUNBOOK.md"]
    assert audit["missing_references"] == ["docs/DISASTER_PLAN.md"]


def test_all_present_yields_pass_without_blockers(docs_repository):
    runtime = RuntimeV2()
    context = _context(docs_repository, requirements=["verify docs/RUNBOOK.md is tracked"])
    contract = runtime.catalog["documentation.operational-truth"]
    result = DocumentationOperationalTruthExecutor().execute(context.model_dump(mode="python"), contract)
    assert result.status is SkillStatus.PASS
    assert result.memory_patch.add_blockers == []


def test_partial_status_when_a_reference_is_missing(docs_repository):
    runtime = RuntimeV2()
    context = _context(docs_repository, requirements=["verify docs/DISASTER_PLAN.md is tracked"])
    contract = runtime.catalog["documentation.operational-truth"]
    result = DocumentationOperationalTruthExecutor().execute(context.model_dump(mode="python"), contract)
    assert result.status is SkillStatus.PARTIAL
    assert result.memory_patch.add_blockers


def test_audit_lists_real_tracked_docs(docs_repository):
    runtime = RuntimeV2()
    result = runtime.run(_context(docs_repository, requirements=["verify docs/RUNBOOK.md is tracked"]))
    audit = result.context.known_facts["documentation.operational-truth.audit"]
    assert audit["tracked_docs"] == ["docs/RECOVERY.md", "docs/RUNBOOK.md"]
    assert audit["tracked_doc_count"] == 2


def test_audit_declares_it_wrote_and_judged_nothing(docs_repository):
    runtime = RuntimeV2()
    result = runtime.run(_context(docs_repository, requirements=["verify docs/RUNBOOK.md is tracked"]))
    audit = result.context.known_facts["documentation.operational-truth.audit"]
    assert audit["capability_scope"] == "read_only_documentation_audit_only"
    assert any("Nie oceniono" in item for item in audit["non_actions"])
    assert any("Nie utworzono" in item for item in audit["non_actions"])


# C. fail-closed ----------------------------------------------------------------


def test_missing_repository_asks_user_instead_of_guessing():
    runtime = RuntimeV2()
    context = MissionContext(goal="Audit docs", original_intent=DOCS_TASK)
    result = runtime.run(context)
    assert result.state == MissionState.WAITING_FOR_USER
    assert result.context.open_questions[0].id == "documentation-operational-truth-repository-path"


def test_missing_requirements_asks_user(docs_repository):
    runtime = RuntimeV2()
    result = runtime.run(_context(docs_repository, requirements=[]))
    assert result.state == MissionState.WAITING_FOR_USER
    assert result.context.open_questions[0].id == "documentation-operational-truth-requirements"


def test_requirements_without_document_reference_ask_user_instead_of_empty_pass(docs_repository):
    runtime = RuntimeV2()
    result = runtime.run(_context(docs_repository, requirements=["improve the documentation"]))
    assert result.state == MissionState.WAITING_FOR_USER
    assert result.context.open_questions[0].id == "documentation-operational-truth-no-reference"


def test_nonexistent_repository_aborts_without_fabricating_an_audit(tmp_path):
    runtime = RuntimeV2()
    context = MissionContext(
        goal="Audit docs",
        original_intent=DOCS_TASK,
        repository=str(tmp_path / "does-not-exist"),
        requirements=["verify docs/RUNBOOK.md is tracked"],
    )
    result = runtime.run(context)
    assert result.state == MissionState.FAILED
    assert result.context.blockers[0].id == "documentation-operational-truth-unavailable"


# D. evidence authority and independent replay ----------------------------------


def test_evidence_reaches_mechanically_verified(docs_repository):
    runtime = RuntimeV2()
    result = runtime.run(_context(docs_repository, requirements=["verify docs/RUNBOOK.md is tracked"]))
    evidence = [
        item for item in result.evidence if item.check_id == "documentation.operational-truth.complete"
    ]
    assert evidence
    assert evidence[0].authority is EvidenceAuthority.MECHANICALLY_VERIFIED
    assert evidence[0].verification_method == "builtin_postcondition:documentation.operational-truth.complete"


def test_false_present_claim_cannot_reach_mechanically_verified(docs_repository):
    """Reporting an untracked document as PRESENT must not verify."""

    class FalsePresenceExecutor:
        identity = "test:documentation-false-presence"

        def execute(self, context, contract):
            result = DocumentationOperationalTruthExecutor().execute(context, contract)
            audit = dict(result.outputs["documentation_audit"])
            references = [dict(item) for item in audit["references"]]
            references[0]["status"] = "PRESENT"
            references[0]["matched_files"] = ["docs/DISASTER_PLAN.md"]
            audit["references"] = references
            audit["missing_references"] = []
            return result.model_copy(update={"outputs": {"documentation_audit": audit}})

    runtime = _runtime_with_docs(FalsePresenceExecutor())
    result = runtime.run(_context(docs_repository, requirements=["verify docs/DISASTER_PLAN.md is tracked"]))
    assert result.state == MissionState.FAILED


def test_inflated_tracked_doc_list_cannot_reach_mechanically_verified(docs_repository):
    class InflatingExecutor:
        identity = "test:documentation-inflated-list"

        def execute(self, context, contract):
            result = DocumentationOperationalTruthExecutor().execute(context, contract)
            audit = dict(result.outputs["documentation_audit"])
            audit["tracked_docs"] = list(audit["tracked_docs"]) + ["docs/THREAT_MODEL.md"]
            audit["tracked_doc_count"] = len(audit["tracked_docs"])
            return result.model_copy(update={"outputs": {"documentation_audit": audit}})

    runtime = _runtime_with_docs(InflatingExecutor())
    result = runtime.run(_context(docs_repository, requirements=["verify docs/RUNBOOK.md is tracked"]))
    assert result.state == MissionState.FAILED


def test_engine_rejects_tampered_evidence_assertion(docs_repository):
    class BadEvidenceExecutor:
        identity = "test:documentation-bad-evidence"

        def execute(self, context, contract):
            result = DocumentationOperationalTruthExecutor().execute(context, contract)
            tampered = result.evidence[0].model_copy(update={"exact_assertion": "fabricated assertion"})
            return result.model_copy(update={"evidence": [tampered]})

    runtime = _runtime_with_docs(BadEvidenceExecutor())
    result = runtime.run(_context(docs_repository, requirements=["verify docs/RUNBOOK.md is tracked"]))
    assert result.state == MissionState.FAILED


def test_branch_drift_is_rejected_by_the_postcondition(docs_repository):
    runtime = RuntimeV2()
    context = _context(docs_repository, requirements=["verify docs/RUNBOOK.md is tracked"])
    context.branch = "not-the-real-branch"
    result = runtime.run(context)
    assert result.state == MissionState.FAILED


def test_audit_is_deterministic_across_runs(docs_repository):
    runtime = RuntimeV2()
    requirements = ["verify docs/RUNBOOK.md and docs/DISASTER_PLAN.md are tracked"]
    first = runtime.run(_context(docs_repository, requirements=requirements))
    second = runtime.run(_context(docs_repository, requirements=requirements))
    assert (
        first.context.known_facts["documentation.operational-truth.audit"]
        == second.context.known_facts["documentation.operational-truth.audit"]
    )
