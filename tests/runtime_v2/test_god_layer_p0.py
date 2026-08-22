from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

import app.runtime_v2.engine as runtime_engine
from app.runtime_v2 import (
    MessageClassification,
    MissionContext,
    MissionState,
    RuntimeV2,
    SessionMode,
    TruthStatus,
)
from app.runtime_v2.contracts import Question, RoutingAction, SkillStatus
from app.runtime_v2.engine import (
    ContractError,
    EvidenceError,
    ExecutorRegistry,
    GodLayerNativeExecutor,
    GraphCompileError,
    StateTransitionError,
    _sha,
)
from app.runtime_v2.god_layer import (
    NATIVE_CONTROL_SPECS,
    GodLayerBackingError,
    build_anti_drift,
    build_operator_intent,
    build_session_closeout,
    build_session_mode,
    classify_operator_message,
    classify_session_mode,
)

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


@pytest.mark.parametrize(
    ("message", "active_mission", "expected"),
    [
        ("   ", None, MessageClassification.CONVERSATION),
        ("STOP", "Repair gateway", MessageClassification.STOP_COMMAND),
        ("close session", "Repair gateway", MessageClassification.SESSION_CLOSE),
        ("garage: content system", "Repair gateway", MessageClassification.GARAGE_ITEM),
        ("by the way build content", "Repair gateway", MessageClassification.SIDE_IDEA),
        ("new priority: repair auth", "Repair gateway", MessageClassification.NEW_PRIORITY),
        (
            "change the mission scope to auth",
            "Repair gateway",
            MessageClassification.MISSION_CORRECTION,
        ),
        ("continue repair", "Repair gateway", MessageClassification.MISSION_INPUT),
        ("hello", None, MessageClassification.CONVERSATION),
    ],
)
def test_operator_intent_classifier_covers_every_control_class(
    message: str,
    active_mission: str | None,
    expected: MessageClassification,
) -> None:
    assert classify_operator_message(message, active_mission) == expected


@pytest.mark.parametrize(
    ("message", "active_mission", "expected"),
    [
        ("STOP", "Repair gateway", SessionMode.EMERGENCY),
        ("active outage", "Repair gateway", SessionMode.EMERGENCY),
        ("diagnose gateway", "Repair gateway", SessionMode.DEBUG),
        ("audit runtime", "Repair gateway", SessionMode.AUDIT),
        ("implement runtime", "Repair gateway", SessionMode.BUILD),
        ("architecture lock", "Repair gateway", SessionMode.ARCHITECTURE),
        ("brainstorm controls", "Repair gateway", SessionMode.IDEATION),
        ("execute validation", "Repair gateway", SessionMode.EXECUTE),
        ("continue", "Repair gateway", SessionMode.MISSION),
        ("hello", None, SessionMode.CONVERSATION),
    ],
)
def test_session_mode_classifier_covers_every_primary_mode(
    message: str,
    active_mission: str | None,
    expected: SessionMode,
) -> None:
    assert classify_session_mode(message, active_mission) == expected


def test_native_builders_fail_closed_on_missing_or_invalid_projection() -> None:
    with pytest.raises(GodLayerBackingError, match="OPERATOR_MESSAGE_UNKNOWN"):
        build_operator_intent({})
    with pytest.raises(GodLayerBackingError, match="OPERATOR_INTENT_UNKNOWN"):
        build_operator_intent({"operator_message": "continue", "active_mission": 7})
    with pytest.raises(GodLayerBackingError, match="SESSION_MODE_UNKNOWN"):
        build_session_mode({"operator_message": "continue", "active_mission": 7})
    with pytest.raises(GodLayerBackingError, match="ANTI_DRIFT_UNKNOWN"):
        build_anti_drift({"operator_message": "continue"})


def test_session_closeout_builder_rejects_each_incomplete_native_backing_layer() -> None:
    with pytest.raises(GodLayerBackingError, match="known_facts are missing"):
        build_session_closeout({})
    with pytest.raises(GodLayerBackingError, match="verified handover backing is missing"):
        build_session_closeout({"known_facts": {}})
    with pytest.raises(GodLayerBackingError, match="handover backing is incomplete"):
        build_session_closeout(
            {"known_facts": {"professional.handover.report": {"summary_of_completed_work": []}}}
        )
    handover = {
        "summary_of_completed_work": [],
        "decisions_log": [],
        "open_risks": [],
        "unresolved_questions": [],
        "evidence_index": [],
        "artifacts_index": [],
    }
    with pytest.raises(GodLayerBackingError, match="garage_items have invalid type"):
        build_session_closeout(
            {
                "known_facts": {"professional.handover.report": handover},
                "garage_items": "not-a-list",
            }
        )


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


def test_catalog_rejects_duplicate_capability_ownership_as_drift() -> None:
    runtime = RuntimeV2()
    contract = runtime.catalog["core.session-mode"]
    duplicate = runtime.catalog["core.operator-intent"].capabilities
    runtime.catalog.contracts["core.session-mode"] = contract.model_copy(update={"capabilities": duplicate})

    with pytest.raises(ContractError, match="DRIFT duplicate capability owners"):
        runtime.catalog._check_references()


def test_off_catalog_vocabulary_abstains_even_with_a_loose_strong_candidate() -> None:
    task = "classify message nebula quartz zephyr cobalt tundra"
    resolution = RuntimeV2().resolve(task, _context(task))

    assert resolution.routing_action == RoutingAction.ABSTAIN
    assert resolution.selected_starting_skills == []


def test_control_postcondition_requires_contract_and_replayable_projection() -> None:
    runtime = RuntimeV2()
    context = _context("classify operator message intent")

    assert (
        runtime.evidence_verifier._mechanical_postcondition(
            "core.operator-intent.complete",
            {},
            context,
            None,
        )
        is False
    )
    assert (
        runtime.evidence_verifier._mechanical_postcondition(
            "session.closeout.complete",
            {},
            context,
            runtime.catalog["session.closeout"],
        )
        is False
    )


def test_native_executor_reports_unknown_when_builder_backing_is_missing() -> None:
    runtime = RuntimeV2()
    spec = NATIVE_CONTROL_SPECS[0]
    result = GodLayerNativeExecutor(spec).execute({}, runtime.catalog[spec.skill_id])

    assert result.status == SkillStatus.BLOCKED
    assert result.questions_for_user[0].id == "core.operator-intent-backing-missing"
    assert result.transition_intent is not None
    assert result.transition_intent.reason.endswith("status remains UNKNOWN.")


def test_tests_run_uses_closed_windows_environment_and_preserves_non_python_argv(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    captured: dict[str, object] = {}
    monkeypatch.setattr(
        runtime_engine,
        "_git_source_snapshot",
        lambda repository: {"top_level": str(tmp_path)},
    )
    monkeypatch.setattr(
        runtime_engine,
        "os",
        SimpleNamespace(
            name="nt",
            environ={
                "PATH": "trusted-path",
                "HOME": str(tmp_path),
                "SYSTEMROOT": "C:\\Windows",
            },
        ),
    )

    def fake_run(argv, **kwargs):
        captured["argv"] = argv
        captured["env"] = kwargs["env"]
        return SimpleNamespace(returncode=0, stdout="v1", stderr="")

    monkeypatch.setattr(runtime_engine.subprocess, "run", fake_run)

    result = runtime_engine.tests_run(str(tmp_path), ["node", "--version"])

    assert captured["argv"] == ["node", "--version"]
    assert captured["env"] == {
        "PATH": "trusted-path",
        "HOME": str(tmp_path),
        "LANG": "C.UTF-8",
        "PYTHONDONTWRITEBYTECODE": "1",
        "CI": "1",
        "SYSTEMROOT": "C:\\Windows",
    }
    assert result["status"] == "PASS"


def test_runtime_rejects_persisted_constitution_drift_before_routing() -> None:
    context = _context("classify operator message intent")
    context.known_facts["policy.constitution"] = {"status": "tampered"}

    with pytest.raises(StateTransitionError, match="Persisted Constitution fact conflicts"):
        RuntimeV2().run(context)


def test_runtime_rejects_invalid_native_control_shapes(monkeypatch: pytest.MonkeyPatch) -> None:
    runtime = RuntimeV2()
    context = _context("classify operator message intent")
    monkeypatch.setattr(
        runtime_engine,
        "build_operator_intent",
        lambda projection: {"message_classification": 7},
    )
    with pytest.raises(StateTransitionError, match="classification is invalid"):
        runtime.run(context)

    monkeypatch.undo()
    runtime = RuntimeV2()
    context = _context("classify operator message intent")
    monkeypatch.setattr(
        runtime_engine,
        "build_session_mode",
        lambda projection: {"primary_mode": SessionMode.MISSION.value, "support_state": "invalid"},
    )
    with pytest.raises(StateTransitionError, match="support_state is invalid"):
        runtime._apply_god_layer_control(context, context.operator_message)

    monkeypatch.undo()
    runtime = RuntimeV2()
    context = _context("classify operator message intent")
    monkeypatch.setattr(
        runtime_engine,
        "build_anti_drift",
        lambda projection: {
            "active_mission_projection": "",
            "message_classification": MessageClassification.MISSION_CORRECTION.value,
            "mission_mutation_allowed": True,
            "garage_item_created": False,
            "execution_allowed": True,
        },
    )
    with pytest.raises(StateTransitionError, match="projected mission is invalid"):
        runtime._apply_god_layer_control(context, context.operator_message)


def test_global_truth_gate_fails_each_closed_world_precondition() -> None:
    runtime = RuntimeV2()

    missing_policy = runtime.run(_context("classify operator message intent"))
    assert missing_policy.graph is not None
    missing_policy.context.known_facts.pop("policy.constitution")
    assert (
        runtime._global_truth_gate(
            missing_policy.graph,
            missing_policy.evidence,
            missing_policy.context,
        )
        is False
    )

    unresolved = runtime.run(_context("classify operator message intent"))
    assert unresolved.graph is not None
    unresolved.context.open_questions.append(Question(id="truth-gap", text="Evidence unresolved"))
    assert runtime._global_truth_gate(unresolved.graph, unresolved.evidence, unresolved.context) is False

    incomplete = runtime.run(_context("classify operator message intent"))
    assert incomplete.graph is not None
    incomplete.context.completed_skills.clear()
    assert runtime._global_truth_gate(incomplete.graph, incomplete.evidence, incomplete.context) is False

    evidence_gap = runtime.run(_context("classify operator message intent"))
    assert evidence_gap.graph is not None
    assert runtime._global_truth_gate(evidence_gap.graph, [], evidence_gap.context) is False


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
