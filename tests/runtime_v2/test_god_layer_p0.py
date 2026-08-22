from __future__ import annotations

from pathlib import Path

import pytest

from app.runtime_v2 import (
    MessageClassification,
    MissionContext,
    MissionState,
    RuntimeV2,
    SessionMode,
    TruthStatus,
)
from app.runtime_v2.engine import (
    EvidenceError,
    ExecutorRegistry,
    GodLayerNativeExecutor,
    GraphCompileError,
    _sha,
)
from app.runtime_v2.god_layer import NATIVE_CONTROL_SPECS

P0_NATIVE_SKILLS = {
    "core.operator-intent",
    "core.session-mode",
    "core.anti-drift",
    "session.closeout",
}


def _context(task: str) -> MissionContext:
    return MissionContext(
        goal="Napraw gateway Michaela",
        original_intent=task,
        operator_message=task,
    )


@pytest.mark.parametrize(
    ("task", "skill_id"),
    [
        ("classify operator message intent", "core.operator-intent"),
        ("classify primary session mode", "core.session-mode"),
        ("anti drift protection", "core.anti-drift"),
    ],
)
def test_native_control_skills_have_full_positive_runtime_backing(task: str, skill_id: str) -> None:
    result = RuntimeV2().run(_context(task))

    assert result.state == MissionState.COMPLETED
    assert result.truth_status == TruthStatus.PASS
    assert result.context.completed_skills == [skill_id]
    assert [item.check_id for item in result.evidence] == [f"{skill_id}.complete"]
    assert result.evidence[0].verification_method == f"builtin_postcondition:{skill_id}.complete"


def test_session_closeout_reuses_professional_handover_and_blocks_obsidian_claim() -> None:
    context = _context("close session with bounded handoff")
    context.completed_skills = ["testing.strategy"]
    context.garage_items = ["Pomysł na LinkedIn"]

    result = RuntimeV2().run(context)

    assert result.state == MissionState.COMPLETED
    assert result.truth_status == TruthStatus.PASS
    assert result.graph is not None
    assert result.graph.edges == [("professional.handover", "session.closeout")]
    assert result.context.completed_skills[-2:] == ["professional.handover", "session.closeout"]
    closeout = result.context.known_facts["session.closeout.result"]
    assert closeout["context_handoff"] == result.context.known_facts["professional.handover.report"]
    assert closeout["garage_items"] == ["Pomysł na LinkedIn"]
    assert closeout["next_concrete_step"] == "UNKNOWN"
    assert closeout["external_publishers"]["obsidian"] == {
        "status": "BLOCKED_UNTIL_VERIFIED_CONNECTOR",
        "execution_claimed": False,
    }


@pytest.mark.parametrize(
    ("task", "excluded_skill"),
    [
        ("prompt contract lexical requirements", "core.operator-intent"),
        ("operating system mode hardware", "core.session-mode"),
        ("audit evidence red flags", "core.anti-drift"),
        ("browser session cookie logout", "session.closeout"),
    ],
)
def test_new_skill_negative_and_ownership_conflict_inputs_do_not_activate_it(
    task: str,
    excluded_skill: str,
) -> None:
    resolution = RuntimeV2().resolve(task, _context(task))

    assert excluded_skill not in resolution.selected_starting_skills


@pytest.mark.parametrize("spec", NATIVE_CONTROL_SPECS, ids=lambda spec: spec.skill_id)
def test_each_native_control_skill_rejects_output_drift(spec) -> None:
    runtime = RuntimeV2()
    context = _context("classify operator message intent")
    if spec.skill_id == "core.session-mode":
        context.operator_message = "classify primary session mode"
    elif spec.skill_id == "core.anti-drift":
        context.operator_message = "anti drift protection"
    elif spec.skill_id == "session.closeout":
        context.completed_skills = ["testing.strategy", "professional.handover"]
        context.known_facts["professional.handover.report"] = {
            "summary_of_completed_work": ["testing.strategy"],
            "evidence_index": ["evidence-1"],
            "artifacts_index": [],
            "decisions_log": [],
            "open_risks": [],
            "unresolved_questions": [],
            "capability_scope": "mission_state_fidelity_summary_only",
        }
    contract = runtime.catalog[spec.skill_id]
    projection = runtime._project_context(context, contract)
    executor = runtime.executors.get(spec.skill_id)
    assert executor is not None
    result = executor.execute(projection, contract)
    tampered = dict(result.outputs)
    field = next(iter(tampered))
    tampered[field] = "FABRICATED_DRIFT"
    submission = result.evidence[0].model_copy(update={"artifact_sha256": _sha(tampered)})

    with pytest.raises(EvidenceError):
        runtime.evidence_verifier.verify(
            submission,
            tampered,
            context,
            contract,
            executor.identity,
        )


def test_side_idea_is_garaged_without_mission_mutation_or_execution() -> None:
    context = _context("A swoją drogą zróbmy też system contentu na LinkedIn")
    active = context.active_mission

    result = RuntimeV2().run(context)

    assert result.state == MissionState.PAUSED
    assert result.context.active_mission == active
    assert result.context.known_facts["core.operator-intent.result"]["message_classification"] == (
        MessageClassification.SIDE_IDEA.value
    )
    assert result.context.garage_items == [context.original_intent]
    assert result.resolution.selected_starting_skills == []
    assert not any(event.event_type == "SKILL_STARTED" for event in result.events)
    assert result.events[-1].payload["active_mission_changed"] is False


def test_explicit_mission_correction_is_the_only_scope_mutation_path() -> None:
    message = "change the mission scope to repair the auth gateway"
    result = RuntimeV2().run(_context(message))

    anti_drift = result.context.known_facts["core.anti-drift.result"]
    assert anti_drift["message_classification"] == MessageClassification.MISSION_CORRECTION.value
    assert anti_drift["mission_mutation_allowed"] is True
    assert result.context.active_mission == message
    assert result.context.goal == message


def test_session_mode_has_exactly_one_primary_mode_with_mission_support() -> None:
    context = _context("implement the runtime invariant")
    result = RuntimeV2().run(context)

    assert result.context.primary_mode == SessionMode.BUILD
    assert result.context.support_state == {
        "mission_active": True,
        "support_modes": [SessionMode.MISSION.value],
    }


def test_minimal_skill_budget_blocks_four_primary_skills_without_justification() -> None:
    runtime = RuntimeV2()
    selected = [
        "core.operator-intent",
        "core.session-mode",
        "core.anti-drift",
        "testing.strategy",
    ]

    with pytest.raises(GraphCompileError, match="ROUTING_BUDGET_EXCEEDED"):
        runtime.graph_compiler.compile(selected, _context("bounded graph"))


def test_routing_budget_override_requires_machine_readable_justification() -> None:
    runtime = RuntimeV2()
    context = _context("bounded graph")
    context.known_facts["god_layer.routing_limit_justification"] = (
        "P0 test requires four independent primary classifiers in one evaluation graph."
    )
    graph = runtime.graph_compiler.compile(
        ["core.operator-intent", "core.session-mode", "core.anti-drift", "testing.strategy"],
        context,
    )

    assert graph.routing_budget["within_default"] is False
    assert graph.routing_budget["counts"]["primary_skills"] == 4
    assert (
        graph.routing_budget["justification"] == context.known_facts["god_layer.routing_limit_justification"]
    )


class _MissingEvidenceExecutor:
    identity = "test:missing-evidence"

    def execute(self, context, contract):
        default = GodLayerNativeExecutor(NATIVE_CONTROL_SPECS[0]).execute(context, contract)
        return default.model_copy(update={"evidence": []})


class _FakeExecutionClaimExecutor:
    identity = "test:fake-execution-claim"

    def execute(self, context, contract):
        default = GodLayerNativeExecutor(NATIVE_CONTROL_SPECS[0]).execute(context, contract)
        outputs = dict(default.outputs)
        outputs["message_classification"] = MessageClassification.SIDE_IDEA.value
        evidence = default.evidence[0].model_copy(update={"artifact_sha256": _sha(outputs)})
        return default.model_copy(update={"outputs": outputs, "evidence": [evidence]})


def test_missing_required_evidence_returns_unknown_and_never_complete() -> None:
    executors = ExecutorRegistry()
    executors.register("core.operator-intent", _MissingEvidenceExecutor())

    result = RuntimeV2(executors=executors).run(_context("classify operator message intent"))

    assert result.state == MissionState.FAILED
    assert result.truth_status == TruthStatus.UNKNOWN
    assert result.context.completed_skills == []


def test_fake_execution_claim_is_rejected_as_fail() -> None:
    executors = ExecutorRegistry()
    executors.register("core.operator-intent", _FakeExecutionClaimExecutor())

    result = RuntimeV2(executors=executors).run(_context("classify operator message intent"))

    assert result.state == MissionState.FAILED
    assert result.truth_status == TruthStatus.FAIL
    assert result.context.completed_skills == []


def test_one_runtime_and_one_canonical_registry_exist() -> None:
    root = Path(__file__).resolve().parents[2]
    runtime_declarations = [
        path
        for path in (root / "app").rglob("*.py")
        if "class RuntimeV2:" in path.read_text(encoding="utf-8")
    ]
    registries = [path for path in root.rglob("skills.registry.yaml") if ".pytest" not in str(path)]

    assert runtime_declarations == [root / "app" / "runtime_v2" / "engine.py"]
    assert registries == [root / "registry" / "skills.registry.yaml"]
    assert len(RuntimeV2().registry.skills) == 31
    assert P0_NATIVE_SKILLS <= set(RuntimeV2().registry.skills)
