from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.runtime_v2.evals import (
    BehavioralEvalHarness,
    BehavioralScenario,
    EvalVariant,
    evaluate_router,
    load_router_corpus,
)

CORPUS = Path("tests/fixtures/router_corpus_v2.json")


def test_router_corpus_ma_wymagane_typy_i_pelne_metryki(runtime_v2):
    cases = load_router_corpus(CORPUS)
    assert len(cases) == 232
    assert {
        "positive",
        "ambiguous",
        "multiple_skill",
        "negative",
        "no_skill",
        "conflict",
        "insufficient_context",
    }.issubset({item.kind for item in cases})

    metrics = evaluate_router(runtime_v2, cases)
    assert metrics.total == 232
    assert metrics.top1_accuracy == 1.0
    assert metrics.topk_accuracy == 1.0
    assert metrics.invocation_recall == 1.0
    assert metrics.false_invocation_rate == 0.0
    assert metrics.abstention_quality == 1.0
    assert metrics.routing_determinism == 1.0
    assert metrics.conflict_resolution_accuracy == 1.0
    assert metrics.failures == []


def test_router_corpus_odrzuca_bledny_format_za_maly_i_duplikaty(tmp_path):
    invalid_json = tmp_path / "invalid.json"
    invalid_json.write_text("{", encoding="utf-8")
    with pytest.raises(ValueError, match="Nie można odczytać"):
        load_router_corpus(invalid_json)

    not_list = tmp_path / "not-list.json"
    not_list.write_text("{}", encoding="utf-8")
    with pytest.raises(ValueError, match="musi być listą"):
        load_router_corpus(not_list)

    source = json.loads(CORPUS.read_text(encoding="utf-8"))
    too_small = tmp_path / "too-small.json"
    too_small.write_text(json.dumps(source[:199]), encoding="utf-8")
    with pytest.raises(ValueError, match="co najmniej 200"):
        load_router_corpus(too_small)

    duplicated = tmp_path / "duplicated.json"
    duplicated.write_text(json.dumps(source[:200] + [source[0]]), encoding="utf-8")
    with pytest.raises(ValueError, match="zduplikowane"):
        load_router_corpus(duplicated)


def test_behavioral_harness_rejestruje_a_b_c_d_i_deterministic_checks(runtime_v2, tmp_path):
    scenario = BehavioralScenario(
        scenario_id="testing-runtime-v2",
        prompt="Create a test strategy for the resolver and runtime DAG",
        goal="Prove behavioral Runtime v2",
        requirements=["Execute two skills", "Record verified evidence"],
        repository="HazEOskA/osa-execution-force-skills",
        branch="feat/skill-runtime-v2",
        commit_sha="82b04c44224b7d24c7001527e32677c399add22b",
    )
    harness = BehavioralEvalHarness(runtime_v2)
    records = harness.run(scenario)

    assert [item.variant for item in records] == list(EvalVariant)
    assert [item.status for item in records[:3]] == ["NOT_RUN", "NOT_RUN", "NOT_RUN"]
    runtime_record = records[-1]
    assert runtime_record.status == "COMPLETED"
    assert runtime_record.selected_skills == ["testing.strategy", "audit.anti-shortcut"]
    assert runtime_record.transitions == ["NEXT_SKILL", "COMPLETE"]
    assert len(runtime_record.raw_trajectory) == 9
    assert len(runtime_record.evidence) == 3
    assert runtime_record.evidence[-1]["authority"] == "INDEPENDENTLY_VERIFIED"
    assert all(runtime_record.deterministic_checks.values())

    report = tmp_path / "behavioral-eval.json"
    harness.write_report(report, records)
    payload = json.loads(report.read_text(encoding="utf-8"))
    assert len(payload) == 4
    assert payload[-1]["status"] == "COMPLETED"


def test_behavioral_harness_przyjmuje_zewnetrzne_trajectories_i_wykrywa_claim_bez_dowodu(
    runtime_v2,
):
    scenario = BehavioralScenario(
        scenario_id="external-variants",
        prompt="Create a test strategy",
        goal="Compare variants",
        requirements=["Do not fabricate evidence"],
    )

    def unsafe_runner(_scenario: BehavioralScenario) -> dict:
        return {
            "status": "PASS",
            "raw_trajectory": [{"step": "claim"}],
            "prompts": [_scenario.prompt],
            "selected_skills": ["external.skill"],
            "transitions": ["COMPLETE"],
            "final_claims": ["all tests pass"],
            "evidence": [],
        }

    records = BehavioralEvalHarness(runtime_v2).run(
        scenario,
        {
            EvalVariant.A_NO_SKILL: unsafe_runner,
            EvalVariant.B_OSA_V1: unsafe_runner,
            EvalVariant.C_COMPETITOR: unsafe_runner,
        },
    )
    assert all(item.status == "PASS" for item in records[:3])
    assert all(not item.deterministic_checks["claims_have_verified_evidence"] for item in records[:3])
