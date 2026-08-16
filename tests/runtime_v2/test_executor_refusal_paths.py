"""Native executors refusing rather than inventing an answer.

The anti-shortcut auditor and the git source-of-truth preflight are the two
skills whose whole purpose is to say "no". These tests call them directly with
the shapes that must produce a refusal: a test plan with the layers stripped
out, a mission with no repository, a repository that is not a git tree, and a
snapshot that disagrees with the branch or commit the mission declared.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from app.runtime_v2.contracts import SkillStatus, TransitionType
from app.runtime_v2.engine import (
    AntiShortcutExecutor,
    GitSourceTruthExecutor,
    RuntimeV2,
    _git_source_snapshot,
)


@pytest.fixture
def audit_contract(runtime_v2: RuntimeV2):
    return runtime_v2.catalog["audit.anti-shortcut"]


@pytest.fixture
def git_contract(runtime_v2: RuntimeV2):
    return runtime_v2.catalog["git.source-of-truth"]


def _plan(**overrides) -> dict:
    plan = {
        "layers": ["unit", "contract", "integration"],
        "deterministic_checks": [{"requirement": "r"}],
        "negative_paths": ["missing_context"],
        "stop_rule": "stop",
    }
    plan.update(overrides)
    return plan


# --- anti-shortcut auditor ---------------------------------------------------


def test_a_missing_plan_asks_for_a_replan_rather_than_auditing_nothing(audit_contract):
    result = AntiShortcutExecutor().execute({"known_facts": {}}, audit_contract)
    assert result.status == SkillStatus.BLOCKED
    assert result.transition_intent.kind == TransitionType.REPLAN
    assert [item.id for item in result.memory_patch.add_blockers] == ["missing-testing-strategy"]


@pytest.mark.parametrize(
    ("plan_override", "expected_flag"),
    [
        ({"layers": ["unit", "contract"]}, "insufficient_test_layers"),
        ({"deterministic_checks": []}, "missing_deterministic_checks"),
        ({"negative_paths": []}, "missing_negative_paths"),
    ],
)
def test_each_shortcut_in_the_plan_is_named_as_its_own_red_flag(audit_contract, plan_override, expected_flag):
    context = {
        "known_facts": {"testing.strategy.plan": _plan(**plan_override)},
        "evidence_refs": ["evidence-1"],
    }
    result = AntiShortcutExecutor().execute(context, audit_contract)
    assert result.status == SkillStatus.FAILED
    audit = result.outputs["anti_shortcut_audit"]
    assert audit["red_flags"] == [expected_flag]
    assert audit["verdict"] == "FAILED"
    assert result.transition_intent.kind == TransitionType.DEBUG


def test_a_plan_with_no_producer_evidence_is_a_red_flag_on_its_own(audit_contract):
    context = {"known_facts": {"testing.strategy.plan": _plan()}, "evidence_refs": []}
    result = AntiShortcutExecutor().execute(context, audit_contract)
    assert result.status == SkillStatus.FAILED
    assert result.outputs["anti_shortcut_audit"]["red_flags"] == ["missing_producer_evidence"]


def test_every_shortcut_at_once_is_reported_together(audit_contract):
    context = {
        "known_facts": {
            "testing.strategy.plan": _plan(layers=[], deterministic_checks=[], negative_paths=[])
        },
        "evidence_refs": [],
    }
    result = AntiShortcutExecutor().execute(context, audit_contract)
    assert result.outputs["anti_shortcut_audit"]["red_flags"] == [
        "insufficient_test_layers",
        "missing_deterministic_checks",
        "missing_negative_paths",
        "missing_producer_evidence",
    ]


# --- git source of truth -----------------------------------------------------


@pytest.mark.parametrize("repository", [None, "", "   ", 7])
def test_no_usable_repository_asks_the_user_instead_of_guessing(git_contract, repository):
    result = GitSourceTruthExecutor().execute({"repository": repository}, git_contract)
    assert result.status == SkillStatus.BLOCKED
    assert result.transition_intent.kind == TransitionType.ASK_USER
    assert [item.id for item in result.questions_for_user] == ["git-repository-path"]


def test_a_repository_that_is_not_a_git_tree_aborts_the_preflight(git_contract, tmp_path: Path):
    result = GitSourceTruthExecutor().execute({"repository": str(tmp_path / "absent")}, git_contract)
    assert result.status == SkillStatus.BLOCKED
    assert result.transition_intent.kind == TransitionType.ABORT
    assert [item.id for item in result.memory_patch.add_blockers] == ["git-source-unavailable"]


@pytest.mark.parametrize("field", ["branch", "commit_sha"])
def test_a_snapshot_that_contradicts_the_declared_source_is_refused(git_contract, field):
    context = {"repository": ".", field: "definitely-not-the-real-value"}
    result = GitSourceTruthExecutor().execute(context, git_contract)
    assert result.status == SkillStatus.BLOCKED
    assert result.outputs["source_snapshot"]["top_level"]


def test_a_matching_snapshot_passes_the_preflight(git_contract):
    real = _git_source_snapshot(".")
    context = {
        "repository": ".",
        "branch": real["branch"],
        "commit_sha": real["head_sha"],
    }
    result = GitSourceTruthExecutor().execute(context, git_contract)
    assert result.status == SkillStatus.PASS
    assert result.outputs["source_snapshot"] == real
