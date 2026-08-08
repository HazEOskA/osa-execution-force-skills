from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from enum import StrEnum
from pathlib import Path
from time import perf_counter
from typing import Any, cast

from pydantic import Field

from app.runtime_v2.contracts import JsonValue, MissionContext, StrictModel, TokenUsage
from app.runtime_v2.engine import RuntimeV2


class RouterCorpusCase(StrictModel):
    case_id: str
    intent: str = Field(min_length=3)
    expected_skills: list[str] = Field(default_factory=list)
    expect_abstain: bool
    kind: str
    environment: str = "development"
    requested_operation: str | None = None
    requirements: list[str] = Field(default_factory=lambda: ["Zweryfikuj dokładny kontrakt."])


class RouterMetrics(StrictModel):
    total: int
    top1_accuracy: float
    topk_accuracy: float
    invocation_recall: float
    false_invocation_rate: float
    abstention_quality: float
    routing_determinism: float
    conflict_resolution_accuracy: float
    failures: list[dict[str, JsonValue]]


def load_router_corpus(path: Path) -> list[RouterCorpusCase]:
    try:
        source = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"Nie można odczytać corpus routera: {exc}") from exc
    if not isinstance(source, list):
        raise ValueError("Corpus routera musi być listą")
    cases = [RouterCorpusCase.model_validate(item) for item in source]
    if len(cases) < 200:
        raise ValueError("Corpus routera musi zawierać co najmniej 200 przypadków")
    if len({item.case_id for item in cases}) != len(cases):
        raise ValueError("Corpus routera ma zduplikowane case_id")
    return cases


def evaluate_router(
    runtime: RuntimeV2,
    cases: list[RouterCorpusCase],
    top_k: int = 3,
) -> RouterMetrics:
    counters = {
        "top1": 0,
        "topk": 0,
        "invoked": 0,
        "expected_invoke": 0,
        "false_invocation": 0,
        "expected_abstain": 0,
        "abstention_correct": 0,
        "deterministic": 0,
        "conflict": 0,
        "conflict_correct": 0,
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
            counters["expected_invoke"] += 1
            if not first.abstain:
                counters["invoked"] += 1
            if ranked and ranked[0] in expected:
                counters["top1"] += 1
            if expected & set(ranked[:top_k]):
                counters["topk"] += 1
        if case.expect_abstain:
            counters["expected_abstain"] += 1
            if first.abstain:
                counters["abstention_correct"] += 1
            else:
                counters["false_invocation"] += 1
        elif not first.abstain:
            counters["abstention_correct"] += 1
        if case.kind == "conflict":
            counters["conflict"] += 1
            if ranked and ranked[0] in expected and not first.abstain:
                counters["conflict_correct"] += 1
        correct = first.abstain == case.expect_abstain and (
            not expected or bool(expected & set(ranked[:top_k]))
        )
        if not correct:
            failures.append(
                {
                    "case_id": case.case_id,
                    "expected": cast(list[JsonValue], sorted(expected)),
                    "expected_abstain": case.expect_abstain,
                    "actual_top3": cast(list[JsonValue], ranked[:3]),
                    "actual_abstain": first.abstain,
                }
            )

    total = len(cases)
    expected_invoke = counters["expected_invoke"] or 1
    expected_abstain = counters["expected_abstain"] or 1
    conflicts = counters["conflict"] or 1
    return RouterMetrics(
        total=total,
        top1_accuracy=counters["top1"] / expected_invoke,
        topk_accuracy=counters["topk"] / expected_invoke,
        invocation_recall=counters["invoked"] / expected_invoke,
        false_invocation_rate=counters["false_invocation"] / expected_abstain,
        abstention_quality=counters["abstention_correct"] / total,
        routing_determinism=counters["deterministic"] / total,
        conflict_resolution_accuracy=counters["conflict_correct"] / conflicts,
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
    variant: EvalVariant
    status: str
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
                payload = {"status": "NOT_RUN", "prompts": [scenario.prompt]}
            latency_ms = (perf_counter() - started) * 1000
            payload["variant"] = variant
            payload["latency_ms"] = latency_ms
            record = BehavioralRunRecord.model_validate(payload)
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
