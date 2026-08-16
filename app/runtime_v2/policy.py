"""Deterministic transition policy for RuntimeV2.

The executor is not the authority on what the mission does next. It reports
what it observed -- status, outputs, evidence, memory patch, risks, questions,
a pending host action, an optional rollback request -- and it may attach a
*proposal* (``SkillResult.transition_intent``). The proposal is validated
against the skill contract, and is then used only as a routing hint for
choosing a destination among the graph nodes that are already ready.

The transition itself is decided here, from mission state alone:

* verified skill status,
* the contract's declared ``allowed_transitions``,
* a pending host action,
* a rollback request,
* questions raised for the user,
* mission blockers,
* graph readiness and remaining skills,
* the retry budget,
* completion criteria.

The property this buys, and that ``tests/runtime_v2/test_runtime_policy_engine.py``
asserts directly: the same mission state, the same evidence and the same
contract always produce the same transition, whatever model (or fixture, or
adversary) sits behind the executor and however it labels its own intent.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field

from .contracts import SkillStatus, TransitionType


@dataclass(frozen=True)
class PolicyInput:
    """Everything the policy is allowed to look at. Deliberately excludes the
    executor's proposed transition: a field that is not here cannot influence
    the decision."""

    skill_id: str
    status: SkillStatus
    allowed_transitions: frozenset[TransitionType]
    has_pending_host_action: bool = False
    has_rollback_request: bool = False
    raised_questions: tuple[str, ...] = ()
    blockers: tuple[str, ...] = ()
    ready_destinations: tuple[str, ...] = ()
    remaining_skills: tuple[str, ...] = ()
    retries_used: int = 0
    retry_limit: int = 1
    completion_checks: Mapping[str, bool] = field(default_factory=dict)

    @classmethod
    def build(
        cls,
        *,
        skill_id: str,
        status: SkillStatus,
        allowed_transitions: Sequence[TransitionType],
        has_pending_host_action: bool,
        has_rollback_request: bool,
        raised_questions: Sequence[str],
        blockers: Sequence[str],
        ready_destinations: Sequence[str],
        remaining_skills: Sequence[str],
        retries_used: int,
        retry_limit: int,
        completion_checks: Mapping[str, bool],
    ) -> PolicyInput:
        return cls(
            skill_id=skill_id,
            status=status,
            allowed_transitions=frozenset(allowed_transitions),
            has_pending_host_action=has_pending_host_action,
            has_rollback_request=has_rollback_request,
            raised_questions=tuple(raised_questions),
            blockers=tuple(blockers),
            ready_destinations=tuple(ready_destinations),
            remaining_skills=tuple(remaining_skills),
            retries_used=retries_used,
            retry_limit=retry_limit,
            completion_checks=dict(completion_checks),
        )


@dataclass(frozen=True)
class PolicyDecision:
    """The authoritative transition, plus the rule that produced it.

    ``holds_mission`` marks the case where a BLOCKED skill offers the runtime
    no control transition its contract permits: the mission stops at BLOCKED
    instead of being pushed forward by a transition nothing authorised.
    """

    kind: TransitionType
    reason: str
    rule_id: str
    holds_mission: bool = False


class RuntimePolicyEngine:
    """Pure, total, deterministic mapping from mission state to transition."""

    def decide(self, state: PolicyInput) -> PolicyDecision:
        allowed = state.allowed_transitions

        # 1. A compensating action was requested as data. It outranks
        #    everything else: leaving a half-applied change in place while the
        #    mission moves on is the worst available outcome.
        if state.has_rollback_request and TransitionType.ROLLBACK in allowed:
            return PolicyDecision(
                kind=TransitionType.ROLLBACK,
                reason=f"{state.skill_id} zgłosił rollback_request; runtime wykonuje kompensację.",
                rule_id="rollback.requested",
            )

        # 2. A bound host action is pending. The mission cannot proceed inside
        #    OSA until the host submits a result and OSA verifies it.
        if state.has_pending_host_action and TransitionType.HOST_ACTION_REQUIRED in allowed:
            return PolicyDecision(
                kind=TransitionType.HOST_ACTION_REQUIRED,
                reason=f"{state.skill_id} ma otwartą host action; wymagane jest działanie hosta.",
                rule_id="host-action.pending",
            )

        if state.status == SkillStatus.BLOCKED:
            return self._decide_blocked(state)
        if state.status == SkillStatus.FAILED:
            return self._decide_failed(state)
        return self._decide_pass(state)

    def _decide_blocked(self, state: PolicyInput) -> PolicyDecision:
        allowed = state.allowed_transitions
        if state.raised_questions and TransitionType.ASK_USER in allowed:
            return PolicyDecision(
                kind=TransitionType.ASK_USER,
                reason=(
                    f"{state.skill_id} wymaga odpowiedzi użytkownika: {', '.join(state.raised_questions)}."
                ),
                rule_id="blocked.questions",
            )
        if state.blockers and TransitionType.REPLAN in allowed:
            return PolicyDecision(
                kind=TransitionType.REPLAN,
                reason=f"{state.skill_id} zablokowany brakującym wejściem; wymagane przeplanowanie.",
                rule_id="blocked.replan",
            )
        if state.blockers and TransitionType.ABORT in allowed:
            return PolicyDecision(
                kind=TransitionType.ABORT,
                reason=(
                    f"{state.skill_id} zablokowany bez ścieżki przeplanowania: {', '.join(state.blockers)}."
                ),
                rule_id="blocked.abort",
            )
        if TransitionType.REQUIRE_APPROVAL in allowed:
            return PolicyDecision(
                kind=TransitionType.REQUIRE_APPROVAL,
                reason=f"{state.skill_id} wymaga zatwierdzenia przed kontynuacją.",
                rule_id="blocked.approval",
            )
        return PolicyDecision(
            kind=self._terminal_kind(state),
            reason=f"{state.skill_id} jest zablokowany, a kontrakt nie daje żadnego przejścia kontrolnego.",
            rule_id="blocked.hold",
            holds_mission=True,
        )

    def _decide_failed(self, state: PolicyInput) -> PolicyDecision:
        allowed = state.allowed_transitions
        # A failure that recorded a blocker is not a diagnosable hiccup: the
        # mission has a named reason it cannot proceed.
        if state.blockers and TransitionType.ABORT in allowed:
            return PolicyDecision(
                kind=TransitionType.ABORT,
                reason=f"{state.skill_id} zawiódł z blokerem: {', '.join(state.blockers)}.",
                rule_id="failure.abort",
            )
        if TransitionType.RETRY in allowed and not state.blockers and state.retries_used <= state.retry_limit:
            return PolicyDecision(
                kind=TransitionType.RETRY,
                reason=(
                    f"{state.skill_id} zawiódł bez blokera; budżet retry "
                    f"({state.retries_used}/{state.retry_limit}) pozwala na ponowienie."
                ),
                rule_id="failure.retry",
            )
        if TransitionType.DEBUG in allowed and not state.blockers:
            return PolicyDecision(
                kind=TransitionType.DEBUG,
                reason=f"{state.skill_id} zawiódł bez blokera; wymagana diagnoza.",
                rule_id="failure.debug",
            )
        if TransitionType.ABORT in allowed:
            return PolicyDecision(
                kind=TransitionType.ABORT,
                reason=f"{state.skill_id} zawiódł i kontrakt nie daje ścieżki naprawczej.",
                rule_id="failure.abort-fallback",
            )
        return PolicyDecision(
            kind=self._terminal_kind(state),
            reason=f"{state.skill_id} zawiódł, a kontrakt nie deklaruje żadnego przejścia naprawczego.",
            rule_id="failure.no-control-transition",
        )

    def _decide_pass(self, state: PolicyInput) -> PolicyDecision:
        allowed = state.allowed_transitions
        if TransitionType.NEXT_SKILL in allowed and state.ready_destinations:
            return PolicyDecision(
                kind=TransitionType.NEXT_SKILL,
                reason=(
                    f"{state.skill_id} przeszedł; graf ma gotowe skille: "
                    f"{', '.join(state.ready_destinations)}."
                ),
                rule_id="pass.next-skill",
            )
        if TransitionType.COMPLETE in allowed:
            return PolicyDecision(
                kind=TransitionType.COMPLETE,
                reason=f"{state.skill_id} przeszedł; runtime weryfikuje kryteria ukończenia misji.",
                rule_id="pass.complete",
            )
        if TransitionType.NEXT_SKILL in allowed:
            return PolicyDecision(
                kind=TransitionType.NEXT_SKILL,
                reason=(
                    f"{state.skill_id} przeszedł, ale kontrakt nie pozwala zakończyć misji, "
                    "a graf nie ma gotowego następnika."
                ),
                rule_id="pass.next-skill-missing",
            )
        return PolicyDecision(
            kind=self._terminal_kind(state),
            reason=f"{state.skill_id} przeszedł, a kontrakt nie deklaruje przejścia wyjściowego.",
            rule_id="pass.no-exit-transition",
        )

    @staticmethod
    def _terminal_kind(state: PolicyInput) -> TransitionType:
        """Kind recorded on the transition contract when no rule applies. It is
        only a label -- ``holds_mission`` and the runtime's own gates decide
        what actually happens."""
        for candidate in (
            TransitionType.COMPLETE,
            TransitionType.NEXT_SKILL,
            TransitionType.ASK_USER,
            TransitionType.ABORT,
        ):
            if candidate in state.allowed_transitions:
                return candidate
        return TransitionType.ABORT
