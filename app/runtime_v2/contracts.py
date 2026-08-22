from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum
from typing import Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, JsonValue, field_validator, model_validator

from app.registry_compiler import WZOR_ID, WZOR_SHA256, WZOR_WERSJI


def _id() -> str:
    return str(uuid4())


def _now() -> datetime:
    return datetime.now(UTC)


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", use_enum_values=False)


class Permission(StrEnum):
    GREEN = "GREEN"
    YELLOW = "YELLOW"
    RED = "RED"
    BLACK = "BLACK"


class ExecutionMode(StrEnum):
    NATIVE = "NATIVE"
    PROMPTED = "PROMPTED"
    EXTERNAL_ADAPTER = "EXTERNAL_ADAPTER"
    LEGACY_DESCRIPTOR = "LEGACY_DESCRIPTOR"


class SkillStatus(StrEnum):
    PASS = "PASS"
    PARTIAL = "PARTIAL"
    BLOCKED = "BLOCKED"
    FAILED = "FAILED"


class TruthStatus(StrEnum):
    PASS = "PASS"
    UNKNOWN = "UNKNOWN"
    FAIL = "FAIL"


class SessionMode(StrEnum):
    CONVERSATION = "CONVERSATION"
    IDEATION = "IDEATION"
    ARCHITECTURE = "ARCHITECTURE"
    MISSION = "MISSION"
    BUILD = "BUILD"
    DEBUG = "DEBUG"
    AUDIT = "AUDIT"
    EXECUTE = "EXECUTE"
    EMERGENCY = "EMERGENCY"


class MessageClassification(StrEnum):
    MISSION_INPUT = "MISSION_INPUT"
    MISSION_CORRECTION = "MISSION_CORRECTION"
    NEW_PRIORITY = "NEW_PRIORITY"
    SIDE_IDEA = "SIDE_IDEA"
    GARAGE_ITEM = "GARAGE_ITEM"
    STOP_COMMAND = "STOP_COMMAND"
    SESSION_CLOSE = "SESSION_CLOSE"
    CONVERSATION = "CONVERSATION"


class MissionState(StrEnum):
    PLANNED = "PLANNED"
    PAUSED = "PAUSED"
    RESOLVING = "RESOLVING"
    READY = "READY"
    RUNNING_SKILL = "RUNNING_SKILL"
    VERIFYING = "VERIFYING"
    TRANSITIONING = "TRANSITIONING"
    WAITING_FOR_USER = "WAITING_FOR_USER"
    WAITING_FOR_APPROVAL = "WAITING_FOR_APPROVAL"
    HOST_ACTION_REQUIRED = "HOST_ACTION_REQUIRED"
    RESUMING = "RESUMING"
    ROLLING_BACK = "ROLLING_BACK"
    BLOCKED = "BLOCKED"
    FAILED = "FAILED"
    COMPLETED = "COMPLETED"


class TransitionType(StrEnum):
    PAUSE = "PAUSE"
    NEXT_SKILL = "NEXT_SKILL"
    ASK_USER = "ASK_USER"
    REQUIRE_APPROVAL = "REQUIRE_APPROVAL"
    HOST_ACTION_REQUIRED = "HOST_ACTION_REQUIRED"
    DEBUG = "DEBUG"
    ROLLBACK = "ROLLBACK"
    RETRY = "RETRY"
    REPLAN = "REPLAN"
    COMPLETE = "COMPLETE"
    ABORT = "ABORT"


class RoutingAction(StrEnum):
    INVOKE = "INVOKE"
    ASK_USER = "ASK_USER"
    ABSTAIN = "ABSTAIN"


class EvidenceAuthority(StrEnum):
    CLAIMED = "CLAIMED"
    ARTIFACT_PRESENT = "ARTIFACT_PRESENT"
    MECHANICALLY_VERIFIED = "MECHANICALLY_VERIFIED"
    INDEPENDENTLY_VERIFIED = "INDEPENDENTLY_VERIFIED"


class TriggerRule(StrictModel):
    id: str = Field(min_length=2, max_length=100)
    phrases: list[str] = Field(default_factory=list)
    all_terms: list[str] = Field(default_factory=list)
    any_terms: list[str] = Field(default_factory=list)
    requested_operations: list[str] = Field(default_factory=list)
    environments: list[str] = Field(default_factory=list)
    weight: float = Field(default=1.0, gt=0, le=20)

    @model_validator(mode="after")
    def has_matcher(self) -> TriggerRule:
        if not any((self.phrases, self.all_terms, self.any_terms, self.requested_operations)):
            raise ValueError("trigger musi zawierać matcher")
        return self


class Prerequisite(StrictModel):
    context_path: str = Field(pattern=r"^[a-z][a-z0-9_.]*$")
    operator: Literal["exists", "non_empty", "equals"] = "non_empty"
    value: JsonValue = None
    reason: str = Field(min_length=3)


class TypedField(StrictModel):
    name: str = Field(pattern=r"^[a-z][a-z0-9_]*$")
    type: Literal["string", "integer", "number", "boolean", "object", "array"]
    required: bool = True
    description: str = Field(min_length=3)


class PrecedenceRule(StrictModel):
    relation: Literal["before", "after"]
    target_skill: str

    @field_validator("target_skill")
    @classmethod
    def valid_target(cls, value: str) -> str:
        if not WZOR_ID.fullmatch(value):
            raise ValueError("niepoprawne ID celu precedence")
        return value


class AssertionRule(StrictModel):
    id: str = Field(min_length=2, max_length=100)
    description: str = Field(min_length=3)
    context_path: str | None = Field(default=None, pattern=r"^[a-z][a-z0-9_.]*$")


class FailureMode(StrictModel):
    code: str = Field(pattern=r"^[A-Z][A-Z0-9_]*$")
    description: str = Field(min_length=3)
    transition: TransitionType
    recoverable: bool


class EvidenceRequirement(StrictModel):
    check_id: str = Field(min_length=3, max_length=120)
    exact_assertion: str = Field(min_length=3)
    minimum_authority: EvidenceAuthority = EvidenceAuthority.MECHANICALLY_VERIFIED
    required_outputs: list[str] = Field(default_factory=list)
    required_fields: list[str] = Field(default_factory=list)
    # Registered check_ids are always eligible for submission/verification;
    # this only controls whether every PASS from this skill must produce
    # them. False marks a conditionally-relevant check (e.g. a host-action
    # postcondition that only exists on the implementation path) without
    # breaking the skill's other, unconditional PASS path.
    required_for_pass: bool = True


class CompletionCriterion(StrictModel):
    check_id: str = Field(min_length=3, max_length=120)
    exact_assertion: str = Field(min_length=3)
    minimum_authority: EvidenceAuthority = EvidenceAuthority.MECHANICALLY_VERIFIED


class SkillContractV2(StrictModel):
    schema_version: Literal["2.0"]
    skill_id: str
    version: str
    contract_hash: str = "AUTO"
    execution_mode: ExecutionMode
    capabilities: list[str] = Field(min_length=1)
    positive_triggers: list[TriggerRule] = Field(min_length=1)
    negative_triggers: list[TriggerRule] = Field(default_factory=list)
    prerequisites: list[Prerequisite] = Field(default_factory=list)
    required_context: list[str] = Field(default_factory=list)
    inputs: list[TypedField] = Field(default_factory=list)
    outputs: list[TypedField] = Field(min_length=1)
    allowed_tools: list[str] = Field(default_factory=list)
    permission: Permission
    dependencies: list[str] = Field(default_factory=list)
    conflicts: list[str] = Field(default_factory=list)
    precedence: list[PrecedenceRule] = Field(default_factory=list)
    required_companion_skills: list[str] = Field(default_factory=list)
    optional_companion_skills: list[str] = Field(default_factory=list)
    invariants: list[AssertionRule] = Field(min_length=1)
    stop_conditions: list[AssertionRule] = Field(min_length=1)
    failure_modes: list[FailureMode] = Field(min_length=1)
    evidence_requirements: list[EvidenceRequirement] = Field(min_length=1)
    allowed_transitions: list[TransitionType] = Field(min_length=1)
    completion_criteria: list[CompletionCriterion] = Field(min_length=1)
    behavioral_eval_refs: list[str] = Field(default_factory=list)
    context_write_paths: list[str] = Field(default_factory=list)

    @field_validator("skill_id")
    @classmethod
    def valid_skill_id(cls, value: str) -> str:
        if not WZOR_ID.fullmatch(value):
            raise ValueError("niepoprawne ID skilla")
        return value

    @field_validator("version")
    @classmethod
    def valid_version(cls, value: str) -> str:
        if not WZOR_WERSJI.fullmatch(value):
            raise ValueError("wersja nie jest SemVer")
        return value

    @field_validator("contract_hash")
    @classmethod
    def valid_hash(cls, value: str) -> str:
        if value != "AUTO" and not WZOR_SHA256.fullmatch(value):
            raise ValueError("contract_hash musi być SHA-256 albo AUTO")
        return value

    @field_validator(
        "capabilities",
        "required_context",
        "allowed_tools",
        "dependencies",
        "conflicts",
        "required_companion_skills",
        "optional_companion_skills",
        "behavioral_eval_refs",
        "context_write_paths",
    )
    @classmethod
    def no_duplicates(cls, value: list[str]) -> list[str]:
        if len(value) != len(set(value)):
            raise ValueError("lista kontraktu nie może zawierać duplikatów")
        return value


class ArtifactRef(StrictModel):
    id: str = Field(default_factory=_id)
    uri: str = Field(min_length=3)
    sha256: str | None = None

    @field_validator("sha256")
    @classmethod
    def valid_sha(cls, value: str | None) -> str | None:
        if value is not None and not WZOR_SHA256.fullmatch(value):
            raise ValueError("artifact sha256 jest niepoprawny")
        return value


class Question(StrictModel):
    id: str = Field(default_factory=_id)
    text: str = Field(min_length=3)
    required_context_path: str | None = None


class Blocker(StrictModel):
    id: str = Field(default_factory=_id)
    reason: str = Field(min_length=3)
    source_skill: str | None = None


class ApprovalGrant(StrictModel):
    approval_id: str
    skill_id: str
    permission: Permission
    operation_hash: str
    verified_by_engine: bool = False
    actor_id: str | None = Field(default=None, min_length=1, max_length=128)


class HostActionStatus(StrEnum):
    """Host's own claim about how the requested action went. Provenance only --
    Runtime v2 independently verifies before this claim can raise evidence
    authority above CLAIMED."""

    SUCCEEDED = "SUCCEEDED"
    PARTIAL = "PARTIAL"
    FAILED = "FAILED"


class HostActionRequest(StrictModel):
    """The smallest explicit, deterministic contract for work OSA hands off to
    an external host agent (Claude Code, Codex, Hydra workers, ...). Bound to
    exactly one mission/attempt via action_id."""

    action_id: str = Field(default_factory=_id)
    mission_id: str
    skill_id: str
    operation: str = Field(min_length=1, max_length=120)
    repository: str = Field(min_length=1)
    expected_source_commit: str | None = None
    allowed_scope: list[str] = Field(default_factory=list)
    instructions: str = Field(min_length=3)
    constraints: list[str] = Field(default_factory=list)
    required_evidence: list[str] = Field(min_length=1)
    attempt: int = Field(default=1, ge=1)
    created_at: datetime = Field(default_factory=_now)


class HostActionResult(StrictModel):
    """What the host claims it did to satisfy a HostActionRequest. Every field
    here is CLAIMED provenance until Runtime v2 mechanically verifies it --
    see EvidenceVerifier / RuntimeV2.prepare_resume for the HOST_ACTION_RESULT
    resume path, which is the only place this claim can gain authority."""

    action_id: str
    mission_id: str
    status: HostActionStatus
    changed_files: list[str] = Field(default_factory=list)
    artifacts: list[ArtifactRef] = Field(default_factory=list)
    commands_run: list[str] = Field(default_factory=list)
    test_results: list[dict[str, JsonValue]] = Field(default_factory=list)
    stdout_ref: str | None = None
    stderr_ref: str | None = None
    source_commit_before: str | None = None
    source_commit_after: str | None = None
    host_identity: str = Field(min_length=1, max_length=160)
    host_metadata: dict[str, JsonValue] = Field(default_factory=dict)
    attempt: int = Field(default=1, ge=1)


class Budget(StrictModel):
    maximum_tokens: int = Field(default=100_000, ge=0)
    maximum_cost: float | None = Field(default=None, ge=0)


class TokenUsage(StrictModel):
    prompt_tokens: int = Field(default=0, ge=0)
    completion_tokens: int = Field(default=0, ge=0)
    total_tokens: int = Field(default=0, ge=0)

    @model_validator(mode="after")
    def total_matches(self) -> TokenUsage:
        expected = self.prompt_tokens + self.completion_tokens
        if self.total_tokens not in {0, expected}:
            raise ValueError("total_tokens nie zgadza się ze składowymi")
        if self.total_tokens == 0 and expected:
            self.total_tokens = expected
        return self


class MissionContext(StrictModel):
    mission_id: str = Field(default_factory=_id)
    goal: str = Field(min_length=3)
    original_intent: str = Field(min_length=3)
    operator_message: str | None = None
    active_mission: str | None = None
    primary_mode: SessionMode = SessionMode.CONVERSATION
    support_state: dict[str, JsonValue] = Field(default_factory=dict)
    garage_items: list[str] = Field(default_factory=list)
    constraints: list[str] = Field(default_factory=list)
    requirements: list[str] = Field(default_factory=list)
    decisions: list[str] = Field(default_factory=list)
    known_facts: dict[str, JsonValue] = Field(default_factory=dict)
    repository: str | None = None
    branch: str | None = None
    commit_sha: str | None = None
    current_skill: str | None = None
    previous_skill: str | None = None
    completed_skills: list[str] = Field(default_factory=list)
    failed_skills: list[str] = Field(default_factory=list)
    artifacts: list[ArtifactRef] = Field(default_factory=list)
    evidence_refs: list[str] = Field(default_factory=list)
    open_questions: list[Question] = Field(default_factory=list)
    blockers: list[Blocker] = Field(default_factory=list)
    permissions: dict[str, Permission] = Field(default_factory=dict)
    approvals: list[ApprovalGrant] = Field(default_factory=list)
    pending_host_action: HostActionRequest | None = None
    host_action_ledger: dict[str, HostActionResult] = Field(default_factory=dict)
    budget: Budget = Field(default_factory=Budget)
    token_usage: TokenUsage = Field(default_factory=TokenUsage)
    next_candidates: list[str] = Field(default_factory=list)
    trace_id: str = Field(default_factory=_id)
    execution_id: str = Field(default_factory=_id)

    @field_validator("commit_sha")
    @classmethod
    def valid_commit(cls, value: str | None) -> str | None:
        if value is not None and (len(value) < 7 or len(value) > 64):
            raise ValueError("commit_sha musi mieć od 7 do 64 znaków")
        return value

    @model_validator(mode="after")
    def initialise_active_mission(self) -> MissionContext:
        if self.active_mission is None:
            self.active_mission = self.goal
        return self


class MissionMemoryPatch(StrictModel):
    add_constraints: list[str] = Field(default_factory=list)
    add_requirements: list[str] = Field(default_factory=list)
    add_decisions: list[str] = Field(default_factory=list)
    merge_known_facts: dict[str, JsonValue] = Field(default_factory=dict)
    add_artifacts: list[ArtifactRef] = Field(default_factory=list)
    add_evidence_refs: list[str] = Field(default_factory=list)
    add_open_questions: list[Question] = Field(default_factory=list)
    add_blockers: list[Blocker] = Field(default_factory=list)
    resolve_questions: list[str] = Field(default_factory=list)
    resolve_blockers: list[str] = Field(default_factory=list)
    set_pending_host_action: HostActionRequest | None = None

    def changed_paths(self) -> set[str]:
        values = self.model_dump()
        return {key for key, value in values.items() if value}


class EvidenceSubmission(StrictModel):
    check_id: str = Field(min_length=3, max_length=120)
    exact_assertion: str = Field(min_length=3)
    artifact: str | None = None
    artifact_sha256: str | None = None
    command: str | None = None
    cwd: str | None = None
    exit_code: int | None = None
    stdout: str | None = None
    claimed_authority: EvidenceAuthority = EvidenceAuthority.CLAIMED

    @field_validator("artifact_sha256")
    @classmethod
    def valid_artifact_sha(cls, value: str | None) -> str | None:
        if value is not None and not WZOR_SHA256.fullmatch(value):
            raise ValueError("artifact_sha256 musi być SHA-256")
        return value


class VerifiedEvidence(StrictModel):
    evidence_id: str = Field(default_factory=_id)
    execution_id: str
    mission_id: str
    skill_id: str
    skill_version: str
    contract_hash: str
    commit_sha: str | None
    check_id: str
    exact_assertion: str
    artifact: str | None
    artifact_sha256: str | None
    command: str | None
    cwd: str | None
    exit_code: int | None
    executor_identity: str
    verifier_identity: str
    verification_method: str
    authority: EvidenceAuthority
    source_evidence_id: str | None = None
    verification_details: dict[str, JsonValue] = Field(default_factory=dict)
    created_at: datetime = Field(default_factory=_now)


class Risk(StrictModel):
    code: str = Field(min_length=2, max_length=100)
    description: str = Field(min_length=3)
    severity: Literal["LOW", "MEDIUM", "HIGH", "CRITICAL"]


class RollbackRequest(StrictModel):
    rollback_id: str = Field(default_factory=_id)
    idempotency_key: str = Field(default_factory=_id, min_length=8, max_length=128)
    rollback_type: str
    target: dict[str, JsonValue]
    reason: str = Field(min_length=3)
    expected_pre_state_sha256: str | None = None

    @field_validator("expected_pre_state_sha256")
    @classmethod
    def valid_pre_state_sha(cls, value: str | None) -> str | None:
        if value is not None and not WZOR_SHA256.fullmatch(value):
            raise ValueError("expected_pre_state_sha256 musi być SHA-256")
        return value


class RollbackExecutionReceipt(StrictModel):
    rollback_id: str = Field(min_length=3)
    idempotency_key: str = Field(min_length=8, max_length=128)
    target_identity: str = Field(min_length=3)
    pre_state: dict[str, JsonValue]
    operation: str = Field(min_length=3)
    post_state: dict[str, JsonValue]
    request_fingerprint: str
    execution_performed: bool
    postcondition_verified: bool
    executor_identity: str = Field(min_length=3)
    verifier_identity: str | None = Field(default=None, min_length=3)
    verification_method: str | None = Field(default=None, min_length=3)
    exact_assertion: str | None = Field(default=None, min_length=3)
    artifact: str | None = Field(default=None, min_length=3)
    artifact_sha256: str | None = None
    command: str | None = Field(default=None, min_length=1)
    cwd: str | None = Field(default=None, min_length=1)
    exit_code: int | None = None
    failure_reason: str | None = Field(default=None, min_length=3)
    partial_failure: bool = False
    replayed: bool = False

    @field_validator("artifact_sha256", "request_fingerprint")
    @classmethod
    def valid_artifact_sha(cls, value: str | None) -> str | None:
        if value is not None and not WZOR_SHA256.fullmatch(value):
            raise ValueError("rollback hash musi być SHA-256")
        return value

    @model_validator(mode="after")
    def verified_receipt_is_independent_and_complete(self) -> RollbackExecutionReceipt:
        if self.postcondition_verified and not self.execution_performed:
            raise ValueError("postcondition nie może być zweryfikowane bez wykonania operacji")
        if self.replayed and self.execution_performed:
            raise ValueError("replayed receipt nie może deklarować ponownego wykonania")
        if self.partial_failure and not self.execution_performed:
            raise ValueError("partial_failure wymaga rozpoczętej operacji")
        if self.execution_performed and not self.postcondition_verified and not self.partial_failure:
            raise ValueError("wykonany niezweryfikowany rollback musi oznaczyć partial_failure")
        if self.execution_performed and any(
            item is None for item in (self.command, self.cwd, self.exit_code)
        ):
            raise ValueError("wykonany rollback wymaga command, cwd i exit_code")
        if self.postcondition_verified:
            required = (
                self.verifier_identity,
                self.verification_method,
                self.exact_assertion,
                self.artifact,
                self.artifact_sha256,
            )
            if any(item is None for item in required):
                raise ValueError("zweryfikowany rollback wymaga pełnego evidence postcondition")
            if self.verifier_identity == self.executor_identity:
                raise ValueError("rollback verifier musi być niezależny od executora")
            if self.exit_code != 0:
                raise ValueError("zweryfikowany rollback wymaga exit_code=0")
        elif not self.failure_reason:
            raise ValueError("niezweryfikowany rollback wymaga failure_reason")
        return self


class ResumeInputKind(StrEnum):
    USER_RESPONSE = "USER_RESPONSE"
    APPROVAL = "APPROVAL"
    HOST_ACTION_RESULT = "HOST_ACTION_RESULT"


class UserResponseInput(StrictModel):
    actor_id: str = Field(min_length=1, max_length=128)
    answers: dict[str, JsonValue] = Field(min_length=1)


class MissionResumeCommand(StrictModel):
    kind: ResumeInputKind
    expected_mission_version: int = Field(ge=1)
    expected_execution_id: str = Field(min_length=8, max_length=64)
    idempotency_key: str = Field(min_length=8, max_length=128)
    user_response: UserResponseInput | None = None
    approval: ApprovalGrant | None = None
    host_action_result: HostActionResult | None = None

    @model_validator(mode="after")
    def exactly_one_bound_input(self) -> MissionResumeCommand:
        bound = {
            ResumeInputKind.USER_RESPONSE: self.user_response,
            ResumeInputKind.APPROVAL: self.approval,
            ResumeInputKind.HOST_ACTION_RESULT: self.host_action_result,
        }
        expected = bound[self.kind]
        others = [value for key, value in bound.items() if key != self.kind]
        if expected is None or any(value is not None for value in others):
            raise ValueError(f"{self.kind.value} wymaga wyłącznie swojego własnego pola wejściowego")
        return self


class TransitionIntent(StrictModel):
    kind: TransitionType
    reason: str = Field(min_length=3)
    preferred_capability: str | None = None
    candidate_destinations: list[str] = Field(default_factory=list)


class EvidencePromotionRequest(StrictModel):
    source_evidence_id: str = Field(min_length=3)
    verification_method: str = Field(min_length=3)


class SkillResult(StrictModel):
    status: SkillStatus
    outputs: dict[str, JsonValue] = Field(default_factory=dict)
    evidence: list[EvidenceSubmission] = Field(default_factory=list)
    evidence_promotions: list[EvidencePromotionRequest] = Field(default_factory=list)
    memory_patch: MissionMemoryPatch = Field(default_factory=MissionMemoryPatch)
    transition_intent: TransitionIntent
    risks: list[Risk] = Field(default_factory=list)
    rollback_request: RollbackRequest | None = None
    questions_for_user: list[Question] = Field(default_factory=list)
    token_usage: TokenUsage = Field(default_factory=TokenUsage)

    @model_validator(mode="after")
    def blocked_has_reason(self) -> SkillResult:
        if self.status == SkillStatus.BLOCKED and not (
            self.questions_for_user
            or self.memory_patch.add_blockers
            or self.transition_intent.kind
            in {TransitionType.REQUIRE_APPROVAL, TransitionType.HOST_ACTION_REQUIRED}
        ):
            raise ValueError("BLOCKED wymaga pytania, blockera, approval gate albo host action")
        return self


class TransitionContract(StrictModel):
    transition_id: str = Field(default_factory=_id)
    kind: TransitionType
    reason: str
    source_skill: str | None
    candidate_destinations: list[str] = Field(default_factory=list)
    selected_destination: str | None = None
    required_evidence: list[str] = Field(default_factory=list)
    permission_impact: Permission = Permission.GREEN
    created_at: datetime = Field(default_factory=_now)


class RankedCandidate(StrictModel):
    skill_id: str
    score: float
    confidence: float = Field(ge=0, le=1)
    matched_positive: list[str] = Field(default_factory=list)
    matched_negative: list[str] = Field(default_factory=list)
    capability_paths: list[str] = Field(default_factory=list)
    dependencies: list[str] = Field(default_factory=list)
    conflicts: list[str] = Field(default_factory=list)
    precedence: list[str] = Field(default_factory=list)
    effective_permission: Permission
    execution_mode: ExecutionMode


class ResolveResult(StrictModel):
    ranked_candidates: list[RankedCandidate]
    selected_starting_skills: list[str]
    capability_paths: list[str]
    dependencies: list[str]
    conflicts: list[str]
    precedence: list[str]
    effective_permission: Permission
    routing_action: RoutingAction
    abstain: bool
    reason: str
    routing_evidence: list[str] = Field(default_factory=list)


class GraphNode(StrictModel):
    skill_id: str
    dependencies: list[str] = Field(default_factory=list)
    permission: Permission
    evidence_gates: list[str] = Field(default_factory=list)
    completion_criteria: list[str] = Field(default_factory=list)


class SkillGraph(StrictModel):
    nodes: dict[str, GraphNode]
    edges: list[tuple[str, str]]
    topological_order: list[str]
    unresolved_prerequisites: list[str] = Field(default_factory=list)
    routing_budget: dict[str, JsonValue] = Field(default_factory=dict)


class ExecutionEvent(StrictModel):
    event_id: str = Field(default_factory=_id)
    mission_id: str
    execution_id: str
    sequence: int = Field(ge=1)
    event_type: str
    state: MissionState
    payload: dict[str, JsonValue] = Field(default_factory=dict)
    previous_hash: str
    event_hash: str
    created_at: datetime = Field(default_factory=_now)


class MissionRunResult(StrictModel):
    mission_version: int = Field(default=1, ge=1)
    state: MissionState
    context: MissionContext
    resolution: ResolveResult
    graph: SkillGraph | None
    transitions: list[TransitionContract]
    evidence: list[VerifiedEvidence]
    events: list[ExecutionEvent]
    completion_checks: dict[str, bool]
    truth_status: TruthStatus = TruthStatus.UNKNOWN
