"""Corpus and harness validators for the router evaluation.

An eval corpus is only evidence if it cannot quietly disagree with itself.
These tests drive the refusals: a case whose expected action contradicts its
abstain flag, a corpus without provenance, a development corpus that does not
cover every routing action, and a generalization corpus that recycles intents
from the regression set (which would report memorisation as generalization).
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from app.runtime_v2.evals import (
    RouterCorpusCase,
    RoutingAction,
    load_development_corpus,
    load_generalization_corpus,
    load_router_corpus,
)

REGRESSION = Path("tests/fixtures/router_corpus_v2.json")
GENERALIZATION = Path("tests/fixtures/router_generalization_v2.json")
DEVELOPMENT = Path("tests/fixtures/router_development_v2.json")


def test_a_case_whose_action_contradicts_its_abstain_flag_is_refused():
    with pytest.raises(ValidationError, match="expect_abstain must agree"):
        RouterCorpusCase(
            case_id="contradiction",
            intent="Create a test strategy",
            expected_skills=["testing.strategy"],
            expect_abstain=True,
            expected_action=RoutingAction.INVOKE,
            kind="explicit",
        )


def test_a_consistent_case_is_accepted():
    case = RouterCorpusCase(
        case_id="consistent",
        intent="Create a test strategy",
        expected_skills=["testing.strategy"],
        expect_abstain=False,
        expected_action=RoutingAction.INVOKE,
        kind="explicit",
    )
    assert case.expected_action is RoutingAction.INVOKE


def _corpus(path: Path) -> list:
    return json.loads(path.read_text(encoding="utf-8"))


def _write(tmp_path: Path, payload: list, name: str = "corpus.json") -> Path:
    target = tmp_path / name
    target.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return target


def test_the_shipped_corpora_load(tmp_path: Path):
    generalization, digest = load_generalization_corpus(GENERALIZATION, REGRESSION)
    assert generalization and len(digest) == 64
    development, dev_digest = load_development_corpus(DEVELOPMENT, REGRESSION)
    assert development and len(dev_digest) == 64


def test_a_generalization_case_without_provenance_is_refused(tmp_path: Path):
    payload = _corpus(GENERALIZATION)
    payload[0].pop("source_ref", None)
    with pytest.raises(ValueError, match="Generalization corpus wymaga source_ref"):
        load_generalization_corpus(_write(tmp_path, payload), REGRESSION)


def test_a_generalization_corpus_that_recycles_regression_intents_is_refused(tmp_path: Path):
    payload = _corpus(GENERALIZATION)
    regression = load_router_corpus(REGRESSION)
    payload[0]["intent"] = regression[0].intent
    with pytest.raises(ValueError, match="duplikuje regression intent"):
        load_generalization_corpus(_write(tmp_path, payload), REGRESSION)


def test_a_development_case_without_provenance_is_refused(tmp_path: Path):
    payload = _corpus(DEVELOPMENT)
    payload[0].pop("source_ref", None)
    with pytest.raises(ValueError, match="Development corpus wymaga source_ref"):
        load_development_corpus(_write(tmp_path, payload), REGRESSION)


def test_a_development_corpus_that_misses_a_routing_action_is_refused(tmp_path: Path):
    payload = _corpus(DEVELOPMENT)
    for case in payload:
        if case.get("expected_action") == RoutingAction.ASK_USER.value:
            case["expected_action"] = RoutingAction.ABSTAIN.value
    with pytest.raises(ValueError, match="musi pokrywać INVOKE, ASK_USER i ABSTAIN"):
        load_development_corpus(_write(tmp_path, payload), REGRESSION)


def test_a_development_corpus_that_recycles_regression_intents_is_refused(tmp_path: Path):
    payload = _corpus(DEVELOPMENT)
    regression = load_router_corpus(REGRESSION)
    payload[0]["intent"] = regression[0].intent
    with pytest.raises(ValueError, match="duplikuje regression intent"):
        load_development_corpus(_write(tmp_path, payload), REGRESSION)
