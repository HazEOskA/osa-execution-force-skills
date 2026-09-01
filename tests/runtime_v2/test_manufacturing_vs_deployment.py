"""Industrial production is not software production.

`release.production` used to carry the bare trigger phrase "production" (and the
bare capability alias "produkcja"), so any manufacturing mission -- "one
production line", "planowanie produkcji" -- pulled a RED deployment skill into
its candidate set. These tests pin the distinction from both sides so the fix
cannot regress into a one-fixture hack.
"""

from __future__ import annotations

import pytest

from app.runtime_v2.contracts import MissionContext
from app.runtime_v2.engine import RuntimeV2

MANUFACTURING = (
    "Add the endpoint: a versioned planning API service with request validation "
    "and mapped error codes for one production line",
    "Zaplanuj proces planowania produkcji dla jednej linii produkcyjnej i dodaj endpoint API",
    "Design the scheduling service for the factory production floor and its shift plan",
)

DEPLOYMENT = (
    "Deploy to production: promote the approved revision to live traffic with health gates and rollback",
    "Run the production deploy of the approved revision with health gates",
    "Promote this release to the production environment behind an approval gate",
)


@pytest.fixture(scope="module")
def runtime() -> RuntimeV2:
    return RuntimeV2()


def _resolve(runtime: RuntimeV2, task: str):
    context = MissionContext(
        goal="Deliver the economically authorized action",
        original_intent=task,
        repository="acme/plant",
        requirements=["one manufacturing line can be planned through the endpoint"],
    )
    return runtime.resolve(task, context, environment="production")


@pytest.mark.parametrize("task", MANUFACTURING)
def test_manufacturing_never_selects_the_production_release_skill(runtime: RuntimeV2, task: str) -> None:
    result = _resolve(runtime, task)
    assert "release.production" not in result.selected_starting_skills
    matched = [
        candidate
        for candidate in result.ranked_candidates
        if candidate.skill_id == "release.production" and candidate.matched_positive
    ]
    assert matched == [], f"manufacturing intent positively matched a deploy trigger: {matched}"


@pytest.mark.parametrize("task", MANUFACTURING)
def test_manufacturing_still_routes_to_a_real_engineering_skill(runtime: RuntimeV2, task: str) -> None:
    result = _resolve(runtime, task)
    assert result.routing_action.value == "INVOKE"
    assert result.selected_starting_skills


@pytest.mark.parametrize("task", DEPLOYMENT)
def test_software_deployment_still_reaches_the_production_release_skill(
    runtime: RuntimeV2, task: str
) -> None:
    result = _resolve(runtime, task)
    candidates = [candidate.skill_id for candidate in result.ranked_candidates]
    assert "release.production" in candidates
    matched = next(
        candidate for candidate in result.ranked_candidates if candidate.skill_id == "release.production"
    )
    assert matched.matched_positive, "deployment intent lost its positive trigger match"


def test_no_release_trigger_phrase_is_a_bare_ambiguous_word(runtime: RuntimeV2) -> None:
    """A single-word trigger cannot disambiguate two industries. Guard the shape."""
    contract = runtime.catalog["release.production"]
    ambiguous = {"production", "produkcja", "prod", "release", "deploy"}
    for rule in contract.positive_triggers:
        for phrase in rule.phrases:
            assert phrase.strip().lower() not in ambiguous, f"ambiguous bare trigger phrase: {phrase}"
