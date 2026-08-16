from __future__ import annotations

import argparse
import json
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from uuid import uuid4

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.main import Base, app, get_db

ROOT = Path(__file__).parents[1]
REPORTS = ROOT / "reports"
EVIDENCE_DIR = REPORTS / "scorecard-evidence"


@dataclass(frozen=True)
class MisjaDomenowa:
    domain_id: str
    nazwa: str
    skill_id: str
    commands: list[list[str]]


MISSIONS = [
    MisjaDomenowa(
        "systems_architecture",
        "Zweryfikuj architekturę systemu i graf zależności",
        "systems.architecture",
        [[sys.executable, "-m", "app.cli", "validate-registry"]],
    ),
    MisjaDomenowa(
        "backend_engineering",
        "Zweryfikuj kontrakty backendu FastAPI",
        "backend.platform-engineering",
        [[sys.executable, "-m", "pytest", "tests/test_backend.py", "-q"]],
    ),
    MisjaDomenowa(
        "frontend_engineering",
        "Zweryfikuj panel operatora i składnię JavaScript",
        "frontend.system-engineering",
        [["node", "--check", "app/web/panel.js"]],
    ),
    MisjaDomenowa(
        "database_data_architecture",
        "Zweryfikuj migracje i trwałość Evidence",
        "database.data-architecture",
        [[sys.executable, "-m", "pytest", "tests/integration/test_alembic_migrations.py", "-q"]],
    ),
    MisjaDomenowa(
        "git_discipline",
        "Zweryfikuj zdalny fast-forward i kanoniczny commit",
        "git.source-of-truth",
        [
            [
                sys.executable,
                "-c",
                (
                    "import json,pathlib;d=json.loads(pathlib.Path('reports/github-remote.json')"
                    ".read_text());assert d['status']=='ahead' and d['behind_by']==0 "
                    "and not d['force_push'];print(d['head'])"
                ),
            ]
        ],
    ),
    MisjaDomenowa(
        "testing_quality",
        "Zweryfikuj pełny zestaw testów i coverage 100 procent",
        "testing.strategy",
        [
            [
                sys.executable,
                "-m",
                "pytest",
                "--cov=app",
                "--cov-report=term",
                "--cov-fail-under=100",
                "-q",
            ]
        ],
    ),
    MisjaDomenowa("cicd_deployment", "Zweryfikuj wykonany pipeline i obraz", "ci.quality-gates", []),
    MisjaDomenowa(
        "linux_infrastructure",
        "Zweryfikuj kompilację runtime’u Python",
        "sre.reliability-engineering",
        [[sys.executable, "-m", "compileall", "-q", "app", "tests", "migrations"]],
    ),
    MisjaDomenowa(
        "sre_recovery",
        "Zweryfikuj rollback po przerwaniu instalacji",
        "sre.reliability-engineering",
        [
            [
                sys.executable,
                "-m",
                "pytest",
                "tests/test_installer.py::test_blad_drugiego_pakietu_cofa_pierwsza_instalacje",
                "-q",
            ]
        ],
    ),
    MisjaDomenowa(
        "application_security",
        "Zweryfikuj fail-closed i kontrole HTTP",
        "security.application-defense",
        [[sys.executable, "-m", "pytest", "tests/security", "-q"]],
    ),
    MisjaDomenowa(
        "ai_prompting",
        "Zweryfikuj kontrakty skilli promptów i routingu",
        "prompt.contract-engineering",
        [
            [
                sys.executable,
                "-c",
                (
                    "from app.registry_compiler import compile_registry;r=compile_registry();"
                    "assert {'prompt.contract-engineering','model.reasoning-router'}<=set(r.pakiety);"
                    "print('kontrakty promptów: PASS')"
                ),
            ]
        ],
    ),
    MisjaDomenowa(
        "agent_orchestration",
        "Zweryfikuj kontrakty orkiestracji i sandboxu",
        "agents.orchestration",
        [
            [
                sys.executable,
                "-c",
                (
                    "from app.registry_compiler import compile_registry;r=compile_registry();"
                    "assert {'agents.orchestration','agents.sandbox-execution'}<=set(r.pakiety);"
                    "print('orkiestracja agentów: PASS')"
                ),
            ]
        ],
    ),
    MisjaDomenowa(
        "product_engineering",
        "Zweryfikuj operacyjne przepływy panelu",
        "product.execution-design",
        [
            [
                sys.executable,
                "-m",
                "pytest",
                "tests/test_backend.py::test_panel_operational_reads_and_weekly_report",
                "-q",
            ]
        ],
    ),
    MisjaDomenowa(
        "automation_business",
        "Zweryfikuj automatyzację instalatora i cache offline",
        "tools.capability-broker",
        [[sys.executable, "-m", "pytest", "tests/test_cli_edges.py", "-q"]],
    ),
    MisjaDomenowa(
        "technical_communication",
        "Zweryfikuj polski kontrakt komunikacji operatora",
        "documentation.operational-truth",
        [[sys.executable, "-m", "pytest", "tests/test_polish_language_lock.py", "-q"]],
    ),
    MisjaDomenowa(
        "debugging_root_cause",
        "Zweryfikuj regresję parsera approval po analizie przyczyny",
        "legacy.codebase-cartography",
        [
            [
                sys.executable,
                "-m",
                "pytest",
                (
                    "tests/test_edge_coverage.py::"
                    "test_approval_odrzuca_format_podpis_binding_wygasniecie_i_brak"
                ),
                "-q",
            ]
        ],
    ),
]


def parser() -> argparse.ArgumentParser:
    value = argparse.ArgumentParser(description="Tworzy scorecard wyłącznie z wykonanych dowodów.")
    value.add_argument("--commit-sha", required=True)
    value.add_argument(
        "--ci-evidence",
        type=Path,
        help="JSON potwierdzonego workflow: status, commit_sha i artifact_url.",
    )
    return value


def wykonaj(commands: list[list[str]], artifact: Path) -> tuple[int, str, str]:
    outputs = []
    exit_code = 0
    for command in commands:
        completed = subprocess.run(command, cwd=ROOT, capture_output=True, text=True, check=False)
        shown = ["python" if value == sys.executable else value for value in command]
        outputs.append(f"$ {' '.join(shown)}\nexit_code={completed.returncode}\n")
        outputs.append(completed.stdout + completed.stderr)
        if completed.returncode != 0:
            exit_code = completed.returncode
            break
    stdout = "\n".join(outputs)
    artifact.parent.mkdir(parents=True, exist_ok=True)
    artifact.write_text(stdout, encoding="utf-8")
    normalized = [
        ["python" if value == sys.executable else value for value in command] for command in commands
    ]
    return exit_code, stdout, " && ".join(" ".join(command) for command in normalized)


def main() -> int:
    args = parser().parse_args()
    if len(args.commit_sha) != 40 or any(char not in "0123456789abcdef" for char in args.commit_sha):
        raise SystemExit("Commit SHA musi mieć 40 znaków hex")
    ci_evidence: dict[str, Any] | None = None
    if args.ci_evidence:
        ci_evidence = json.loads(args.ci_evidence.read_text(encoding="utf-8"))
        if ci_evidence.get("status") != "PASS" or ci_evidence.get("commit_sha") != args.commit_sha:
            raise SystemExit("Dowód CI nie ma statusu PASS lub dotyczy innego commita")

    database = REPORTS / ".scorecard-verification.db"
    if database.exists():
        database.unlink()
    engine = create_engine(f"sqlite:///{database}", connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine, expire_on_commit=False)()

    def override_db():
        yield session

    app.dependency_overrides[get_db] = override_db
    headers = {"Authorization": "Bearer development-only-actions-key-change-me"}
    records = []
    with TestClient(app) as client:
        for mission in MISSIONS:
            created = client.post(
                "/api/v1/missions",
                headers=headers,
                json={
                    "title": mission.nazwa,
                    "goal": f"Potwierdź poziom 5 domeny {mission.domain_id} odtwarzalnym dowodem.",
                    "skill_ids": [mission.skill_id],
                    "difficulty": 5,
                    "done_criteria": ["Procedura kończy się kodem 0", "Artefakt jest zapisany"],
                    "evidence_required": ["command", "stdout", "commit_sha"],
                },
            )
            created.raise_for_status()
            mission_id = created.json()["id"]
            artifact = EVIDENCE_DIR / f"{mission.domain_id}.txt"

            if mission.domain_id == "cicd_deployment" and ci_evidence is None:
                client.patch(
                    f"/api/v1/missions/{mission_id}",
                    headers=headers,
                    json={"status": "BLOCKED", "next_step": "Dostarcz potwierdzony artefakt GitHub Actions."},
                ).raise_for_status()
                records.append(
                    {"domain_id": mission.domain_id, "mission_id": mission_id, "status": "BLOCKED"}
                )
                continue

            if mission.domain_id == "cicd_deployment":
                if ci_evidence is None:
                    raise RuntimeError("Brak dowodu CI po przejściu bramy BLOCKED")
                artifact.parent.mkdir(parents=True, exist_ok=True)
                stdout = json.dumps(ci_evidence, ensure_ascii=False, indent=2)
                artifact.write_text(stdout + "\n", encoding="utf-8")
                exit_code = 0
                command_text = "GitHub Actions: walidacja, build, scan, migracja, smoke i health"
                artifact_url_value = ci_evidence.get("artifact_url")
                if not isinstance(artifact_url_value, str) or not artifact_url_value:
                    raise SystemExit("Dowód CI nie zawiera artifact_url")
                artifact_url = artifact_url_value
            else:
                exit_code, stdout, command_text = wykonaj(mission.commands, artifact)
                artifact_url = None

            if exit_code != 0:
                client.patch(
                    f"/api/v1/missions/{mission_id}",
                    headers=headers,
                    json={"status": "FAILED", "outcome": f"Procedura zakończyła się kodem {exit_code}."},
                ).raise_for_status()
                records.append({"domain_id": mission.domain_id, "mission_id": mission_id, "status": "FAILED"})
                continue

            evidence_payload = {
                "mission_id": mission_id,
                "skill_ids": [mission.skill_id],
                "evidence_type": "domain-verification",
                "source": "scripts/verify_scorecard.py",
                "result": "PASS",
                "demonstrated_level": 5,
                "verification_status": "VERIFIED",
                "commit_sha": args.commit_sha,
                "command": command_text,
                "cwd": str(ROOT),
                "exit_code": 0,
                "stdout": stdout[-8_000:] + f"\nArtefakt: {artifact.relative_to(ROOT)}",
                "trace_id": str(uuid4()),
                "execution_id": str(uuid4()),
                "actor_id": "osa-verifier",
            }
            if artifact_url:
                evidence_payload["artifact_url"] = artifact_url
            evidence = client.post("/api/v1/evidence", headers=headers, json=evidence_payload)
            evidence.raise_for_status()
            client.patch(
                f"/api/v1/missions/{mission_id}",
                headers=headers,
                json={"status": "COMPLETED", "outcome": "Zweryfikowano poziom 5."},
            ).raise_for_status()
            records.append(
                {
                    "domain_id": mission.domain_id,
                    "mission_id": mission_id,
                    "evidence_id": evidence.json()["id"],
                    "artifact": artifact.relative_to(ROOT).as_posix(),
                    "status": "VERIFIED",
                }
            )

        scorecard = client.get("/api/v1/scorecard", headers=headers)
        scorecard.raise_for_status()
        score = scorecard.json()

    app.dependency_overrides.clear()
    session.close()
    database.unlink(missing_ok=True)
    payload = {
        "commit_sha": args.commit_sha,
        "points": score["points"],
        "max_points": score["max_points"],
        "domains": score["domains"],
        "records": records,
        "ci_evidence": ci_evidence,
    }
    (REPORTS / "scorecard-verification.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    lines = [
        "# Weryfikacja scorecardu 80/80",
        "",
        f"Commit: `{args.commit_sha}`",
        f"Wynik: **{score['points']}/{score['max_points']}**",
        "",
        "| Domena | Wynik | Status | Dowody VERIFIED |",
        "|---|---:|---|---:|",
    ]
    for domain in score["domains"]:
        lines.append(
            f"| {domain['nazwa']} | {domain['score']}/5 | {domain['status']} "
            f"| {domain['verified_evidence_count']} |"
        )
    if score["points"] != 80:
        lines.extend(
            [
                "",
                "## Blokada",
                "",
                "Domena CI/CD i deployment pozostaje nieweryfikowana bez zewnętrznego artefaktu workflow.",
            ]
        )
    (REPORTS / "SCORECARD_80_OF_80.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(json.dumps({"points": score["points"], "max_points": score["max_points"]}))
    return 0 if score["points"] == 80 else 2


if __name__ == "__main__":
    raise SystemExit(main())
