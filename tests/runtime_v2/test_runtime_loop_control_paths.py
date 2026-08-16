"""Control-flow outcomes of the runtime loop that the happy path never reaches.

Each of these is a place where the runtime refuses to move the mission
forward: a BLOCKED skill whose contract offers no control transition, a
HOST_ACTION_REQUIRED decision with no bound action, a permission gate, an
exhausted graph. They are the difference between "the mission stopped" and
"the mission quietly continued on an unverified premise", so each gets a test
that drives the real loop rather than the policy engine in isolation.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from app.runtime_v2.contracts import (
    ApprovalGrant,
    HostActionRequest,
    MissionMemoryPatch,
    MissionState,
    Permission,
    Question,
    SkillResult,
    SkillStatus,
    TransitionIntent,
    TransitionType,
)
from app.runtime_v2.engine import (
    AntiShortcutExecutor,
    ExecutorRegistry,
    RuntimeV2,
    TestingStrategyExecutor,
)


def _runtime(testing_executor, audit_executor=None) -> RuntimeV2:
    executors = ExecutorRegistry()
    executors.register("testing.strategy", testing_executor)
    executors.register("audit.anti-shortcut", audit_executor or AntiShortcutExecutor())
    return RuntimeV2(executors=executors)


def _allow(runtime: RuntimeV2, skill_id: str, **updates) -> None:
    contract = runtime.catalog[skill_id]
    runtime.catalog.contracts[skill_id] = contract.model_copy(update=updates)


@dataclass
class ScriptedExecutor:
    """Returns a caller-supplied SkillResult, so the loop -- not the executor --
    is what the test is exercising."""

    result_factory: object
    identity: str = "test:scripted"
    calls: int = field(default=0)

    def execute(self, context, contract) -> SkillResult:
        self.calls += 1
        return self.result_factory(context, contract)  # type: ignore[operator]


# --- BLOCKED with no control transition -------------------------------------


def test_a_blocked_skill_with_no_control_transition_holds_the_mission(mission_context):
    """audit.anti-shortcut is the graph leaf, so narrowing its contract to
    COMPLETE alone leaves the runtime with nothing it is allowed to do when the
    skill blocks. The mission must hold at BLOCKED, not be pushed to COMPLETE."""

    def _blocked(context, contract) -> SkillResult:
        return SkillResult(
            status=SkillStatus.BLOCKED,
            questions_for_user=[Question(id="held", text="needs an answer nobody may be asked for")],
            transition_intent=TransitionIntent(
                kind=TransitionType.COMPLETE, reason="proposal the runtime will not honour"
            ),
        )

    runtime = _runtime(TestingStrategyExecutor(), ScriptedExecutor(_blocked))
    _allow(runtime, "audit.anti-shortcut", allowed_transitions=[TransitionType.COMPLETE])
    result = runtime.run(mission_context.model_copy(deep=True))
    assert result.state == MissionState.BLOCKED
    assert result.events[-1].event_type == "SKILL_BLOCKED"
    decided = [item for item in result.events if item.event_type == "TRANSITION_DECIDED"]
    assert decided[-1].payload["rule"] == "blocked.hold"


# --- HOST_ACTION_REQUIRED without a bound action -----------------------------


def test_host_action_required_without_a_bound_action_blocks_the_mission(mission_context):
    """The runtime never announces HOST_ACTION_REQUIRED it cannot bind: the
    decision and the pending action have to agree or the mission stops."""

    runtime = _runtime(TestingStrategyExecutor())
    original_decide = runtime.policy.decide

    def _decide(state):
        decision = original_decide(state)
        return decision.__class__(
            kind=TransitionType.HOST_ACTION_REQUIRED,
            reason=decision.reason,
            rule_id="fixture.forced-host-action",
        )

    runtime.policy.decide = _decide  # type: ignore[method-assign]
    result = runtime.run(mission_context.model_copy(deep=True))
    assert result.state == MissionState.BLOCKED
    assert result.events[-1].event_type == "HOST_ACTION_MISSING"


def test_a_bound_host_action_reaches_host_action_required(mission_context):
    def _requests(context, contract) -> SkillResult:
        request = HostActionRequest(
            mission_id=context["mission_id"],
            skill_id=contract.skill_id,
            operation="implement_change",
            repository=".",
            allowed_scope=["app/"],
            instructions="do exactly this",
            required_evidence=["x"],
            attempt=1,
        )
        return SkillResult(
            status=SkillStatus.BLOCKED,
            memory_patch=MissionMemoryPatch(set_pending_host_action=request),
            transition_intent=TransitionIntent(
                kind=TransitionType.HOST_ACTION_REQUIRED, reason="host work required"
            ),
        )

    runtime = _runtime(ScriptedExecutor(_requests))
    contract = runtime.catalog["testing.strategy"]
    _allow(
        runtime,
        "testing.strategy",
        allowed_transitions=[*contract.allowed_transitions, TransitionType.HOST_ACTION_REQUIRED],
        context_write_paths=[*contract.context_write_paths, "set_pending_host_action"],
    )
    result = runtime.run(mission_context.model_copy(deep=True))
    assert result.state == MissionState.HOST_ACTION_REQUIRED
    assert result.events[-1].event_type == "HOST_ACTION_REQUIRED"
    assert result.context.pending_host_action is not None


# --- approval gate -----------------------------------------------------------


def test_require_approval_puts_the_mission_in_waiting_for_approval(mission_context):
    def _needs_approval(context, contract) -> SkillResult:
        return SkillResult(
            status=SkillStatus.BLOCKED,
            transition_intent=TransitionIntent(
                kind=TransitionType.REQUIRE_APPROVAL, reason="operator approval required"
            ),
        )

    runtime = _runtime(ScriptedExecutor(_needs_approval))
    contract = runtime.catalog["testing.strategy"]
    _allow(
        runtime,
        "testing.strategy",
        allowed_transitions=[*contract.allowed_transitions, TransitionType.REQUIRE_APPROVAL],
    )
    result = runtime.run(mission_context.model_copy(deep=True))
    assert result.state == MissionState.WAITING_FOR_APPROVAL
    assert result.events[-1].event_type == "WAITING_FOR_APPROVAL"
    assert result.transitions[-1].kind == TransitionType.REQUIRE_APPROVAL


# --- NEXT_SKILL with nothing ready -------------------------------------------


def test_next_skill_with_no_ready_destination_blocks_the_mission(mission_context):
    """testing.strategy cannot COMPLETE by contract. If the graph offers no
    successor, the mission must stop rather than declare success."""

    passing = TestingStrategyExecutor()

    def _audit_never_ready(context, contract) -> SkillResult:
        raise AssertionError("audit must not run in this scenario")

    runtime = _runtime(passing, ScriptedExecutor(_audit_never_ready))
    # Force the audit skill to be already completed so nothing is ready after
    # testing.strategy passes.
    context = mission_context.model_copy(deep=True)
    context.completed_skills = ["audit.anti-shortcut"]
    result = runtime.run(context)
    assert result.state == MissionState.BLOCKED
    assert result.events[-1].event_type == "NEXT_SKILL_MISSING"


# --- approval already granted keeps the gate open ----------------------------


def test_permission_gate_releases_once_an_engine_verified_approval_exists(runtime_v2, mission_context):
    context = mission_context.model_copy(deep=True)
    context.original_intent = "Run an appsec security review"
    blocked = runtime_v2.run(context.model_copy(deep=True))
    assert blocked.state == MissionState.WAITING_FOR_APPROVAL

    context.approvals = [
        ApprovalGrant(
            approval_id="approval-1",
            skill_id="security.application-defense",
            permission=Permission.YELLOW,
            operation_hash="f" * 64,
            verified_by_engine=True,
        )
    ]
    released = runtime_v2.run(context)
    assert released.state != MissionState.WAITING_FOR_APPROVAL


# --- questions ---------------------------------------------------------------


def test_a_question_raised_by_a_skill_moves_the_mission_to_waiting_for_user(mission_context):
    def _asks(context, contract) -> SkillResult:
        return SkillResult(
            status=SkillStatus.BLOCKED,
            questions_for_user=[
                Question(
                    id="fixture-question",
                    text="Which repository should be inspected?",
                    required_context_path="repository",
                )
            ],
            transition_intent=TransitionIntent(kind=TransitionType.ASK_USER, reason="needs an answer"),
        )

    runtime = _runtime(ScriptedExecutor(_asks))
    result = runtime.run(mission_context.model_copy(deep=True))
    assert result.state == MissionState.WAITING_FOR_USER
    assert result.events[-1].event_type == "WAITING_FOR_USER"
    assert [item.id for item in result.context.open_questions] == ["fixture-question"]
