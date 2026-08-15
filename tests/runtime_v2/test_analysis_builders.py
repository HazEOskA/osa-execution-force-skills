"""Builder-level tests for the analysis primitives and their edge paths.

The suite in test_bounded_analysis_skills.py drives the skills through the
engine. This one goes straight at the builders, where the fail-closed branches
and the finding-detection rules live -- the places where a wrong answer would be
a *plausible* wrong answer rather than a crash.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from app.runtime_v2.analysis import (
    AnalysisError,
    build_data_architecture_analysis,
    build_execution_trace_analysis,
    build_incident_analysis,
    build_migration_safety_analysis,
    build_mission_command_analysis,
    build_model_routing_analysis,
    build_orchestration_analysis,
    build_preview_release_analysis,
    build_prompt_contract_analysis,
    build_security_posture_analysis,
    build_token_budget_analysis,
    git_read,
    git_source_snapshot,
)


def _git_repo(root: Path, branch: str = "builders") -> Path:
    root.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        ["git", "init", "--initial-branch", branch],
        cwd=root,
        check=True,
        capture_output=True,
        text=True,
    )
    return root


def _commit(root: Path, message: str = "fixture") -> None:
    subprocess.run(["git", "add", "-A"], cwd=root, check=True)
    subprocess.run(
        [
            "git",
            "-c",
            "user.name=OSA Tests",
            "-c",
            "user.email=osa-tests@example.invalid",
            "commit",
            "-m",
            message,
        ],
        cwd=root,
        check=True,
        capture_output=True,
        text=True,
    )


def _write(root: Path, relative: str, body: str) -> None:
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding="utf-8")


# --- primitives -------------------------------------------------------------


def test_git_read_raises_on_failure_and_can_allow_missing(tmp_path):
    root = _git_repo(tmp_path / "primitive")
    _write(root, "a.txt", "a\n")
    _commit(root)
    with pytest.raises(AnalysisError, match="Git command failed"):
        git_read(root, "rev-parse", "definitely-not-a-ref")
    assert git_read(root, "remote", "get-url", "origin", allow_missing=True) is None


def test_git_snapshot_rejects_a_non_directory(tmp_path):
    target = tmp_path / "file.txt"
    target.write_text("not a directory\n", encoding="utf-8")
    with pytest.raises(AnalysisError, match="not a directory"):
        git_source_snapshot(str(target))


def test_git_snapshot_rejects_a_directory_that_is_not_a_repository(tmp_path):
    plain = tmp_path / "plain"
    plain.mkdir()
    with pytest.raises(AnalysisError):
        git_source_snapshot(str(plain))


def test_unreadable_yaml_fails_closed(tmp_path):
    root = _git_repo(tmp_path / "bad-yaml")
    _write(root, "registry/skills.registry.yaml", "skills: [\n")
    _commit(root)
    with pytest.raises(AnalysisError, match="Niepoprawny YAML"):
        build_orchestration_analysis({"repository": str(root)})


def test_registry_entry_without_id_fails_closed(tmp_path):
    root = _git_repo(tmp_path / "no-id")
    _write(root, "registry/skills.registry.yaml", "version: 1\nskills:\n  - permission: GREEN\n")
    _commit(root)
    with pytest.raises(AnalysisError, match="wymaga pola 'id'"):
        build_orchestration_analysis({"repository": str(root)})


# --- data architecture ------------------------------------------------------


def _migration_repo(tmp_path: Path, files: dict[str, str]) -> Path:
    root = _git_repo(tmp_path / "migrations-fixture")
    _write(root, "alembic.ini", "[alembic]\n")
    for name, body in files.items():
        _write(root, f"migrations/versions/{name}", body)
    _commit(root)
    return root


def test_multiple_migration_roots_are_reported(tmp_path):
    root = _migration_repo(
        tmp_path,
        {
            "a.py": 'revision = "a"\ndown_revision = None\n\n\ndef upgrade():\n    pass\n',
            "b.py": 'revision = "b"\ndown_revision = None\n\n\ndef upgrade():\n    pass\n',
        },
    )
    analysis = build_data_architecture_analysis({"repository": str(root)})
    assert analysis["revision_roots"] == ["a", "b"]
    assert "migration-roots:2" in analysis["structural_findings"]


def test_duplicate_revision_ids_are_reported(tmp_path):
    root = _migration_repo(
        tmp_path,
        {
            "a.py": 'revision = "dup"\ndown_revision = None\n\n\ndef upgrade():\n    pass\n',
            "b.py": 'revision = "dup"\ndown_revision = "dup"\n\n\ndef upgrade():\n    pass\n',
        },
    )
    analysis = build_data_architecture_analysis({"repository": str(root)})
    assert analysis["duplicate_revisions"] == ["dup"]
    assert "duplicate-revisions" in analysis["structural_findings"]


def test_missing_alembic_config_is_reported(tmp_path):
    root = _git_repo(tmp_path / "no-alembic")
    _write(root, "migrations/versions/a.py", 'revision = "a"\ndown_revision = None\n')
    _commit(root)
    analysis = build_data_architecture_analysis({"repository": str(root)})
    assert analysis["alembic_config_present"] is False
    assert "alembic-config-missing" in analysis["structural_findings"]


def test_data_architecture_without_migrations_fails_closed(tmp_path):
    root = _git_repo(tmp_path / "no-migrations")
    _write(root, "README.md", "nothing\n")
    _commit(root)
    with pytest.raises(AnalysisError, match="Brak śledzonych migracji"):
        build_data_architecture_analysis({"repository": str(root)})


# --- migration safety -------------------------------------------------------


def test_add_column_with_server_default_is_recognised_as_mitigated(tmp_path):
    root = _migration_repo(
        tmp_path,
        {
            "a.py": (
                'revision = "a"\ndown_revision = None\n\n\n'
                'def upgrade():\n    op.add_column("t", sa.Column("c", server_default="0"))\n'
            )
        },
    )
    analysis = build_migration_safety_analysis({"repository": str(root)})
    hazard = next(item for item in analysis["migrations"][0]["hazards"] if item["pattern"] == "add column")
    assert hazard["mitigation_detected"] is True
    assert analysis["migrations_with_unmitigated_hazards"] == []


def test_alter_column_is_unmitigated(tmp_path):
    root = _migration_repo(
        tmp_path,
        {"a.py": 'revision = "a"\ndown_revision = None\n\n\ndef upgrade():\n    op.alter_column("t", "c")\n'},
    )
    analysis = build_migration_safety_analysis({"repository": str(root)})
    assert "alter column" in analysis["migrations"][0]["unmitigated_patterns"]
    assert analysis["migrations_with_unmitigated_hazards"]


def test_migration_safety_without_migrations_fails_closed(tmp_path):
    root = _git_repo(tmp_path / "no-migration-sources")
    _write(root, "README.md", "nothing\n")
    _commit(root)
    with pytest.raises(AnalysisError, match="Brak śledzonych migracji"):
        build_migration_safety_analysis({"repository": str(root)})


# --- security ----------------------------------------------------------------


def test_tracked_dotenv_is_reported_as_a_finding(tmp_path):
    root = _git_repo(tmp_path / "dotenv")
    _write(root, "app/security.py", "from hmac import compare_digest\n")
    _write(root, "app/main.py", "app = None\n")
    _write(root, ".env", "OSA_ACTIONS_API_KEY=real-secret\n")
    _commit(root)
    analysis = build_security_posture_analysis({"repository": str(root)})
    assert analysis["dotenv_tracked_in_git"] is True
    assert "committed-dotenv" in analysis["absent_controls"]


def test_security_requires_the_modules_it_inspects(tmp_path):
    root = _git_repo(tmp_path / "no-security-module")
    _write(root, "README.md", "nothing\n")
    _commit(root)
    with pytest.raises(AnalysisError, match="Brak app/security.py"):
        build_security_posture_analysis({"repository": str(root)})


def test_declared_secret_env_vars_are_read_from_the_example_file(tmp_path):
    root = _git_repo(tmp_path / "env-example")
    _write(root, "app/security.py", "x = 1\n")
    _write(root, "app/main.py", "y = 1\n")
    _write(root, ".env.example", "OSA_APPROVAL_SIGNING_SECRET=x\nOSA_ACTIONS_API_KEY=y\nOSA_PORT=1\n")
    _commit(root)
    analysis = build_security_posture_analysis({"repository": str(root)})
    assert analysis["declared_secret_env_vars"] == [
        "OSA_ACTIONS_API_KEY",
        "OSA_APPROVAL_SIGNING_SECRET",
    ]


# --- observability / mission command ----------------------------------------


def test_unresolved_blockers_and_questions_are_reported():
    analysis = build_execution_trace_analysis(
        {
            "completed_skills": ["testing.strategy"],
            "evidence_refs": ["testing.strategy.complete:abc"],
            "blockers": [{"id": "b-1", "reason": "x"}],
            "open_questions": [{"id": "q-1", "text": "y"}],
        }
    )
    assert analysis["open_blocker_ids"] == ["b-1"]
    assert analysis["open_question_ids"] == ["q-1"]
    assert "unresolved-blockers" in analysis["trace_findings"]
    assert "unresolved-questions" in analysis["trace_findings"]


def test_execution_trace_rejects_a_non_mapping_artifact():
    with pytest.raises(AnalysisError, match="Artefakt misji musi być mapą"):
        build_execution_trace_analysis(
            {"completed_skills": ["a"], "evidence_refs": ["a:1"], "artifacts": ["not-a-mapping"]}
        )


def test_execution_trace_links_artifacts_to_their_producer():
    analysis = build_execution_trace_analysis(
        {
            "completed_skills": ["testing.strategy"],
            "evidence_refs": ["testing.strategy.complete:abc"],
            "artifacts": [{"name": "plan.json", "sha256": "a" * 64, "produced_by": "testing.strategy"}],
        }
    )
    assert analysis["per_skill_provenance"][0]["artifacts"] == ["plan.json"]
    assert analysis["artifact_count"] == 1


@pytest.mark.parametrize(
    ("state", "posture"),
    [
        ({"blockers": [{"id": "b"}]}, "BLOCKED_PENDING_RESOLUTION"),
        ({"open_questions": [{"id": "q"}]}, "AWAITING_USER_INPUT"),
        ({"failed_skills": ["s"]}, "REMEDIATION_REQUIRED"),
        ({"completed_skills": ["s"]}, "PROGRESSING"),
        ({}, "NOT_STARTED"),
    ],
)
def test_mission_command_posture_rules(state, posture):
    analysis = build_mission_command_analysis({"goal": "ship the thing", **state})
    assert analysis["coordination_posture"] == posture


def test_mission_command_requires_a_goal():
    with pytest.raises(AnalysisError, match="Brak celu misji"):
        build_mission_command_analysis({"goal": "   "})


# --- token budget ------------------------------------------------------------


def test_absent_usage_fields_default_to_zero():
    analysis = build_token_budget_analysis({"budget": {"maximum_tokens": 10}, "token_usage": {}})
    assert analysis["prompt_tokens"] == 0
    assert analysis["computed_total_tokens"] == 0
    assert analysis["token_utilisation_ppm"] == 0


def test_no_enforceable_budget_is_itself_a_violation():
    analysis = build_token_budget_analysis(
        {"budget": {"maximum_tokens": 0, "maximum_cost": None}, "token_usage": {"prompt_tokens": 5}}
    )
    assert "no-enforceable-token-budget" in analysis["budget_violations"]
    assert analysis["token_remaining"] is None


def test_non_numeric_cost_budget_fails_closed():
    with pytest.raises(AnalysisError, match="maximum_cost musi być liczbą"):
        build_token_budget_analysis(
            {"budget": {"maximum_tokens": 10, "maximum_cost": "cheap"}, "token_usage": {}}
        )


def test_boolean_is_not_accepted_as_an_integer():
    """bool is an int subclass in Python; accepting it would corrupt arithmetic."""
    with pytest.raises(AnalysisError, match="liczbą całkowitą"):
        build_token_budget_analysis({"budget": {"maximum_tokens": True}, "token_usage": {"prompt_tokens": 1}})


# --- model routing -----------------------------------------------------------


def test_model_catalogue_entry_without_id_fails_closed():
    with pytest.raises(AnalysisError, match="wymaga pola 'id'"):
        build_model_routing_analysis(
            {"known_facts": {"model.catalogue": [{"capabilities": ["json"]}]}, "requirements": []}
        )


def test_no_eligible_model_is_reported_as_a_finding():
    analysis = build_model_routing_analysis(
        {
            "known_facts": {"model.catalogue": [{"id": "m", "capabilities": ["json"]}]},
            "requirements": ["needs vision"],
        }
    )
    assert analysis["eligible_models"] == []
    assert "no-model-satisfies-required-capabilities" in analysis["routing_findings"]


def test_empty_model_catalogue_fails_closed():
    with pytest.raises(AnalysisError, match="Brak skonfigurowanego katalogu modeli"):
        build_model_routing_analysis({"known_facts": {"model.catalogue": []}, "requirements": []})


# --- prompt contract ---------------------------------------------------------


def test_optional_and_unspecified_obligations_are_classified():
    analysis = build_prompt_contract_analysis(
        {"requirements": ["the agent should retry when a call fails", "tokens exist"]}
    )
    obligations = [row["obligation"] for row in analysis["clauses"]]
    assert obligations == ["OPTIONAL", "UNSPECIFIED"]
    assert "unspecified-obligation" in analysis["contract_findings"]


def test_prohibited_obligation_is_detected():
    analysis = build_prompt_contract_analysis({"requirements": ["the agent must not log secrets"]})
    assert analysis["clauses"][0]["obligation"] == "PROHIBITED"


def test_prompt_contract_requires_clauses():
    with pytest.raises(AnalysisError, match="Brak wejściowych klauzul"):
        build_prompt_contract_analysis({"requirements": []})


# --- incident ----------------------------------------------------------------


def test_incident_signals_are_derived_from_the_text():
    analysis = build_incident_analysis(
        {"requirements": ["security breach exposed customer data; consider rollback"]}
    )
    assert analysis["severity"] == "SEV1"
    assert analysis["signals"]["mentions_security"] is True
    assert analysis["signals"]["mentions_customer_impact"] is True
    assert analysis["signals"]["mentions_rollback"] is True


def test_incident_requires_a_reported_symptom():
    with pytest.raises(AnalysisError, match="Brak opisu incydentu"):
        build_incident_analysis({"requirements": []})


# --- release -----------------------------------------------------------------


def test_release_requires_explicit_requirements(tmp_path):
    root = _git_repo(tmp_path / "release-no-reqs")
    _write(root, "Dockerfile", "FROM python:3.12\n")
    _commit(root)
    with pytest.raises(AnalysisError, match="Brak jawnych wymagań wydania"):
        build_preview_release_analysis({"repository": str(root), "requirements": []})


def test_release_readiness_gaps_are_named(tmp_path):
    root = _git_repo(tmp_path / "release-gaps")
    _write(root, "README.md", "no ci, no docker, no migrations\n")
    _commit(root)
    analysis = build_preview_release_analysis({"repository": str(root), "requirements": ["assess readiness"]})
    assert sorted(analysis["readiness_gaps"]) == [
        "ci_workflow_present",
        "compose_definition_present",
        "dockerfile_present",
        "migrations_present",
    ]
    assert analysis["execution_status"] == "NOT_REQUESTED"
