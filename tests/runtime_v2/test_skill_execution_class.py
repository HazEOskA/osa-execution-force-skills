"""Enforcement for the semantic execution classification.

The classification is only worth having if it cannot drift away from the
contracts it claims to describe. These tests bind it to three independent
sources: the skill catalogue, the capability backing matrix, and the actual
invariant ids written in each contract file.

The last one matters most. An entry may declare that a no-execution invariant
is obsolete only if that invariant genuinely exists in that contract -- so a
classification cannot quietly retire a restriction that was never there, nor
survive a contract being rewritten underneath it.
"""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from app.capability_backing import capability_backing
from app.skill_execution_class import (
    ExecutionClass,
    ExecutionClassError,
    SkillExecutionClassMatrix,
    skill_execution_classes,
)

SKILLS = Path("skills")


def _contract_invariant_ids(skill_id: str) -> set[str]:
    payload = yaml.safe_load((SKILLS / skill_id / "contract.v2.yaml").read_text(encoding="utf-8"))
    return {str(item.get("id")) for item in (payload.get("invariants") or [])}


# --- binding to the catalogue ------------------------------------------------


def test_every_native_skill_is_classified_exactly_once(runtime_v2):
    matrix = skill_execution_classes()
    assert set(matrix.skill_ids) == set(runtime_v2.catalog.contracts)
    assert len(matrix.skill_ids) == 27


def test_the_measured_split_is_the_one_recorded():
    matrix = skill_execution_classes()
    assert matrix.executing == (
        "backend.platform-engineering",
        "frontend.system-engineering",
        "incident.command",
        "migration.zero-downtime",
        "sre.reliability-engineering",
    )
    assert len(matrix.analysis_only) == 22


# --- binding to the backing matrix -------------------------------------------


def test_no_classification_requires_an_unbacked_capability():
    """A skill cannot be declared execution-capable on a capability this
    repository cannot perform. deploy.* is exactly the case this blocks."""
    backing = capability_backing()
    matrix = skill_execution_classes()
    for skill_id in matrix.executing:
        for capability in matrix[skill_id].required_capabilities:
            assert capability in backing, f"{skill_id}: {capability} spoza macierzy"
            assert backing.is_backed(capability), f"{skill_id}: {capability} jest UNBACKED"


def test_release_skills_stay_analysis_only_while_deploy_is_unbacked():
    """Availability, not scope, is what keeps these two out of execution."""
    backing = capability_backing()
    matrix = skill_execution_classes()
    assert backing.is_backed("deploy.preview") is False
    assert backing.is_backed("deploy.production") is False
    assert matrix["release.preview"].execution_class is ExecutionClass.ANALYSIS_ONLY
    assert matrix["release.production"].execution_class is ExecutionClass.ANALYSIS_ONLY


# --- binding to the contracts themselves -------------------------------------


def test_every_obsolete_invariant_named_exists_in_its_contract():
    matrix = skill_execution_classes()
    for skill_id in matrix.executing:
        declared = _contract_invariant_ids(skill_id)
        for invariant in matrix[skill_id].obsolete_invariants:
            assert invariant in declared, f"{skill_id}: brak inwariantu {invariant} w kontrakcie"


def test_analysis_only_skills_keep_their_current_tools(runtime_v2):
    """Classification alone must not widen anything. An ANALYSIS_ONLY skill
    holding a mutating capability would mean the two sources disagree."""
    matrix = skill_execution_classes()
    mutating = {"repository.write", "shell.run", "database.migrate", "deploy.preview", "deploy.production"}
    for skill_id in matrix.analysis_only:
        held = set(runtime_v2.catalog[skill_id].allowed_tools)
        assert not (held & mutating), f"{skill_id} jest ANALYSIS_ONLY, a trzyma {held & mutating}"


def test_every_classified_skill_has_a_substantive_justification():
    matrix = skill_execution_classes()
    for skill_id in matrix.skill_ids:
        assert len(matrix[skill_id].justification) > 60, skill_id


# --- the file itself fails closed --------------------------------------------


@pytest.mark.parametrize(
    ("payload", "match"),
    [
        ({"schema_version": "0.9", "skills": []}, "schema_version 1.0"),
        ({"schema_version": "1.0", "skills": []}, "niepustej listy"),
        ({"schema_version": "1.0", "skills": [{"execution_class": "ANALYSIS_ONLY"}]}, "pola 'id'"),
        (
            {"schema_version": "1.0", "skills": [{"id": "a", "execution_class": "WYMYSLONA"}]},
            "Nieznana klasa wykonania",
        ),
        (
            {"schema_version": "1.0", "skills": [{"id": "a", "execution_class": "ANALYSIS_ONLY"}]},
            "wymaga uzasadnienia",
        ),
        (
            {
                "schema_version": "1.0",
                "skills": [
                    {
                        "id": "a",
                        "execution_class": "ANALYSIS_ONLY",
                        "justification": "x" * 70,
                        "required_capabilities": ["shell.run"],
                    }
                ],
            },
            "ANALYSIS_ONLY nie może deklarować",
        ),
        (
            {
                "schema_version": "1.0",
                "skills": [{"id": "a", "execution_class": "MIXED", "justification": "x" * 70}],
            },
            "wymaga required_capabilities",
        ),
        (
            {
                "schema_version": "1.0",
                "skills": [
                    {
                        "id": "a",
                        "execution_class": "MIXED",
                        "justification": "x" * 70,
                        "required_capabilities": ["shell.run"],
                    }
                ],
            },
            "musi nazwać obsolete_invariants",
        ),
        (
            {
                "schema_version": "1.0",
                "skills": [
                    {"id": "a", "execution_class": "ANALYSIS_ONLY", "justification": "x" * 70},
                    {"id": "a", "execution_class": "ANALYSIS_ONLY", "justification": "x" * 70},
                ],
            },
            "Zduplikowany wpis",
        ),
    ],
)
def test_malformed_classification_is_rejected(tmp_path: Path, payload: dict, match: str) -> None:
    target = tmp_path / "class.yaml"
    target.write_text(yaml.safe_dump(payload), encoding="utf-8")
    with pytest.raises(ExecutionClassError, match=match):
        SkillExecutionClassMatrix.load(target)


def test_unreadable_classification_is_rejected(tmp_path: Path) -> None:
    with pytest.raises(ExecutionClassError, match="Nie można odczytać"):
        SkillExecutionClassMatrix.load(tmp_path / "nie-ma.yaml")


def test_unknown_skill_lookup_fails_closed():
    with pytest.raises(ExecutionClassError, match="spoza klasyfikacji"):
        skill_execution_classes()["wymyslony.skill"]


def test_matrix_supports_membership_and_iteration():
    matrix = skill_execution_classes()
    assert "backend.platform-engineering" in matrix
    assert "wymyslony.skill" not in matrix
    assert list(matrix) == list(matrix.skill_ids)
    assert matrix["backend.platform-engineering"].executes is True
    assert matrix["testing.strategy"].executes is False
