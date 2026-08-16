"""Every fail-closed guard in the mechanical postcondition, exercised directly.

`EvidenceVerifier._mechanical_postcondition` is the single place where a
submitted output stops being a claim and becomes MECHANICALLY_VERIFIED. Its
value is entirely in the branches that say *no*: a malformed shape, a
requirement list that does not match the mission, a replay that raises, a
snapshot taken on a different branch or commit. Those branches are what these
tests drive -- one case per refusal, asserting False rather than asserting on
an exception type, because a guard that silently returns True is the failure
that matters.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from app.runtime_v2.contracts import MissionContext
from app.runtime_v2.engine import EvidenceVerifier

VERIFY = EvidenceVerifier._mechanical_postcondition


@pytest.fixture
def ctx() -> MissionContext:
    return MissionContext(
        goal="Guard coverage",
        original_intent="Create a test strategy for the resolver and DAG runtime",
        requirements=["req-one", "req-two"],
        repository=".",
    )


def _plan(ctx: MissionContext) -> dict:
    return {
        "layers": ["unit", "contract", "integration"],
        "requirements": list(ctx.requirements),
        "deterministic_checks": [{"requirement": item} for item in ctx.requirements],
        "negative_paths": ["missing_context", "permission_denied", "verification_failed"],
        "stop_rule": "stop when every check maps to a requirement",
    }


# --- testing.strategy / audit.anti-shortcut ---------------------------------


@pytest.mark.parametrize(
    "plan_override",
    [
        "not-a-dict",
        {"layers": "not-a-list"},
        {"layers": ["unit", 3, "integration"]},
        {"layers": ["unit", "contract"]},  # missing the integration layer
    ],
)
def test_testing_strategy_rejects_malformed_layers(ctx, plan_override):
    assert VERIFY("testing.strategy.complete", {"test_strategy": plan_override}, ctx) is False


def test_testing_strategy_rejects_requirements_that_are_not_the_missions(ctx):
    plan = _plan(ctx) | {"requirements": ["something-else"]}
    assert VERIFY("testing.strategy.complete", {"test_strategy": plan}, ctx) is False


def test_testing_strategy_rejects_an_empty_requirement_set(ctx):
    empty = ctx.model_copy(update={"requirements": []})
    plan = _plan(ctx) | {"requirements": []}
    assert VERIFY("testing.strategy.complete", {"test_strategy": plan}, empty) is False


@pytest.mark.parametrize(
    "checks",
    ["not-a-list", [{"requirement": "req-one"}], [{"requirement": "req-one"}, {"requirement": "other"}]],
)
def test_testing_strategy_rejects_checks_not_mapped_one_to_one(ctx, checks):
    plan = _plan(ctx) | {"deterministic_checks": checks}
    assert VERIFY("testing.strategy.complete", {"test_strategy": plan}, ctx) is False


@pytest.mark.parametrize(
    "override",
    [
        {"negative_paths": "not-a-list"},
        {"negative_paths": ["missing_context"]},
        {"negative_paths": ["missing_context", "permission_denied", 7]},
        {"stop_rule": 42},
    ],
)
def test_testing_strategy_rejects_incomplete_negative_paths_or_stop_rule(ctx, override):
    plan = _plan(ctx) | override
    assert VERIFY("testing.strategy.complete", {"test_strategy": plan}, ctx) is False


def test_testing_strategy_accepts_a_faithful_plan(ctx):
    assert VERIFY("testing.strategy.complete", {"test_strategy": _plan(ctx)}, ctx) is True


@pytest.mark.parametrize(
    "audit",
    [
        "not-a-dict",
        {"checked_fields": "not-a-list"},
        {"checked_fields": ["layers", 5]},
        {"checked_fields": ["layers"], "red_flags": [], "verdict": "PASS"},
        {
            "checked_fields": ["layers", "deterministic_checks", "negative_paths", "stop_rule"],
            "red_flags": ["shortcut"],
            "verdict": "PASS",
        },
    ],
)
def test_anti_shortcut_rejects_audits_that_do_not_prove_the_plan(ctx, audit):
    context = ctx.model_copy(update={"known_facts": {"testing.strategy.plan": _plan(ctx)}})
    assert VERIFY("audit.anti-shortcut.complete", {"anti_shortcut_audit": audit}, context) is False


def test_anti_shortcut_accepts_a_clean_audit_over_a_faithful_plan(ctx):
    context = ctx.model_copy(update={"known_facts": {"testing.strategy.plan": _plan(ctx)}})
    audit = {
        "checked_fields": ["layers", "deterministic_checks", "negative_paths", "stop_rule"],
        "red_flags": [],
        "verdict": "PASS",
    }
    assert VERIFY("audit.anti-shortcut.complete", {"anti_shortcut_audit": audit}, context) is True


# --- specification skills ----------------------------------------------------


def _spec(ctx: MissionContext, item_key: str) -> dict:
    return {
        "requirements": list(ctx.requirements),
        item_key: [{"requirement": item} for item in ctx.requirements],
        "non_actions": ["nie wdraża"],
        "detected_target_components": ["api"],
        "capability_scope": "planning_and_specification_only",
    }


@pytest.mark.parametrize(
    ("check_id", "output_key", "item_key"),
    [
        (
            "backend.platform-engineering.complete",
            "backend_change_specification",
            "change_items",
        ),
        (
            "frontend.system-engineering.complete",
            "frontend_change_specification",
            "change_items",
        ),
    ],
)
@pytest.mark.parametrize(
    "mutation",
    [
        "not-a-dict",
        {"requirements": ["other"]},
        {"change_items": "not-a-list"},
        {"change_items": [{"requirement": "req-one"}]},
        {"change_items": [{"requirement": "req-one"}, {"requirement": "other"}]},
        {"non_actions": []},
        {"non_actions": [7]},
        {"non_actions": "not-a-list"},
        {"detected_target_components": []},
        {"detected_target_components": "not-a-list"},
        {"capability_scope": "execution"},
    ],
)
def test_specification_skills_reject_malformed_specs(ctx, check_id, output_key, item_key, mutation):
    spec = mutation if isinstance(mutation, str) else _spec(ctx, item_key) | mutation
    assert VERIFY(check_id, {output_key: spec}, ctx) is False


@pytest.mark.parametrize(
    ("check_id", "output_key", "item_key"),
    [
        ("backend.platform-engineering.complete", "backend_change_specification", "change_items"),
        ("frontend.system-engineering.complete", "frontend_change_specification", "change_items"),
    ],
)
def test_specification_skills_accept_a_faithful_spec(ctx, check_id, output_key, item_key):
    assert VERIFY(check_id, {output_key: _spec(ctx, item_key)}, ctx) is True


def _flow(ctx: MissionContext) -> dict:
    return {
        "requirements": list(ctx.requirements),
        "steps": [
            {
                "requirement": item,
                "measurable_outcome": "outcome",
                "success_criteria": "criteria",
            }
            for item in ctx.requirements
        ],
        "non_scope": ["nie wdraża"],
        "capability_scope": "planning_and_specification_only",
    }


@pytest.mark.parametrize(
    "mutation",
    [
        "not-a-dict",
        {"requirements": ["other"]},
        {"steps": "not-a-list"},
        {"steps": [{"requirement": "req-one"}]},
        {"steps": [{"requirement": "req-one"}, {"requirement": "other"}]},
        {
            "steps": [
                {"requirement": "req-one", "measurable_outcome": "", "success_criteria": "c"},
                {"requirement": "req-two", "measurable_outcome": "o", "success_criteria": "c"},
            ]
        },
        {"non_scope": []},
        {"non_scope": [7]},
        {"non_scope": "not-a-list"},
        {"capability_scope": "execution"},
    ],
)
def test_product_execution_design_rejects_malformed_flows(ctx, mutation):
    spec = mutation if isinstance(mutation, str) else _flow(ctx) | mutation
    assert VERIFY("product.execution-design.complete", {"execution_flow_specification": spec}, ctx) is False


def test_product_execution_design_accepts_a_faithful_flow(ctx):
    assert (
        VERIFY("product.execution-design.complete", {"execution_flow_specification": _flow(ctx)}, ctx) is True
    )


# --- host action evidence ----------------------------------------------------


@pytest.mark.parametrize(
    ("outputs", "known_facts", "repository"),
    [
        ({"host_action_git_diff": "not-a-dict"}, {"request": {}}, "."),
        ({"host_action_git_diff": {}}, {}, "."),
        ({"host_action_git_diff": {}}, {"request": {}}, None),
    ],
)
def test_git_diff_scope_requires_a_dict_a_request_and_a_repository(ctx, outputs, known_facts, repository):
    facts = {f"backend.platform-engineering.host_action_{key}": value for key, value in known_facts.items()}
    context = ctx.model_copy(update={"known_facts": facts, "repository": repository})
    assert VERIFY("backend.platform-engineering.host_action.git_diff_scope", outputs, context) is False


def test_git_diff_scope_returns_false_when_the_replay_cannot_run(ctx, tmp_path: Path):
    context = ctx.model_copy(
        update={
            "repository": str(tmp_path / "not-a-repository"),
            "known_facts": {
                "backend.platform-engineering.host_action_request": {
                    "expected_source_commit": None,
                    "allowed_scope": [],
                }
            },
        }
    )
    outputs = {"host_action_git_diff": {"claimed_changed_files": []}}
    assert VERIFY("backend.platform-engineering.host_action.git_diff_scope", outputs, context) is False


@pytest.mark.parametrize(
    "submitted",
    [
        "not-a-dict",
        {"command": "not-a-list"},
        {"command": []},
        {"command": ["rm"]},
        {"command": ["pytest"], "cwd": 7},
    ],
)
def test_tests_pass_rejects_a_run_record_that_is_not_a_real_tests_run(ctx, submitted):
    assert (
        VERIFY(
            "backend.platform-engineering.host_action.tests_pass",
            {"host_action_test_run": submitted},
            ctx,
        )
        is False
    )


def test_tests_pass_requires_a_repository(ctx):
    context = ctx.model_copy(update={"repository": None})
    submitted = {"command": ["pytest"], "cwd": "/tmp", "exit_code": 0, "status": "PASS"}
    assert (
        VERIFY(
            "backend.platform-engineering.host_action.tests_pass",
            {"host_action_test_run": submitted},
            context,
        )
        is False
    )


def test_tests_pass_returns_false_when_the_repository_is_not_a_git_tree(ctx, tmp_path: Path):
    context = ctx.model_copy(update={"repository": str(tmp_path / "missing")})
    submitted = {"command": ["pytest"], "cwd": str(tmp_path), "exit_code": 0, "status": "PASS"}
    assert (
        VERIFY(
            "backend.platform-engineering.host_action.tests_pass",
            {"host_action_test_run": submitted},
            context,
        )
        is False
    )


@pytest.mark.parametrize(
    "submitted",
    [
        {"command": ["pytest"], "cwd": "/definitely/not/the/top/level", "exit_code": 0, "status": "PASS"},
        {"command": ["pytest"], "cwd": None, "exit_code": None, "status": "FAIL"},
    ],
)
def test_tests_pass_rejects_a_cwd_or_exit_code_that_does_not_match_reality(ctx, submitted, repo_top_level):
    if submitted["cwd"] is None:
        submitted = dict(submitted, cwd=repo_top_level)
    assert (
        VERIFY(
            "backend.platform-engineering.host_action.tests_pass",
            {"host_action_test_run": submitted},
            ctx,
        )
        is False
    )


def test_tests_pass_rejects_a_status_that_contradicts_the_exit_code(ctx, repo_top_level):
    submitted = {"command": ["pytest"], "cwd": repo_top_level, "exit_code": 1, "status": "PASS"}
    assert (
        VERIFY(
            "backend.platform-engineering.host_action.tests_pass",
            {"host_action_test_run": submitted},
            ctx,
        )
        is False
    )


def test_tests_pass_accepts_a_faithful_run_record(ctx, repo_top_level):
    submitted = {"command": ["pytest"], "cwd": repo_top_level, "exit_code": 0, "status": "PASS"}
    assert (
        VERIFY(
            "backend.platform-engineering.host_action.tests_pass",
            {"host_action_test_run": submitted},
            ctx,
        )
        is True
    )


@pytest.fixture
def repo_top_level() -> str:
    return subprocess.run(
        ["git", "rev-parse", "--show-toplevel"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()


# --- replayed analyses -------------------------------------------------------


@pytest.mark.parametrize(
    ("check_id", "output_key"),
    [
        ("legacy.codebase-cartography.complete", "codebase_map"),
        ("tools.capability-broker.complete", "tool_brokerage"),
        ("ci.quality-gates.complete", "ci_gate_inventory"),
        ("documentation.operational-truth.complete", "documentation_audit"),
        ("git.source-of-truth.snapshot-verified", "source_snapshot"),
    ],
)
def test_replayed_analyses_reject_non_dicts_and_missing_repositories(ctx, check_id, output_key):
    assert VERIFY(check_id, {output_key: "not-a-dict"}, ctx) is False
    no_repo = ctx.model_copy(update={"repository": None})
    assert VERIFY(check_id, {output_key: {}}, no_repo) is False


@pytest.mark.parametrize(
    ("check_id", "output_key"),
    [
        ("tools.capability-broker.complete", "tool_brokerage"),
        ("documentation.operational-truth.complete", "documentation_audit"),
    ],
)
def test_replayed_analyses_that_need_requirements_refuse_without_them(ctx, check_id, output_key):
    no_requirements = ctx.model_copy(update={"requirements": []})
    assert VERIFY(check_id, {output_key: {}}, no_requirements) is False


@pytest.mark.parametrize(
    ("check_id", "output_key"),
    [
        ("legacy.codebase-cartography.complete", "codebase_map"),
        ("git.source-of-truth.snapshot-verified", "source_snapshot"),
    ],
)
def test_replayed_analyses_reject_a_payload_missing_required_fields(ctx, check_id, output_key):
    assert VERIFY(check_id, {output_key: {"top_level": "/somewhere"}}, ctx) is False


@pytest.mark.parametrize(
    ("check_id", "output_key", "payload"),
    [
        (
            "legacy.codebase-cartography.complete",
            "codebase_map",
            {
                "requested_path": "x",
                "top_level": "x",
                "branch": "x",
                "head_sha": "x",
                "status_short": "x",
                "diff_stat": "x",
                "tracked_file_count": 0,
                "requested_areas": [],
                "non_actions": [],
                "capability_scope": "x",
            },
        ),
        ("tools.capability-broker.complete", "tool_brokerage", {"decisions": []}),
        ("ci.quality-gates.complete", "ci_gate_inventory", {"gates": []}),
        ("documentation.operational-truth.complete", "documentation_audit", {"references": []}),
        (
            "git.source-of-truth.snapshot-verified",
            "source_snapshot",
            {
                "requested_path": "x",
                "top_level": "x",
                "branch": "x",
                "head_sha": "x",
                "status_short": "x",
                "origin": "x",
            },
        ),
    ],
)
def test_replayed_analyses_return_false_when_the_replay_cannot_run(
    ctx, tmp_path: Path, check_id, output_key, payload
):
    context = ctx.model_copy(update={"repository": str(tmp_path / "not-a-repository")})
    assert VERIFY(check_id, {output_key: payload}, context) is False


@pytest.mark.parametrize(
    ("check_id", "output_key", "payload"),
    [
        (
            "legacy.codebase-cartography.complete",
            "codebase_map",
            {
                "requested_path": "x",
                "top_level": "x",
                "branch": "x",
                "head_sha": "x",
                "status_short": "x",
                "diff_stat": "x",
                "tracked_file_count": 0,
                "requested_areas": [],
                "non_actions": [],
                "capability_scope": "x",
            },
        ),
        ("tools.capability-broker.complete", "tool_brokerage", {"decisions": ["fabricated"]}),
        ("ci.quality-gates.complete", "ci_gate_inventory", {"gates": ["fabricated"]}),
        ("documentation.operational-truth.complete", "documentation_audit", {"references": ["x"]}),
        (
            "git.source-of-truth.snapshot-verified",
            "source_snapshot",
            {
                "requested_path": "x",
                "top_level": "x",
                "branch": "x",
                "head_sha": "x",
                "status_short": "x",
                "origin": "x",
            },
        ),
    ],
)
def test_replayed_analyses_reject_a_payload_that_does_not_replay(ctx, check_id, output_key, payload):
    assert VERIFY(check_id, {output_key: payload}, ctx) is False


# --- handover ----------------------------------------------------------------


def test_handover_requires_a_dict_and_at_least_one_completed_skill(ctx):
    assert VERIFY("professional.handover.complete", {"handover_report": "not-a-dict"}, ctx) is False
    assert VERIFY("professional.handover.complete", {"handover_report": {}}, ctx) is False


def test_handover_rejects_a_report_that_does_not_match_the_mission(ctx):
    context = ctx.model_copy(update={"completed_skills": ["testing.strategy"]})
    assert (
        VERIFY("professional.handover.complete", {"handover_report": {"fabricated": True}}, context) is False
    )


# --- unknown checks ----------------------------------------------------------


def test_an_unknown_check_id_is_never_mechanically_verified(ctx):
    assert VERIFY("not.a.real.check", {"anything": True}, ctx) is False


# --- bounded analysis replay -------------------------------------------------


def _bounded_check_ids() -> list[str]:
    from app.runtime_v2.engine import BOUNDED_ANALYSIS_BY_CHECK

    return sorted(BOUNDED_ANALYSIS_BY_CHECK)


def _bounded_check_id() -> str:
    return _bounded_check_ids()[0]


def test_bounded_analysis_requires_the_contract_that_bounded_the_projection(ctx):
    assert VERIFY(_bounded_check_id(), {"anything": {}}, ctx, None) is False


def test_bounded_analysis_requires_a_dict_output(runtime_v2, ctx):
    from app.runtime_v2.engine import BOUNDED_ANALYSIS_BY_CHECK

    check_id = _bounded_check_id()
    spec = BOUNDED_ANALYSIS_BY_CHECK[check_id]
    contract = runtime_v2.catalog[spec.skill_id]
    assert VERIFY(check_id, {spec.output_key: "not-a-dict"}, ctx, contract) is False


def test_bounded_analysis_refuses_a_projection_missing_required_context(runtime_v2, ctx):
    from app.runtime_v2.engine import BOUNDED_ANALYSIS_BY_CHECK

    check_id = _bounded_check_id()
    spec = BOUNDED_ANALYSIS_BY_CHECK[check_id]
    contract = runtime_v2.catalog[spec.skill_id]
    empty = ctx.model_copy(update={"repository": None, "requirements": []})
    assert VERIFY(check_id, {spec.output_key: {}}, empty, contract) is False


@pytest.mark.parametrize("check_id", sorted(_bounded_check_ids()))
def test_bounded_analysis_never_verifies_against_a_repository_that_does_not_exist(
    runtime_v2, ctx, tmp_path: Path, check_id
):
    """Whether the projection guard fires first or the builder raises, the
    answer is the same for every bounded-analysis skill: not verified."""
    from app.runtime_v2.engine import BOUNDED_ANALYSIS_BY_CHECK

    spec = BOUNDED_ANALYSIS_BY_CHECK[check_id]
    contract = runtime_v2.catalog[spec.skill_id]
    broken = ctx.model_copy(update={"repository": str(tmp_path / "not-a-repository")})
    assert VERIFY(check_id, {spec.output_key: {}}, broken, contract) is False


# --- replayed analyses: the accepting path, and the branch/commit binding ----


def _replay_cases(ctx: MissionContext) -> list[tuple[str, str, dict]]:
    from app.runtime_v2.engine import (
        _build_ci_gate_inventory,
        _build_codebase_map,
        _build_documentation_audit,
        _build_tool_brokerage,
        _git_source_snapshot,
    )

    requirements = [str(item) for item in ctx.requirements]
    return [
        (
            "legacy.codebase-cartography.complete",
            "codebase_map",
            _build_codebase_map(ctx.repository, requirements),
        ),
        (
            "tools.capability-broker.complete",
            "tool_brokerage",
            _build_tool_brokerage(ctx.repository, requirements),
        ),
        (
            "ci.quality-gates.complete",
            "ci_gate_inventory",
            _build_ci_gate_inventory(ctx.repository),
        ),
        (
            "documentation.operational-truth.complete",
            "documentation_audit",
            _build_documentation_audit(ctx.repository, requirements),
        ),
        (
            "git.source-of-truth.snapshot-verified",
            "source_snapshot",
            _git_source_snapshot(ctx.repository),
        ),
    ]


@pytest.fixture
def broker_ctx(ctx: MissionContext) -> MissionContext:
    """Requirements that actually resolve tools and reference real docs, so the
    brokerage and documentation replays are non-empty."""
    return ctx.model_copy(
        update={
            "requirements": [
                "run tests.run and git.status for the release",
                "update README.md and docs/RUNBOOK.md",
            ]
        }
    )


def test_a_faithfully_replayed_analysis_is_mechanically_verified(broker_ctx):
    for check_id, output_key, replay in _replay_cases(broker_ctx):
        assert VERIFY(check_id, {output_key: replay}, broker_ctx) is True, check_id


def test_an_analysis_taken_on_another_branch_is_not_verified(broker_ctx):
    context = broker_ctx.model_copy(update={"branch": "some-other-branch"})
    for check_id, output_key, replay in _replay_cases(broker_ctx):
        assert VERIFY(check_id, {output_key: replay}, context) is False, check_id


def test_an_analysis_taken_on_another_commit_is_not_verified(broker_ctx):
    from app.runtime_v2.engine import _git_source_snapshot

    real_branch = _git_source_snapshot(broker_ctx.repository)["branch"]
    context = broker_ctx.model_copy(update={"branch": real_branch, "commit_sha": "0" * 40})
    for check_id, output_key, replay in _replay_cases(broker_ctx):
        assert VERIFY(check_id, {output_key: replay}, context) is False, check_id


def test_a_faithfully_replayed_git_diff_is_mechanically_verified(ctx):
    from app.runtime_v2.engine import _git_source_snapshot, verify_host_action_git_diff

    head = _git_source_snapshot(ctx.repository)["head_sha"]
    request = {"expected_source_commit": head, "allowed_scope": []}
    replay = verify_host_action_git_diff(ctx.repository, head, [], [])
    context = ctx.model_copy(
        update={"known_facts": {"backend.platform-engineering.host_action_request": request}}
    )
    assert (
        VERIFY(
            "backend.platform-engineering.host_action.git_diff_scope",
            {"host_action_git_diff": replay},
            context,
        )
        is True
    )


def test_a_fabricated_git_diff_record_is_not_verified(ctx):
    from app.runtime_v2.engine import _git_source_snapshot

    head = _git_source_snapshot(ctx.repository)["head_sha"]
    request = {"expected_source_commit": head, "allowed_scope": []}
    context = ctx.model_copy(
        update={"known_facts": {"backend.platform-engineering.host_action_request": request}}
    )
    assert (
        VERIFY(
            "backend.platform-engineering.host_action.git_diff_scope",
            {"host_action_git_diff": {"passed": True, "claimed_changed_files": []}},
            context,
        )
        is False
    )


def test_a_faithful_handover_report_is_mechanically_verified(ctx):
    from app.runtime_v2.engine import _build_handover_report

    context = ctx.model_copy(update={"completed_skills": ["testing.strategy"]})
    expected = _build_handover_report(
        context.completed_skills,
        context.evidence_refs,
        [item.model_dump(mode="python") for item in context.artifacts],
        context.decisions,
        [item.model_dump(mode="python") for item in context.blockers],
        [item.model_dump(mode="python") for item in context.open_questions],
    )
    assert VERIFY("professional.handover.complete", {"handover_report": expected}, context) is True


def test_a_brokerage_that_resolved_nothing_is_not_a_verified_brokerage(ctx):
    from app.runtime_v2.engine import _build_tool_brokerage

    context = ctx.model_copy(update={"requirements": ["prose with no tool identifiers at all"]})
    replay = _build_tool_brokerage(context.repository, list(context.requirements))
    assert replay["decisions"] == []
    assert VERIFY("tools.capability-broker.complete", {"tool_brokerage": replay}, context) is False


def test_a_documentation_audit_with_no_references_is_not_verified(ctx):
    from app.runtime_v2.engine import _build_documentation_audit

    context = ctx.model_copy(update={"requirements": ["prose naming no documentation file"]})
    replay = _build_documentation_audit(context.repository, list(context.requirements))
    assert replay["references"] == []
    assert (
        VERIFY("documentation.operational-truth.complete", {"documentation_audit": replay}, context) is False
    )
