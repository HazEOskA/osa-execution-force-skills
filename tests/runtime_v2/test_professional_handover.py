"""Focused tests for the professional.handover native migration.

This is the batch's Pattern-B' skill: it generates no new claims at all --
handover_report is a byte-exact reflection of MissionContext state other
skills already produced and the engine already verified.
"""

from __future__ import annotations

import hashlib
import json

from app.runtime_v2.contracts import (
    ArtifactRef,
    Blocker,
    EvidenceAuthority,
    ExecutionMode,
    MissionContext,
    MissionMemoryPatch,
    MissionState,
    Permission,
    Question,
    SkillResult,
    SkillStatus,
    TransitionType,
)
from app.runtime_v2.engine import (
    ExecutorRegistry,
    MemoryManager,
    MemoryPatchError,
    ProfessionalHandoverExecutor,
    RuntimeV2,
)

HANDOVER_TASK = "Write the final operator handoff with commands and artifacts."


def _completed_context() -> MissionContext:
    """A context shaped like one produced by a real prior mission run:
    completed_skills/evidence_refs/decisions genuinely populated, no open
    blockers/questions -- so the overall mission can reach COMPLETED (a
    mission with open blockers never does, regardless of any one skill's
    own PASS; that is separately covered below)."""
    return MissionContext(
        goal="Handover",
        original_intent=HANDOVER_TASK,
        completed_skills=["backend.platform-engineering"],
        evidence_refs=["11111111-1111-1111-1111-111111111111"],
        artifacts=[ArtifactRef(id="a1", uri="inline://spec", sha256="a" * 64)],
        decisions=["Specyfikacja zmiany backendowej została zmapowana na jawne wymagania."],
    )


def _completed_context_with_open_items() -> MissionContext:
    """Same as _completed_context but with real open blockers/questions, to
    prove the report reflects them faithfully. The overall mission cannot
    reach COMPLETED with open blockers present (engine-wide rule, not
    specific to this skill), so tests using this fixture assert on the
    skill's own completion_checks and report content, not overall state."""
    context = _completed_context()
    context.blockers = [
        Blocker(id="b1", reason="pending review", source_skill="backend.platform-engineering")
    ]
    context.open_questions = [
        Question(id="q1", text="Which environment?", required_context_path="repository")
    ]
    return context


def _runtime_with_handover(executor) -> RuntimeV2:
    executors = ExecutorRegistry()
    executors.register("professional.handover", executor)
    return RuntimeV2(executors=executors)


# A. valid handover with real, non-trivial mission state -----------------------


def test_valid_handover_reaches_completed_and_reflects_mission_state_exactly():
    runtime = RuntimeV2()
    context = _completed_context()
    result = runtime.run(context)
    assert result.state == MissionState.COMPLETED
    report = result.context.known_facts["professional.handover.report"]
    assert report["summary_of_completed_work"] == ["backend.platform-engineering"]
    assert report["evidence_index"] == context.evidence_refs
    assert report["artifacts_index"] == [item.model_dump(mode="python") for item in context.artifacts]
    assert report["decisions_log"] == context.decisions
    assert report["open_risks"] == []
    assert report["unresolved_questions"] == []


def test_open_blockers_and_questions_are_reflected_faithfully_in_the_report():
    # A mission with open blockers never reaches overall COMPLETED (an
    # engine-wide rule, not specific to this skill) -- so this asserts on
    # the skill's own completion check and the report's fidelity, not on
    # result.state.
    runtime = RuntimeV2()
    context = _completed_context_with_open_items()
    result = runtime.run(context)
    assert result.completion_checks.get("professional.handover:professional.handover.complete") is True
    report = result.context.known_facts["professional.handover.report"]
    assert report["open_risks"] == [item.model_dump(mode="python") for item in context.blockers]
    assert report["unresolved_questions"] == [
        item.model_dump(mode="python") for item in context.open_questions
    ]
    # the report faithfully carries the pre-existing blockers/questions
    # forward -- it must not have resolved them as a side effect.
    assert result.context.blockers == context.blockers
    assert result.context.open_questions == context.open_questions


# B. missing context (nothing completed) ----------------------------------------


def test_nothing_completed_asks_user_instead_of_fabricating():
    runtime = RuntimeV2()
    context = MissionContext(goal="Handover", original_intent=HANDOVER_TASK)
    result = runtime.run(context)
    assert result.state == MissionState.WAITING_FOR_USER
    assert result.context.open_questions[0].id == "handover-nothing-completed"
    assert "professional.handover.report" not in result.context.known_facts


# C. "ambiguous target" analogue: empty completed_skills with other state present --


def test_empty_completed_skills_still_asks_even_with_other_state_present():
    runtime = RuntimeV2()
    context = MissionContext(
        goal="Handover",
        original_intent=HANDOVER_TASK,
        decisions=["some unrelated decision"],
        evidence_refs=["orphan-evidence-id"],
    )
    result = runtime.run(context)
    assert result.state == MissionState.WAITING_FOR_USER
    assert result.context.open_questions[0].id == "handover-nothing-completed"


# D. fidelity violation is this skill's "destructive/unsupported" analogue -----


def test_engine_rejects_a_report_that_diverges_from_real_context():
    class FabricatingExecutor:
        identity = "test:handover-fabricating"

        def execute(self, context, contract):
            result = ProfessionalHandoverExecutor().execute(context, contract)
            fabricated_report = dict(result.outputs["handover_report"])
            fabricated_report["summary_of_completed_work"] = ["something-that-never-ran"]
            outputs = {"handover_report": fabricated_report}
            evidence = result.evidence[0].model_copy(update={"artifact_sha256": _output_sha(outputs)})
            return result.model_copy(update={"outputs": outputs, "evidence": [evidence]})

    runtime = _runtime_with_handover(FabricatingExecutor())
    result = runtime.run(_completed_context())
    assert result.state != MissionState.COMPLETED
    assert result.completion_checks.get("professional.handover:professional.handover.complete") in (
        False,
        None,
    )


def _output_sha(outputs) -> str:
    encoded = json.dumps(outputs, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(encoded).hexdigest()


# E. evidence failure (tampered assertion) ---------------------------------------


def test_engine_rejects_tampered_evidence_assertion():
    class BadEvidenceExecutor:
        identity = "test:handover-bad-evidence"

        def execute(self, context, contract):
            result = ProfessionalHandoverExecutor().execute(context, contract)
            tampered = result.evidence[0].model_copy(update={"exact_assertion": "fabricated assertion"})
            return result.model_copy(update={"evidence": [tampered]})

    runtime = _runtime_with_handover(BadEvidenceExecutor())
    result = runtime.run(_completed_context())
    assert result.state == MissionState.FAILED
    assert result.events[-1].event_type == "RESULT_REJECTED"


# F. memory patch correctness -----------------------------------------------------


def test_memory_manager_rejects_patch_paths_outside_contract():
    manager = MemoryManager()
    context = _completed_context()
    contract = RuntimeV2().catalog["professional.handover"]
    disallowed = MissionMemoryPatch(add_blockers=[Blocker(id="x", reason="not allowed", source_skill=None)])
    try:
        manager.apply(context, disallowed, contract)
    except MemoryPatchError as exc:
        assert "add_blockers" in str(exc)
    else:
        raise AssertionError("expected MemoryPatchError for a disallowed patch path")


def test_memory_manager_accepts_declared_patch_paths():
    manager = MemoryManager()
    context = _completed_context()
    contract = RuntimeV2().catalog["professional.handover"]
    allowed = MissionMemoryPatch(
        add_decisions=["Raport przekazania zbudowany z wiernego odwzorowania stanu misji."],
        merge_known_facts={"professional.handover.report": {"ok": True}},
    )
    updated = manager.apply(context, allowed, contract)
    assert "Raport przekazania zbudowany z wiernego odwzorowania stanu misji." in updated.decisions
    assert updated.known_facts["professional.handover.report"] == {"ok": True}


def test_executor_never_resolves_blockers_or_questions():
    executor = ProfessionalHandoverExecutor()
    contract = RuntimeV2().catalog["professional.handover"]
    context = _completed_context()
    result = executor.execute(
        {
            "goal": context.goal,
            "original_intent": context.original_intent,
            "completed_skills": context.completed_skills,
            "evidence_refs": context.evidence_refs,
            "artifacts": [item.model_dump(mode="python") for item in context.artifacts],
            "decisions": context.decisions,
            "blockers": [item.model_dump(mode="python") for item in context.blockers],
            "open_questions": [item.model_dump(mode="python") for item in context.open_questions],
        },
        contract,
    )
    assert result.memory_patch.resolve_blockers == []
    assert result.memory_patch.resolve_questions == []
    assert result.memory_patch.add_blockers == []
    assert result.memory_patch.add_open_questions == []


# G. transition correctness --------------------------------------------------------


def test_transitions_match_outcome_kind():
    runtime = RuntimeV2()
    completed = runtime.run(_completed_context())
    assert completed.transitions[-1].kind == TransitionType.COMPLETE

    asked = runtime.run(MissionContext(goal="Handover", original_intent=HANDOVER_TASK))
    assert asked.transitions[0].kind == TransitionType.ASK_USER


# H. permission behavior ------------------------------------------------------------


def test_green_permission_runs_without_approval_gate():
    runtime = RuntimeV2()
    contract = runtime.catalog["professional.handover"]
    assert contract.permission == Permission.GREEN
    result = runtime.run(_completed_context())
    assert not any(event.event_type == "PERMISSION_GATE" for event in result.events)
    assert result.state == MissionState.COMPLETED


# I. executor exception / fail-closed boundary -------------------------------------------


def test_executor_exception_is_fail_closed():
    class RaisingExecutor:
        identity = "test:handover-raising"

        def execute(self, context, contract):
            raise RuntimeError("controlled failure")

    runtime = _runtime_with_handover(RaisingExecutor())
    result = runtime.run(_completed_context())
    assert result.state == MissionState.FAILED
    assert result.events[-1].event_type == "EXECUTOR_EXCEPTION"


# J. no false PASS -----------------------------------------------------------------------


def test_pass_evidence_is_mechanically_verified_not_self_claimed_independent():
    runtime = RuntimeV2()
    result = runtime.run(_completed_context())
    assert len(result.evidence) == 1
    verified = result.evidence[0]
    assert verified.authority == EvidenceAuthority.MECHANICALLY_VERIFIED
    assert verified.authority != EvidenceAuthority.INDEPENDENTLY_VERIFIED
    assert verified.executor_identity == "osa-native:professional.handover:v2"


def test_executor_never_claims_independently_verified_authority():
    executor = ProfessionalHandoverExecutor()
    contract = RuntimeV2().catalog["professional.handover"]
    context = _completed_context()
    result = executor.execute(
        {
            "goal": context.goal,
            "original_intent": context.original_intent,
            "completed_skills": context.completed_skills,
            "evidence_refs": context.evidence_refs,
            "artifacts": [item.model_dump(mode="python") for item in context.artifacts],
            "decisions": context.decisions,
            "blockers": [item.model_dump(mode="python") for item in context.blockers],
            "open_questions": [item.model_dump(mode="python") for item in context.open_questions],
        },
        contract,
    )
    assert result.status == SkillStatus.PASS
    assert result.evidence[0].claimed_authority == EvidenceAuthority.CLAIMED


# K. integration through RuntimeV2.run() -------------------------------------------------


def test_full_run_completion_checks_and_evidence_chain():
    runtime = RuntimeV2()
    result = runtime.run(_completed_context())
    assert result.completion_checks == {
        "professional.handover:professional.handover.complete": True,
        "mission:no_open_questions": True,
        "mission:no_blockers": True,
    }
    assert "professional.handover" in result.context.completed_skills


# L. resolver -> DAG -> executor -> evidence -> final state -----------------------------------


def test_natural_language_resolves_through_full_pipeline_to_completed():
    runtime = RuntimeV2()
    context = _completed_context()
    resolution = runtime.resolve(HANDOVER_TASK, context)
    assert resolution.selected_starting_skills == ["professional.handover"]

    result = runtime.run(context)
    assert result.resolution.selected_starting_skills == ["professional.handover"]
    assert result.graph is not None
    assert result.graph.topological_order == ["professional.handover"]
    assert result.state == MissionState.COMPLETED
    assert result.evidence[0].check_id == "professional.handover.complete"


# Fail-closed semantics must not weaken for skills that stayed LEGACY_DESCRIPTOR.


def test_a_still_legacy_skill_remains_executor_missing_after_this_migration():
    runtime = RuntimeV2()
    contract = runtime.catalog["systems.architecture"]
    assert contract.execution_mode == ExecutionMode.LEGACY_DESCRIPTOR
    context = MissionContext(
        goal="Design system",
        original_intent="Define the component responsibility boundaries for this system.",
    )
    result = runtime.run(context)
    assert result.state == MissionState.BLOCKED
    assert result.context.blockers[0].id == "executor-systems.architecture"
    assert result.events[-1].event_type == "EXECUTOR_MISSING"


def test_result_type_is_the_real_skill_result_not_a_placeholder():
    executor = ProfessionalHandoverExecutor()
    contract = RuntimeV2().catalog["professional.handover"]
    context = _completed_context()
    result = executor.execute(
        {
            "goal": context.goal,
            "original_intent": context.original_intent,
            "completed_skills": context.completed_skills,
            "evidence_refs": context.evidence_refs,
            "artifacts": [item.model_dump(mode="python") for item in context.artifacts],
            "decisions": context.decisions,
            "blockers": [item.model_dump(mode="python") for item in context.blockers],
            "open_questions": [item.model_dump(mode="python") for item in context.open_questions],
        },
        contract,
    )
    assert isinstance(result, SkillResult)
    assert result.status == SkillStatus.PASS
