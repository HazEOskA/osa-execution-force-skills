"""Process-boundary workers for local orchestration.

``app.mission_worker`` and ``app.mission_resume_worker`` exist so an
orchestrator can drive RuntimeV2 without embedding it: one runs a mission and
returns the persisted snapshot, the other feeds a HostActionResult back in. They
own no routing, no executors and no mission-state semantics, so these tests
check exactly that -- they delegate, and the runtime still decides everything.

Nothing here mocks git or test execution: the host action is verified against a
real disposable repository and a real pytest subprocess, the same way
``test_host_action_closed_loop`` does it.
"""

from __future__ import annotations

import io
import json
import runpy
import subprocess
import sys
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.main as app_main
import app.mission_resume_worker as resume_worker
import app.mission_worker as mission_worker
from app.main import Base


def _git(repo: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-c", "user.name=OSA Tests", "-c", "user.email=osa-tests@example.invalid", *args],
        cwd=repo,
        check=True,
        capture_output=True,
        text=True,
    )


@pytest.fixture
def worker_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "worker-repo"
    repo.mkdir()
    _git(repo, "init", "-q")
    (repo / "server").mkdir()
    (repo / "checks").mkdir()
    (repo / "server" / "app.py").write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
    (repo / "checks" / "app_checks.py").write_text(
        "from server.app import add\n\ndef test_add():\n    assert add(2, 2) == 4\n",
        encoding="utf-8",
    )
    (repo / "conftest.py").write_text(
        "import sys, os\nsys.path.insert(0, os.path.dirname(__file__))\n", encoding="utf-8"
    )
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "initial disposable repo")
    return repo


@pytest.fixture
def isolated_db(monkeypatch: pytest.MonkeyPatch):
    """Point the workers at a disposable in-memory database.

    `app.main` is patched as well as the two worker modules: `runpy` re-executes
    a module for the `__main__` entrypoint tests, and the fresh copy imports its
    session factory from `app.main` again -- so patching only the already-loaded
    worker modules would leave the re-executed one talking to the real database.
    """
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    session_factory = sessionmaker(bind=engine, expire_on_commit=False)
    Base.metadata.create_all(bind=engine)
    monkeypatch.setattr(app_main, "engine", engine)
    monkeypatch.setattr(app_main, "SessionLocal", session_factory)
    for module in (mission_worker, resume_worker):
        monkeypatch.setattr(module, "engine", engine)
        monkeypatch.setattr(module, "SessionLocal", session_factory)
    return session_factory


REQUIREMENT = (
    "Implement the change: add a subtract function to the backend service in server/app.py , "
    "and add a covering check in checks/app_checks.py"
)


def _payload(repo: Path) -> dict:
    return {
        "task": REQUIREMENT,
        "goal": "Add a subtract function to the backend service",
        "context": {
            "requirements": [REQUIREMENT],
            "repository": str(repo),
            "known_facts": {
                "backend.platform-engineering.test_command": [
                    "pytest",
                    "checks/app_checks.py",
                    "-q",
                ]
            },
        },
        "environment": "development",
        # A null operation is a legal absence, not a value to validate.
        "requested_operation": None,
        "approvals": [],
    }


def _implement_subtract(repo: Path) -> None:
    (repo / "server" / "app.py").write_text(
        "def add(a, b):\n    return a + b\n\n\ndef subtract(a, b):\n    return a - b\n",
        encoding="utf-8",
    )
    (repo / "checks" / "app_checks.py").write_text(
        "from server.app import add, subtract\n\n"
        "def test_add():\n    assert add(2, 2) == 4\n\n"
        "def test_subtract():\n    assert subtract(5, 3) == 2\n",
        encoding="utf-8",
    )
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "host implementation")


def test_mission_worker_runs_and_returns_the_persisted_snapshot(worker_repo: Path, isolated_db):
    snapshot = mission_worker.execute(_payload(worker_repo))

    assert snapshot["state"] == "HOST_ACTION_REQUIRED"
    assert snapshot["mission_id"]
    assert snapshot["execution_id"]
    # The snapshot is the canonical read-back contract, not the in-memory result.
    assert snapshot["resolution"]["selected_starting_skills"] == ["backend.platform-engineering"]
    assert snapshot["context"]["pending_host_action"]["repository"] == str(worker_repo)


def test_mission_worker_main_reads_stdin_and_writes_the_snapshot(
    worker_repo: Path, isolated_db, monkeypatch: pytest.MonkeyPatch, capsys
):
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(_payload(worker_repo))))

    assert mission_worker.main() == 0

    written = json.loads(capsys.readouterr().out)
    assert written["state"] == "HOST_ACTION_REQUIRED"
    assert written["mission_id"]


def test_resume_worker_feeds_a_host_claim_back_for_mechanical_verification(worker_repo: Path, isolated_db):
    snapshot = mission_worker.execute(_payload(worker_repo))
    pending = snapshot["context"]["pending_host_action"]

    # The host does real work in the real repository before claiming anything.
    _implement_subtract(worker_repo)

    resumed = resume_worker.resume(
        {
            "mission_id": snapshot["mission_id"],
            "expected_mission_version": snapshot["mission_version"],
            "expected_execution_id": snapshot["execution_id"],
            "idempotency_key": f"host-{pending['action_id']}",
            "host_action_result": {
                "action_id": pending["action_id"],
                "status": "SUCCEEDED",
                "changed_files": ["server/app.py", "checks/app_checks.py"],
                "commands_run": ["pytest checks/app_checks.py -q"],
                "source_commit_before": pending["expected_source_commit"],
                "host_identity": "osa-tests:local-host",
                "attempt": 1,
            },
        }
    )

    assert resumed["state"] == "COMPLETED"
    # The host never promotes its own claim: authority comes from the runtime's
    # own git diff and its own test run.
    authorities = {item["authority"] for item in resumed["evidence"]}
    assert "MECHANICALLY_VERIFIED" in authorities


def test_resume_worker_main_reads_stdin_and_writes_the_snapshot(
    worker_repo: Path, isolated_db, monkeypatch: pytest.MonkeyPatch, capsys
):
    snapshot = mission_worker.execute(_payload(worker_repo))
    pending = snapshot["context"]["pending_host_action"]
    _implement_subtract(worker_repo)

    monkeypatch.setattr(
        "sys.stdin",
        io.StringIO(
            json.dumps(
                {
                    "mission_id": snapshot["mission_id"],
                    "expected_mission_version": snapshot["mission_version"],
                    "expected_execution_id": snapshot["execution_id"],
                    "idempotency_key": f"host-{pending['action_id']}",
                    "worker_id": "osa-tests",
                    "host_action_result": {
                        "action_id": pending["action_id"],
                        "status": "SUCCEEDED",
                        "changed_files": ["server/app.py", "checks/app_checks.py"],
                        "commands_run": ["pytest checks/app_checks.py -q"],
                        "source_commit_before": pending["expected_source_commit"],
                        "host_identity": "osa-tests:local-host",
                        "attempt": 1,
                    },
                }
            )
        ),
    )

    assert resume_worker.main() == 0
    written = json.loads(capsys.readouterr().out)
    assert written["state"] == "COMPLETED"


def test_mission_worker_module_entrypoint_exits_with_the_worker_status(
    worker_repo: Path, isolated_db, monkeypatch: pytest.MonkeyPatch, capsys
):
    """runpy re-executes the module, so the `__main__` entrypoint is driven for
    real rather than merely imported."""
    monkeypatch.setattr(sys, "argv", ["osa-mission-worker"])
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(_payload(worker_repo))))

    with pytest.raises(SystemExit) as exit_info:
        runpy.run_module("app.mission_worker", run_name="__main__")

    assert exit_info.value.code == 0
    assert json.loads(capsys.readouterr().out)["state"] == "HOST_ACTION_REQUIRED"


def test_resume_worker_module_entrypoint_exits_with_the_worker_status(
    worker_repo: Path, isolated_db, monkeypatch: pytest.MonkeyPatch, capsys
):
    snapshot = mission_worker.execute(_payload(worker_repo))
    pending = snapshot["context"]["pending_host_action"]
    _implement_subtract(worker_repo)
    capsys.readouterr()

    monkeypatch.setattr(sys, "argv", ["osa-mission-resume-worker"])
    monkeypatch.setattr(
        "sys.stdin",
        io.StringIO(
            json.dumps(
                {
                    "mission_id": snapshot["mission_id"],
                    "expected_mission_version": snapshot["mission_version"],
                    "expected_execution_id": snapshot["execution_id"],
                    "idempotency_key": f"host-{pending['action_id']}",
                    "host_action_result": {
                        "action_id": pending["action_id"],
                        "status": "SUCCEEDED",
                        "changed_files": ["server/app.py", "checks/app_checks.py"],
                        "commands_run": ["pytest checks/app_checks.py -q"],
                        "source_commit_before": pending["expected_source_commit"],
                        "host_identity": "osa-tests:local-host",
                        "attempt": 1,
                    },
                }
            )
        ),
    )

    with pytest.raises(SystemExit) as exit_info:
        runpy.run_module("app.mission_resume_worker", run_name="__main__")

    assert exit_info.value.code == 0
    assert json.loads(capsys.readouterr().out)["state"] == "COMPLETED"
