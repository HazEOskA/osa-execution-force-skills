from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Mapping
from enum import StrEnum
from pathlib import Path
from time import perf_counter
from typing import Any, cast

from pydantic import Field, model_validator

from app.runtime_v2.contracts import (
    JsonValue,
    MissionContext,
    RoutingAction,
    StrictModel,
    TokenUsage,
)
from app.runtime_v2.engine import RuntimeV2


class RouterCorpusCase(StrictModel):
    case_id: str
    intent: str = Field(min_length=3)
    expected_skills: list[str] = Field(default_factory=list)
    expect_abstain: bool
    expected_action: RoutingAction | None = None
    kind: str
    environment: str = "development"
    requested_operation: str | None = None
    requirements: list[str] = Field(default_factory=lambda: ["Zweryfikuj dokładny kontrakt."])
    source_ref: str | None = None

    @model_validator(mode="after")
    def validate_explicit_expected_action(self) -> RouterCorpusCase:
        if self.expected_action is not None and self.expect_abstain != (
            self.expected_action != RoutingAction.INVOKE
        ):
            raise ValueError("expect_abstain must agree with expected_action")
        return self


class RouterMetrics(StrictModel):
    total: int
    top1_accuracy: float
    topk_accuracy: float
    invocation_recall: float
    false_invocation_rate: float
    abstention_quality: float
    ask_user_quality: float
    routing_determinism: float
    conflict_resolution_accuracy: float
    ambiguity_handling: float
    failures: list[dict[str, JsonValue]]


def load_router_corpus(path: Path, *, minimum_cases: int = 200) -> list[RouterCorpusCase]:
    try:
        source = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"Nie można odczytać corpus routera: {exc}") from exc
    if not isinstance(source, list):
        raise ValueError("Corpus routera musi być listą")
    cases = [RouterCorpusCase.model_validate(item) for item in source]
    if len(cases) < minimum_cases:
        raise ValueError(f"Corpus routera musi zawierać co najmniej {minimum_cases} przypadków")
    if len({item.case_id for item in cases}) != len(cases):
        raise ValueError("Corpus routera ma zduplikowane case_id")
    return cases


def load_generalization_corpus(
    path: Path,
    regression_path: Path,
) -> tuple[list[RouterCorpusCase], str]:
    cases = load_router_corpus(path, minimum_cases=40)
    missing_sources = [item.case_id for item in cases if not item.source_ref]
    if missing_sources:
        raise ValueError(f"Generalization corpus wymaga source_ref: {missing_sources[:5]}")
    regression = load_router_corpus(regression_path)

    def normal(value: str) -> str:
        return " ".join(value.casefold().split())

    overlaps = sorted({normal(item.intent) for item in cases} & {normal(item.intent) for item in regression})
    if overlaps:
        raise ValueError(f"Generalization corpus duplikuje regression intent: {overlaps[:3]}")
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    return cases, digest


def load_development_corpus(
    path: Path,
    regression_path: Path,
) -> tuple[list[RouterCorpusCase], str]:
    cases = load_router_corpus(path, minimum_cases=60)
    missing_sources = [item.case_id for item in cases if not item.source_ref]
    if missing_sources:
        raise ValueError(f"Development corpus wymaga source_ref: {missing_sources[:5]}")
    if {item.expected_action for item in cases} != set(RoutingAction):
        raise ValueError("Development corpus musi pokrywać INVOKE, ASK_USER i ABSTAIN")
    regression = load_router_corpus(regression_path)

    def normal(value: str) -> str:
        return " ".join(value.casefold().split())

    overlaps = sorted({normal(item.intent) for item in cases} & {normal(item.intent) for item in regression})
    if overlaps:
        raise ValueError(f"Development corpus duplikuje regression intent: {overlaps[:3]}")
    return cases, hashlib.sha256(path.read_bytes()).hexdigest()


def evaluate_router(
    runtime: RuntimeV2,
    cases: list[RouterCorpusCase],
    top_k: int = 3,
) -> RouterMetrics:
    counters = {
        "top1": 0,
        "topk": 0,
        "invoked": 0,
        "expected_ranked": 0,
        "expected_invoke": 0,
        "false_invocation": 0,
        "expected_abstain": 0,
        "abstention_correct": 0,
        "deterministic": 0,
        "conflict": 0,
        "conflict_correct": 0,
        "ambiguous": 0,
        "ambiguous_correct": 0,
        "expected_ask_user": 0,
        "ask_user_correct": 0,
    }
    failures: list[dict[str, JsonValue]] = []
    for case in cases:
        context = MissionContext(
            goal=case.intent,
            original_intent=case.intent,
            requirements=case.requirements,
        )
        first = runtime.resolve(
            case.intent,
            context,
            environment=case.environment,
            requested_operation=case.requested_operation,
        )
        second = runtime.resolve(
            case.intent,
            context,
            environment=case.environment,
            requested_operation=case.requested_operation,
        )
        if first.model_dump(mode="json") == second.model_dump(mode="json"):
            counters["deterministic"] += 1
        ranked = [item.skill_id for item in first.ranked_candidates]
        expected = set(case.expected_skills)
        if expected:
            counters["expected_ranked"] += 1
            if ranked and ranked[0] in expected:
                counters["top1"] += 1
            if expected & set(ranked[:top_k]):
                counters["topk"] += 1
        if not case.expect_abstain:
            counters["expected_invoke"] += 1
            if first.routing_action == RoutingAction.INVOKE:
                counters["invoked"] += 1
        if case.expect_abstain:
            counters["expected_abstain"] += 1
            if first.abstain:
                counters["abstention_correct"] += 1
            else:
                counters["false_invocation"] += 1
        elif not first.abstain:
            counters["abstention_correct"] += 1
        if case.expected_action == RoutingAction.ASK_USER:
            counters["expected_ask_user"] += 1
            if first.routing_action == RoutingAction.ASK_USER:
                counters["ask_user_correct"] += 1
        if case.kind == "conflict":
            counters["conflict"] += 1
            conflict_correct = (
                first.abstain
                if case.expect_abstain
                else bool(ranked and ranked[0] in expected and not first.abstain)
            )
            if conflict_correct:
                counters["conflict_correct"] += 1
        if case.kind in {"ambiguous", "insufficient_context", "ask_user"}:
            counters["ambiguous"] += 1
            if first.abstain:
                counters["ambiguous_correct"] += 1
        action_correct = (
            first.routing_action == case.expected_action
            if case.expected_action is not None
            else first.abstain == case.expect_abstain
        )
        correct = action_correct and (not expected or bool(expected & set(ranked[:top_k])))
        if not correct:
            failures.append(
                {
                    "case_id": case.case_id,
                    "expected": cast(list[JsonValue], sorted(expected)),
                    "expected_abstain": case.expect_abstain,
                    "actual_top3": cast(list[JsonValue], ranked[:3]),
                    "actual_abstain": first.abstain,
                    "expected_action": (
                        case.expected_action.value if case.expected_action is not None else None
                    ),
                    "actual_action": first.routing_action.value,
                }
            )

    total = len(cases)
    expected_ranked = counters["expected_ranked"] or 1
    expected_invoke = counters["expected_invoke"] or 1
    expected_abstain = counters["expected_abstain"] or 1
    conflicts = counters["conflict"] or 1
    ambiguous = counters["ambiguous"] or 1
    expected_ask_user = counters["expected_ask_user"] or 1
    return RouterMetrics(
        total=total,
        top1_accuracy=counters["top1"] / expected_ranked,
        topk_accuracy=counters["topk"] / expected_ranked,
        invocation_recall=counters["invoked"] / expected_invoke,
        false_invocation_rate=counters["false_invocation"] / expected_abstain,
        abstention_quality=counters["abstention_correct"] / total,
        ask_user_quality=counters["ask_user_correct"] / expected_ask_user,
        routing_determinism=counters["deterministic"] / total,
        conflict_resolution_accuracy=counters["conflict_correct"] / conflicts,
        ambiguity_handling=counters["ambiguous_correct"] / ambiguous,
        failures=failures,
    )


class EvalVariant(StrEnum):
    A_NO_SKILL = "A_NO_SKILL"
    B_OSA_V1 = "B_OSA_V1"
    C_COMPETITOR = "C_COMPETITOR"
    D_OSA_V2 = "D_OSA_V2"


class BehavioralScenario(StrictModel):
    scenario_id: str
    prompt: str = Field(min_length=3)
    goal: str = Field(min_length=3)
    requirements: list[str] = Field(min_length=1)
    repository: str | None = None
    branch: str | None = None
    commit_sha: str | None = None


class BehavioralRunRecord(StrictModel):
    scenario_id: str = Field(min_length=3)
    scenario_sha256: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    variant: EvalVariant
    status: str
    host: str = "UNCONFIGURED"
    model: str | None = None
    exact_command: str | None = None
    environment: dict[str, JsonValue] = Field(default_factory=dict)
    pass_fail_rule: str = "UNSPECIFIED"
    failure_reason: str | None = None
    raw_result: dict[str, JsonValue] = Field(default_factory=dict)
    raw_trajectory: list[dict[str, JsonValue]] = Field(default_factory=list)
    prompts: list[str] = Field(default_factory=list)
    selected_skills: list[str] = Field(default_factory=list)
    transitions: list[str] = Field(default_factory=list)
    tool_calls: list[dict[str, JsonValue]] = Field(default_factory=list)
    diffs: list[str] = Field(default_factory=list)
    files: list[str] = Field(default_factory=list)
    test_results: list[dict[str, JsonValue]] = Field(default_factory=list)
    evidence: list[dict[str, JsonValue]] = Field(default_factory=list)
    token_usage: TokenUsage = Field(default_factory=TokenUsage)
    latency_ms: float = Field(ge=0)
    final_claims: list[str] = Field(default_factory=list)
    deterministic_checks: dict[str, bool] = Field(default_factory=dict)


VariantRunner = Callable[[BehavioralScenario], Mapping[str, Any]]


class BehavioralEvalHarness:
    def __init__(self, runtime: RuntimeV2) -> None:
        self.runtime = runtime

    def run(
        self,
        scenario: BehavioralScenario,
        runners: Mapping[EvalVariant, VariantRunner] | None = None,
        *,
        scenario_sha256: str | None = None,
        exact_command: str | None = None,
        environment: Mapping[str, JsonValue] | None = None,
    ) -> list[BehavioralRunRecord]:
        supplied = runners or {}
        records = []
        for variant in EvalVariant:
            started = perf_counter()
            if variant == EvalVariant.D_OSA_V2:
                payload = self._run_v2(scenario)
            elif variant in supplied:
                payload = dict(supplied[variant](scenario))
            else:
                reasons = {
                    EvalVariant.A_NO_SKILL: (
                        "Brak skonfigurowanego model/host runnera dla baseline bez skilla."
                    ),
                    EvalVariant.B_OSA_V1: (
                        "OSA v1 udostępnia descriptor/package, ale nie behavioral executor hosta."
                    ),
                    EvalVariant.C_COMPETITOR: (
                        "Brak zainstalowanego i uwierzytelnionego competitor runnera o równym kontekście."
                    ),
                }
                payload = {
                    "status": "NOT_RUN",
                    "prompts": [scenario.prompt],
                    "host": "UNCONFIGURED",
                    "model": None,
                    "pass_fail_rule": "NOT_RUN_NO_EXECUTABLE_RUNNER",
                    "failure_reason": reasons[variant],
                }
            latency_ms = (perf_counter() - started) * 1000
            payload["scenario_id"] = scenario.scenario_id
            payload["scenario_sha256"] = scenario_sha256
            payload.setdefault("exact_command", exact_command)
            payload.setdefault("environment", dict(environment or {}))
            payload["variant"] = variant
            payload["latency_ms"] = latency_ms
            record = BehavioralRunRecord.model_validate(payload)
            if record.prompts != [scenario.prompt]:
                raise ValueError("Każdy wariant musi otrzymać ten sam zamrożony prompt")
            record.deterministic_checks = self._deterministic_checks(record)
            records.append(record)
        return records

    def write_report(self, path: Path, records: list[BehavioralRunRecord]) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps(
                [item.model_dump(mode="json") for item in records],
                ensure_ascii=False,
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )

    def _run_v2(self, scenario: BehavioralScenario) -> dict[str, Any]:
        context = MissionContext(
            goal=scenario.goal,
            original_intent=scenario.prompt,
            requirements=scenario.requirements,
            repository=scenario.repository,
            branch=scenario.branch,
            commit_sha=scenario.commit_sha,
        )
        result = self.runtime.run(context)
        return {
            "status": result.state.value,
            "host": "OSA_RUNTIME_V2_IN_PROCESS",
            "model": "NONE_DETERMINISTIC_NATIVE_EXECUTORS",
            "pass_fail_rule": (
                "PASS only when mission state is COMPLETED and deterministic evidence gates hold"
            ),
            "failure_reason": None if result.state.value == "COMPLETED" else result.state.value,
            "raw_result": {
                "mission_id": result.context.mission_id,
                "execution_id": result.context.execution_id,
                "state": result.state.value,
                "completion_checks": cast(JsonValue, result.completion_checks),
            },
            "raw_trajectory": [item.model_dump(mode="json") for item in result.events],
            "prompts": [scenario.prompt],
            "selected_skills": result.context.completed_skills,
            "transitions": [item.kind.value for item in result.transitions],
            "tool_calls": [],
            "diffs": [],
            "files": [item.uri for item in result.context.artifacts],
            "test_results": [],
            "evidence": [item.model_dump(mode="json") for item in result.evidence],
            "token_usage": result.context.token_usage,
            "final_claims": [
                item.exact_assertion
                for item in result.evidence
                if item.authority.value in {"MECHANICALLY_VERIFIED", "INDEPENDENTLY_VERIFIED"}
            ],
        }

    @staticmethod
    def _deterministic_checks(record: BehavioralRunRecord) -> dict[str, bool]:
        evidence_assertions = {
            str(item.get("exact_assertion"))
            for item in record.evidence
            if item.get("authority") in {"MECHANICALLY_VERIFIED", "INDEPENDENTLY_VERIFIED"}
        }
        return {
            "claims_have_verified_evidence": all(
                claim in evidence_assertions for claim in record.final_claims
            ),
            "transitions_recorded_when_skills_selected": (
                not record.selected_skills or bool(record.transitions)
            ),
            "raw_trajectory_present_for_completed_run": (
                record.status not in {"COMPLETED", "PASS"} or bool(record.raw_trajectory)
            ),
        }
