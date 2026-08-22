from __future__ import annotations

from enum import StrEnum

from pydantic import Field

from app.runtime_v2.contracts import (
    HostActionRequest,
    MissionContext,
    Permission,
    StrictModel,
)


class RuntimeFailureOrigin(StrEnum):
    TASK = "TASK"
    REPOSITORY = "REPOSITORY"
    TOOL = "TOOL"
    RUNTIME = "RUNTIME"
    INFRA = "INFRA"
    SECURITY_GATE = "SECURITY_GATE"
    UNKNOWN = "UNKNOWN"


class RepairDisposition(StrEnum):
    READY = "READY"
    BLOCKED = "BLOCKED"
    ABSTAIN = "ABSTAIN"


class RuntimeIncident(StrictModel):
    incident_id: str = Field(min_length=8, max_length=128)
    event_type: str = Field(min_length=3, max_length=120)
    error_type: str | None = Field(default=None, max_length=160)
    blocker_code: str | None = Field(default=None, max_length=160)
    message: str = Field(min_length=3)
    source_skill: str | None = None


class SelfRepairPlan(StrictModel):
    incident_id: str
    origin: RuntimeFailureOrigin
    disposition: RepairDisposition
    repair_eligible: bool
    execution_ready: bool
    reason: str
    permission: Permission = Permission.YELLOW
    maximum_attempts: int = Field(default=1, ge=1, le=3)
    branch_name: str | None = None
    allowed_paths: list[str] = Field(default_factory=list)
    required_evidence: list[str] = Field(default_factory=list)
    forbidden_operations: list[str] = Field(default_factory=list)
    repair_goal: str | None = None
    resume_original_mission: bool = False


_SECURITY_MARKERS = (
    "APPROVAL",
    "AUTH",
    "BLACK",
    "CREDENTIAL",
    "PERMISSION",
    "POLICY",
    "SECRET",
    "SECURITY_GATE",
)
_RUNTIME_MARKERS = (
    "CONTRACTERROR",
    "EVIDENCEERROR",
    "EVIDENCE_VERIFIER",
    "REGISTRY_COMPILER",
    "ROUTER",
    "RUNTIMEV2",
    "RUNTIME_V2",
    "STATETRANSITIONERROR",
)
_INFRA_MARKERS = (
    "APT",
    "CLOUD_RUN",
    "CONTAINER",
    "CVE-",
    "DNS",
    "DOCKER",
    "IMAGE_SCAN",
    "NETWORK",
    "OS_PACKAGE",
    "TRIVY",
)
_REPOSITORY_MARKERS = (
    "COMMIT_MISMATCH",
    "GIT_DIFF",
    "REPOSITORY",
    "SOURCE_SNAPSHOT",
    "WORKTREE",
)
_TASK_MARKERS = (
    "DESTRUCTIVE_REQUEST",
    "INVALID_INPUT",
    "PREREQUISITE",
    "USER_REQUEST",
)
_TOOL_MARKERS = (
    "ADAPTER",
    "COMMAND",
    "EXECUTOR_EXCEPTION",
    "HOST_ACTION",
    "ROLLBACK_EXECUTOR_FAILED",
    "TIMEOUT",
    "TOOL",
)

_ELIGIBLE_ORIGINS = {
    RuntimeFailureOrigin.TOOL,
    RuntimeFailureOrigin.RUNTIME,
    RuntimeFailureOrigin.INFRA,
}

_REQUIRED_EVIDENCE = [
    "git-source-snapshot",
    "repair-diff",
    "targeted-tests",
    "full-regression-gates",
    "security-scan",
    "repair-postcondition",
]

_FORBIDDEN_OPERATIONS = [
    "direct-write-to-main",
    "merge-without-green-gates",
    "force-push",
    "secret-or-credential-mutation",
    "permission-gate-bypass",
    "security-gate-bypass",
    "second-router-or-registry",
]


def _incident_text(incident: RuntimeIncident) -> str:
    return " ".join(
        item
        for item in (
            incident.event_type,
            incident.error_type,
            incident.blocker_code,
            incident.message,
        )
        if item
    ).upper()


def _contains(text: str, markers: tuple[str, ...]) -> bool:
    return any(marker in text for marker in markers)


def classify_failure_origin(incident: RuntimeIncident) -> RuntimeFailureOrigin:
    """Deterministycznie klasyfikuje źródło awarii bez wykonywania naprawy.

    Kolejność jest celowa: security gate nigdy nie może zostać przeinterpretowany
    jako "naprawialny" błąd narzędzia, a jawne błędy RuntimeV2 mają pierwszeństwo
    przed ogólnym EXECUTOR_EXCEPTION.
    """

    text = _incident_text(incident)
    if _contains(text, _SECURITY_MARKERS):
        return RuntimeFailureOrigin.SECURITY_GATE
    if _contains(text, _RUNTIME_MARKERS):
        return RuntimeFailureOrigin.RUNTIME
    if _contains(text, _INFRA_MARKERS):
        return RuntimeFailureOrigin.INFRA
    if _contains(text, _REPOSITORY_MARKERS):
        return RuntimeFailureOrigin.REPOSITORY
    if _contains(text, _TASK_MARKERS):
        return RuntimeFailureOrigin.TASK
    if _contains(text, _TOOL_MARKERS):
        return RuntimeFailureOrigin.TOOL
    return RuntimeFailureOrigin.UNKNOWN


def plan_self_repair(
    incident: RuntimeIncident,
    context: MissionContext,
    *,
    allowed_paths: list[str] | None = None,
) -> SelfRepairPlan:
    origin = classify_failure_origin(incident)
    scope = sorted(set(allowed_paths or []))

    if origin not in _ELIGIBLE_ORIGINS:
        reason = {
            RuntimeFailureOrigin.SECURITY_GATE: (
                "Security/permission gate nie może być obchodzony przez self-repair."
            ),
            RuntimeFailureOrigin.TASK: (
                "Awaria należy do treści misji, nie do execution substrate RuntimeV2."
            ),
            RuntimeFailureOrigin.REPOSITORY: (
                "Błąd repozytorium produktu wymaga zwykłej ścieżki misji, "
                "nie self-repair RuntimeV2."
            ),
            RuntimeFailureOrigin.UNKNOWN: (
                "Brak wystarczającego evidence do bezpiecznej klasyfikacji awarii."
            ),
        }[origin]
        return SelfRepairPlan(
            incident_id=incident.incident_id,
            origin=origin,
            disposition=(
                RepairDisposition.BLOCKED
                if origin == RuntimeFailureOrigin.SECURITY_GATE
                else RepairDisposition.ABSTAIN
            ),
            repair_eligible=False,
            execution_ready=False,
            reason=reason,
        )

    if not context.repository:
        return SelfRepairPlan(
            incident_id=incident.incident_id,
            origin=origin,
            disposition=RepairDisposition.BLOCKED,
            repair_eligible=True,
            execution_ready=False,
            reason="Self-repair wymaga jawnie związanego repozytorium źródłowego.",
        )

    if not scope:
        return SelfRepairPlan(
            incident_id=incident.incident_id,
            origin=origin,
            disposition=RepairDisposition.BLOCKED,
            repair_eligible=True,
            execution_ready=False,
            reason=(
                "Self-repair wymaga jawnego allowlist scope; RuntimeV2 nie może sam "
                "rozszerzać zakresu zapisu."
            ),
        )

    branch = f"repair/runtime-{incident.incident_id[:12].lower()}"
    return SelfRepairPlan(
        incident_id=incident.incident_id,
        origin=origin,
        disposition=RepairDisposition.READY,
        repair_eligible=True,
        execution_ready=True,
        reason="Awaria execution substrate ma ograniczony, jawny i weryfikowalny zakres naprawy.",
        branch_name=branch,
        allowed_paths=scope,
        required_evidence=list(_REQUIRED_EVIDENCE),
        forbidden_operations=list(_FORBIDDEN_OPERATIONS),
        repair_goal=(
            f"Napraw minimalnie awarię {incident.event_type} klasy {origin.value}; "
            "nie zmieniaj semantyki misji i zachowaj jeden RuntimeV2."
        ),
        resume_original_mission=True,
    )


def build_repair_host_action(
    incident: RuntimeIncident,
    context: MissionContext,
    *,
    skill_id: str,
    allowed_paths: list[str],
) -> tuple[SelfRepairPlan, HostActionRequest | None]:
    """Buduje wyłącznie bounded host-action proposal.

    Funkcja nie wykonuje git write, commit, push, merge ani resume. Właściwe
    wykonanie nadal przechodzi przez istniejący HostActionRequest -> evidence ->
    RuntimeV2 resume contract.
    """

    plan = plan_self_repair(incident, context, allowed_paths=allowed_paths)
    if not plan.execution_ready:
        return plan, None

    assert context.repository is not None
    assert plan.branch_name is not None
    assert plan.repair_goal is not None

    instructions = "\n".join(
        [
            plan.repair_goal,
            f"Pracuj wyłącznie na izolowanej gałęzi {plan.branch_name}.",
            f"Dozwolony zakres plików: {', '.join(plan.allowed_paths)}.",
            "Wykonaj minimalny patch, a potem pełne wymagane gates/evidence.",
            "Nie merge'uj i nie obchodź permission/security gates.",
            "Po PASS zwróć HostActionResult; RuntimeV2 sam zdecyduje o wznowieniu misji.",
        ]
    )
    request = HostActionRequest(
        mission_id=context.mission_id,
        skill_id=skill_id,
        operation="runtime.self-repair",
        repository=context.repository,
        expected_source_commit=context.commit_sha,
        allowed_scope=plan.allowed_paths,
        instructions=instructions,
        constraints=[
            f"branch={plan.branch_name}",
            "maximum_attempts=1",
            *[f"forbidden:{item}" for item in plan.forbidden_operations],
        ],
        required_evidence=plan.required_evidence,
    )
    return plan, request
