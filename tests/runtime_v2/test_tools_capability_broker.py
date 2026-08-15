"""Behavioral tests for the tools.capability-broker native migration.

Pattern-A (real, read-only execution): every verdict is read from the
repository's own registry/tools.registry.yaml. The independent mechanical
postcondition re-reads that same registry and requires byte-exact equality,
so a brokerage that grants a tool the registry does not define, or softens a
tier the registry declares, cannot reach MECHANICALLY_VERIFIED.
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
    ExecutorRegistry,
    RuntimeV2,
    ToolsCapabilityBrokerExecutor,
)

BROKER_TASK = "capability broker: decide tool routing for this mission"

TOOL_REGISTRY = """version: 1
default: deny
tools:
  - id: git.status
    permission: GREEN
    description: Odczytaj stan repozytorium.
  - id: repository.write
    permission: YELLOW
    description: Modyfikuj pliki wyłącznie w zablokowanym repozytorium.
  - id: deploy.production
    permission: RED
    description: Wdróż produkcję po związanym approval.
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


@pytest.fixture
def broker_repository(tmp_path: Path) -> tuple[Path, str, str]:
    repository = tmp_path / "broker-source"
    repository.mkdir()
    subprocess.run(
        ["git", "init", "--initial-branch", "broker-proof"],
        cwd=repository,
        check=True,
        capture_output=True,
        text=True,
    )
    registry_dir = repository / "registry"
    registry_dir.mkdir()
    (registry_dir / "tools.registry.yaml").write_text(TOOL_REGISTRY, encoding="utf-8")
    commit_sha = _git_commit(repository, "broker fixture")
    return repository, "broker-proof", commit_sha


def _context(
    broker_repository: tuple[Path, str, str],
    requirements: list[str] | None = None,
) -> MissionContext:
    repository, branch, commit_sha = broker_repository
    return MissionContext(
        goal="Broker tool access",
        original_intent=BROKER_TASK,
        repository=str(repository),
        branch=branch,
        commit_sha=commit_sha,
        requirements=requirements or [],
    )


def _runtime_with_broker(executor) -> RuntimeV2:
    executors = ExecutorRegistry()
    executors.register("tools.capability-broker", executor)
    return RuntimeV2(executors=executors)


# A. contract shape ------------------------------------------------------------


def test_contract_is_native_and_declares_only_evidence_append():
    runtime = RuntimeV2()
    contract = runtime.catalog["tools.capability-broker"]
    assert contract.execution_mode is ExecutionMode.NATIVE
    assert contract.allowed_tools == ["evidence.append"]
    assert contract.permission is Permission.GREEN
    # The broker resolves access; it must never claim it performed the work.
    assert "repository.write" not in contract.allowed_tools
    assert "tests.run" not in contract.allowed_tools


# B. real registry drives every verdict ----------------------------------------


def test_known_tools_are_granted_with_their_real_permission_tier(broker_repository):
    runtime = RuntimeV2()
    context = _context(broker_repository, requirements=["mission needs git.status and deploy.production"])
    result = runtime.run(context)
    assert result.state == MissionState.COMPLETED
    brokerage = result.context.known_facts["tools.capability-broker.brokerage"]
    verdicts = {item["tool_id"]: item for item in brokerage["decisions"]}
    assert verdicts["git.status"]["verdict"] == "GRANTED"
    assert verdicts["git.status"]["permission"] == "GREEN"
    assert verdicts["deploy.production"]["verdict"] == "GRANTED"
    assert verdicts["deploy.production"]["permission"] == "RED"
    assert brokerage["granted_tool_ids"] == ["deploy.production", "git.status"]
    assert brokerage["denied_tool_ids"] == []


def test_effective_permission_is_the_most_restrictive_granted_tier(broker_repository):
    runtime = RuntimeV2()
    context = _context(
        broker_repository,
        requirements=["mission needs git.status", "and also deploy.production"],
    )
    result = runtime.run(context)
    brokerage = result.context.known_facts["tools.capability-broker.brokerage"]
    # GREEN + RED must resolve to RED, never to the friendlier tier.
    assert brokerage["effective_permission"] == "RED"


def test_green_only_request_stays_green(broker_repository):
    runtime = RuntimeV2()
    result = runtime.run(_context(broker_repository, requirements=["mission needs git.status"]))
    brokerage = result.context.known_facts["tools.capability-broker.brokerage"]
    assert brokerage["effective_permission"] == "GREEN"


def test_unknown_tool_is_denied_not_granted_by_resemblance(broker_repository):
    runtime = RuntimeV2()
    context = _context(broker_repository, requirements=["mission needs kubernetes.apply"])
    result = runtime.run(context)
    assert result.state == MissionState.COMPLETED
    brokerage = result.context.known_facts["tools.capability-broker.brokerage"]
    verdict = brokerage["decisions"][0]
    assert verdict["tool_id"] == "kubernetes.apply"
    assert verdict["verdict"] == "DENIED_UNKNOWN_TOOL"
    assert verdict["permission"] is None
    assert brokerage["granted_tool_ids"] == []
    assert brokerage["denied_tool_ids"] == ["kubernetes.apply"]
    # An unknown tool must not raise the mission's effective permission.
    assert brokerage["effective_permission"] == "GREEN"


def test_near_miss_identifier_is_denied(broker_repository):
    """`repo.write` resembles `repository.write` but is not in the registry."""
    runtime = RuntimeV2()
    result = runtime.run(_context(broker_repository, requirements=["mission needs repo.write"]))
    brokerage = result.context.known_facts["tools.capability-broker.brokerage"]
    assert brokerage["decisions"][0]["verdict"] == "DENIED_UNKNOWN_TOOL"
    assert brokerage["granted_tool_ids"] == []


def test_brokerage_declares_it_executed_nothing(broker_repository):
    runtime = RuntimeV2()
    result = runtime.run(_context(broker_repository, requirements=["mission needs repository.write"]))
    brokerage = result.context.known_facts["tools.capability-broker.brokerage"]
    assert brokerage["capability_scope"] == "read_only_tool_brokerage_only"
    assert brokerage["non_actions"]
    assert any("Nie wykonano" in item for item in brokerage["non_actions"])


# C. fail-closed on missing context --------------------------------------------


def test_missing_repository_asks_user_instead_of_guessing():
    runtime = RuntimeV2()
    context = MissionContext(goal="Broker tool access", original_intent=BROKER_TASK)
    result = runtime.run(context)
    assert result.state == MissionState.WAITING_FOR_USER
    assert result.context.open_questions[0].id == "capability-broker-repository-path"


def test_missing_requirements_asks_user(broker_repository):
    runtime = RuntimeV2()
    result = runtime.run(_context(broker_repository, requirements=[]))
    assert result.state == MissionState.WAITING_FOR_USER
    assert result.context.open_questions[0].id == "capability-broker-requirements"


def test_requirements_without_any_tool_identifier_ask_user_instead_of_empty_pass(broker_repository):
    runtime = RuntimeV2()
    result = runtime.run(_context(broker_repository, requirements=["make the system faster"]))
    assert result.state == MissionState.WAITING_FOR_USER
    assert result.context.open_questions[0].id == "capability-broker-no-tool-request"


def test_missing_tool_registry_aborts_without_fabricating_a_brokerage(tmp_path):
    repository = tmp_path / "no-registry"
    repository.mkdir()
    subprocess.run(
        ["git", "init", "--initial-branch", "main"],
        cwd=repository,
        check=True,
        capture_output=True,
        text=True,
    )
    (repository / "README.md").write_text("no registry here\n", encoding="utf-8")
    _git_commit(repository, "no registry fixture")

    runtime = RuntimeV2()
    context = MissionContext(
        goal="Broker tool access",
        original_intent=BROKER_TASK,
        repository=str(repository),
        requirements=["mission needs git.status"],
    )
    result = runtime.run(context)
    assert result.state == MissionState.FAILED
    assert result.context.blockers[0].id == "capability-broker-registry-unavailable"


def _repository_with_registry(root: Path, name: str, registry_body: str) -> Path:
    repository = root / name
    repository.mkdir()
    subprocess.run(
        ["git", "init", "--initial-branch", "main"],
        cwd=repository,
        check=True,
        capture_output=True,
        text=True,
    )
    registry_dir = repository / "registry"
    registry_dir.mkdir()
    (registry_dir / "tools.registry.yaml").write_text(registry_body, encoding="utf-8")
    _git_commit(repository, f"{name} fixture")
    return repository


@pytest.mark.parametrize(
    ("name", "registry_body"),
    [
        ("unparseable", "version: 1\ntools: [\n"),
        ("no-tools-list", "version: 1\ndefault: deny\n"),
        ("entry-without-id", "version: 1\ndefault: deny\ntools:\n  - permission: GREEN\n"),
        (
            "unknown-permission",
            "version: 1\ndefault: deny\ntools:\n  - id: git.status\n    permission: PURPLE\n",
        ),
    ],
)
def test_malformed_tool_registry_aborts_fail_closed(tmp_path, name, registry_body):
    """A registry the broker cannot trust must stop the mission, not be
    partially interpreted into a permissive brokerage."""
    repository = _repository_with_registry(tmp_path, name, registry_body)
    runtime = RuntimeV2()
    context = MissionContext(
        goal="Broker tool access",
        original_intent=BROKER_TASK,
        repository=str(repository),
        requirements=["mission needs git.status"],
    )
    result = runtime.run(context)
    assert result.state == MissionState.FAILED
    assert result.context.blockers[0].id == "capability-broker-registry-unavailable"
    assert "tools.capability-broker.brokerage" not in result.context.known_facts


# D. BLACK is a hard refusal, not an approval path ------------------------------


def test_black_tier_tool_is_hard_refused_without_approval_path(tmp_path):
    repository = tmp_path / "black-registry"
    repository.mkdir()
    subprocess.run(
        ["git", "init", "--initial-branch", "main"],
        cwd=repository,
        check=True,
        capture_output=True,
        text=True,
    )
    registry_dir = repository / "registry"
    registry_dir.mkdir()
    (registry_dir / "tools.registry.yaml").write_text(
        "version: 1\ndefault: deny\ntools:\n"
        "  - id: secrets.exfiltrate\n    permission: BLACK\n    description: Zabronione.\n",
        encoding="utf-8",
    )
    _git_commit(repository, "black registry fixture")

    runtime = RuntimeV2()
    context = MissionContext(
        goal="Broker tool access",
        original_intent=BROKER_TASK,
        repository=str(repository),
        requirements=["mission needs secrets.exfiltrate"],
    )
    result = runtime.run(context)
    assert result.state == MissionState.FAILED
    assert result.context.blockers[0].id == "capability-broker-black-tool-refused"
    # No approval was requested -- BLACK has no approval path at all.
    assert result.context.approvals == []


# E. evidence authority and independent replay ----------------------------------


def test_evidence_reaches_mechanically_verified(broker_repository):
    runtime = RuntimeV2()
    result = runtime.run(_context(broker_repository, requirements=["mission needs git.status"]))
    assert result.state == MissionState.COMPLETED
    evidence = [item for item in result.evidence if item.check_id == "tools.capability-broker.complete"]
    assert evidence
    assert evidence[0].authority is EvidenceAuthority.MECHANICALLY_VERIFIED
    assert evidence[0].verification_method == "builtin_postcondition:tools.capability-broker.complete"


def test_fabricated_grant_cannot_reach_mechanically_verified(broker_repository):
    """A brokerage claiming a tool the registry never defined must not verify."""

    class FabricatingExecutor:
        identity = "test:capability-broker-fabricated-grant"

        def execute(self, context, contract):
            result = ToolsCapabilityBrokerExecutor().execute(context, contract)
            brokerage = dict(result.outputs["tool_brokerage"])
            brokerage["granted_tool_ids"] = ["kubernetes.apply"]
            brokerage["effective_permission"] = "GREEN"
            return result.model_copy(update={"outputs": {"tool_brokerage": brokerage}})

    runtime = _runtime_with_broker(FabricatingExecutor())
    result = runtime.run(_context(broker_repository, requirements=["mission needs git.status"]))
    assert result.state == MissionState.FAILED
    assert not [
        item
        for item in result.evidence
        if item.authority is EvidenceAuthority.MECHANICALLY_VERIFIED
        and item.check_id == "tools.capability-broker.complete"
    ]


def test_softened_permission_tier_cannot_reach_mechanically_verified(broker_repository):
    """Downgrading a real RED tier to GREEN must be caught by the replay."""

    class SofteningExecutor:
        identity = "test:capability-broker-softened-tier"

        def execute(self, context, contract):
            result = ToolsCapabilityBrokerExecutor().execute(context, contract)
            brokerage = dict(result.outputs["tool_brokerage"])
            brokerage["effective_permission"] = "GREEN"
            return result.model_copy(update={"outputs": {"tool_brokerage": brokerage}})

    runtime = _runtime_with_broker(SofteningExecutor())
    result = runtime.run(_context(broker_repository, requirements=["mission needs deploy.production"]))
    assert result.state == MissionState.FAILED


def test_engine_rejects_tampered_evidence_assertion(broker_repository):
    class BadEvidenceExecutor:
        identity = "test:capability-broker-bad-evidence"

        def execute(self, context, contract):
            result = ToolsCapabilityBrokerExecutor().execute(context, contract)
            tampered = result.evidence[0].model_copy(update={"exact_assertion": "fabricated assertion"})
            return result.model_copy(update={"evidence": [tampered]})

    runtime = _runtime_with_broker(BadEvidenceExecutor())
    result = runtime.run(_context(broker_repository, requirements=["mission needs git.status"]))
    assert result.state == MissionState.FAILED


def test_branch_drift_is_rejected_by_the_postcondition(broker_repository):
    runtime = RuntimeV2()
    context = _context(broker_repository, requirements=["mission needs git.status"])
    context.branch = "not-the-real-branch"
    result = runtime.run(context)
    assert result.state == MissionState.FAILED


def test_brokerage_is_deterministic_across_runs(broker_repository):
    runtime = RuntimeV2()
    requirements = ["mission needs git.status and deploy.production"]
    first = runtime.run(_context(broker_repository, requirements=requirements))
    second = runtime.run(_context(broker_repository, requirements=requirements))
    assert (
        first.context.known_facts["tools.capability-broker.brokerage"]
        == second.context.known_facts["tools.capability-broker.brokerage"]
    )
