"""Focused tests for OSA closed-loop host execution v1.

Covers the HOST_ACTION_REQUIRED continuation: a typed HostActionRequest bound
to one mission/attempt, an osa_resume_mission-compatible HostActionResult
input, and independent mechanical verification (real git diff + real
tests.run) that gates PASS/COMPLETE -- a host's own claim is never auto-
trusted. Every test that inspects "real" behaviour drives an actual git
repository and, where relevant, an actual pytest subprocess; nothing here
mocks git or test execution.
"""

from __future__ import annotations

import subprocess
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

import app.mcp_server as mcp_server
from app.main import (
    Base,
    ResumeMissionV2In,
    RunMissionV2In,
    app,
    get_db,
    get_runtime_v2,
)
from app.mcp_server import osa_get_mission, osa_resume_mission, osa_run_mission
from app.runtime_v2.contracts import (
    EvidenceAuthority,
    HostActionRequest,
    HostActionResult,
    HostActionStatus,
    MissionContext,
    MissionResumeCommand,
    MissionState,
    ResumeInputKind,
)
from app.runtime_v2.engine import (
    ExecutorRegistry,
    RuntimeV2,
    StateTransitionError,
)

HEADERS = {"Authorization": "Bearer development-only-actions-key-change-me"}


# --------------------------------------------------------------------------
# Disposable git repository fixture, driven with real `git` subprocesses.
# --------------------------------------------------------------------------


def _git(repo: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-c", "user.name=OSA Tests", "-c", "user.email=osa-tests@example.invalid", *args],
        cwd=repo,
        check=True,
        capture_output=True,
        text=True,
    )


def _head(repo: Path) -> str:
    return subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=repo, check=True, capture_output=True, text=True
    ).stdout.strip()


@pytest.fixture
def host_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "host-action-repo"
    repo.mkdir()
    _git(repo, "init", "-q")
    (repo / "server").mkdir()
    (repo / "checks").mkdir()
    (repo / "server" / "app.py").write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
    (repo / "checks" / "app_checks.py").write_text(
        "from server.app import add\n\ndef test_add():\n    assert add(2, 2) == 4\n", encoding="utf-8"
    )
    (repo / "conftest.py").write_text(
        "import sys, os\nsys.path.insert(0, os.path.dirname(__file__))\n", encoding="utf-8"
    )
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "initial disposable repo")
    return repo


REQUIREMENT = (
    "Implement the change: add a subtract function to the backend service in server/app.py , "
    "and add a covering check in checks/app_checks.py"
)


def _context(repo: Path, test_command: list[str] | None = None) -> MissionContext:
    return MissionContext(
        goal="Add a subtract function to the backend service",
        original_intent=REQUIREMENT,
        requirements=[REQUIREMENT],
        repository=str(repo),
        known_facts={
            "backend.platform-engineering.test_command": (
                test_command or ["pytest", "checks/app_checks.py", "-q"]
            )
        },
    )


def _run_to_host_action(repo: Path, runtime: RuntimeV2 | None = None):
    runtime = runtime or RuntimeV2()
    first = runtime.run(_context(repo), environment="development")
    assert first.state == MissionState.HOST_ACTION_REQUIRED
    assert first.context.pending_host_action is not None
    return runtime, first


def _implement_subtract(repo: Path, *, correct: bool = True, touch_extra: bool = False) -> str:
    body = "def subtract(a, b):\n    return a - b\n" if correct else "def subtract(a, b):\n    return a + b\n"
    (repo / "server" / "app.py").write_text(f"def add(a, b):\n    return a + b\n\n\n{body}", encoding="utf-8")
    (repo / "checks" / "app_checks.py").write_text(
        "from server.app import add, subtract\n\n"
        "def test_add():\n    assert add(2, 2) == 4\n\n"
        "def test_subtract():\n    assert subtract(5, 3) == 2\n",
        encoding="utf-8",
    )
    if touch_extra:
        (repo / "server" / "unrelated.py").write_text("EXTRA = 1\n", encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "host implementation")
    return _head(repo)


def _result_for(
    pending: HostActionRequest,
    mission_id: str,
    *,
    status: HostActionStatus = HostActionStatus.SUCCEEDED,
    changed_files: list[str] | None = None,
    attempt: int | None = None,
    source_commit_before: str | None = "__default__",
    after_sha: str = "0" * 40,
) -> HostActionResult:
    default_changed_files = ["server/app.py", "checks/app_checks.py"]
    return HostActionResult(
        action_id=pending.action_id,
        mission_id=mission_id,
        status=status,
        changed_files=changed_files if changed_files is not None else default_changed_files,
        commands_run=["pytest checks/app_checks.py -q"],
        source_commit_before=(
            pending.expected_source_commit if source_commit_before == "__default__" else source_commit_before
        ),
        source_commit_after=after_sha,
        host_identity="claude-code:test",
        attempt=attempt if attempt is not None else pending.attempt,
    )


# --------------------------------------------------------------------------
# 1. Host action creation
# --------------------------------------------------------------------------


def test_host_action_request_is_typed_deterministic_and_bound_to_mission_and_attempt(host_repo: Path):
    runtime, first = _run_to_host_action(host_repo)
    pending = first.context.pending_host_action
    assert isinstance(pending, HostActionRequest)
    assert pending.action_id and len(pending.action_id) >= 8
    assert pending.mission_id == first.context.mission_id
    assert pending.skill_id == "backend.platform-engineering"
    assert pending.operation
    assert pending.repository == str(host_repo)
    assert pending.expected_source_commit == _head(host_repo)
    assert set(pending.allowed_scope) == {"server/app.py", "checks/app_checks.py"}
    assert pending.instructions
    assert pending.constraints
    assert pending.required_evidence == [
        "backend.platform-engineering.host_action.git_diff_scope",
        "backend.platform-engineering.host_action.tests_pass",
    ]
    assert pending.attempt == 1
    assert pending.created_at is not None

    # Two independent missions never share an action_id.
    _, second = _run_to_host_action(host_repo, runtime)
    assert second.context.pending_host_action.action_id != pending.action_id


# --------------------------------------------------------------------------
# 2 / 10. Valid host result accepted; both new checks reach MECHANICALLY_VERIFIED
# --------------------------------------------------------------------------


def test_valid_host_result_is_mechanically_verified_and_mission_completes(host_repo: Path):
    runtime, first = _run_to_host_action(host_repo)
    pending = first.context.pending_host_action
    after_sha = _implement_subtract(host_repo)

    command = MissionResumeCommand(
        kind=ResumeInputKind.HOST_ACTION_RESULT,
        expected_mission_version=first.mission_version,
        expected_execution_id=first.context.execution_id,
        idempotency_key="valid-host-result",
        host_action_result=_result_for(pending, first.context.mission_id, after_sha=after_sha),
    )
    resumed = runtime.resume(first, command, environment="development")

    assert resumed.state == MissionState.COMPLETED
    by_check = {item.check_id: item for item in resumed.evidence}
    assert by_check["backend.platform-engineering.host_action.git_diff_scope"].authority == (
        EvidenceAuthority.MECHANICALLY_VERIFIED
    )
    assert by_check["backend.platform-engineering.host_action.tests_pass"].authority == (
        EvidenceAuthority.MECHANICALLY_VERIFIED
    )
    # Host-submitted evidence itself never rises above CLAIMED on its own.
    resume_input = next(
        item for item in resumed.evidence if item.check_id == "runtime.resume.host-action-result"
    )
    assert resume_input.authority == EvidenceAuthority.CLAIMED


# --------------------------------------------------------------------------
# 3 / 5 / 6 / 7. Reject unknown action_id / wrong mission / stale attempt / drift / scope
# --------------------------------------------------------------------------


def test_unknown_action_id_rejected(host_repo: Path):
    runtime, first = _run_to_host_action(host_repo)
    pending = first.context.pending_host_action
    _implement_subtract(host_repo)
    bogus = _result_for(pending, first.context.mission_id)
    bogus = bogus.model_copy(update={"action_id": str(uuid4())})
    command = MissionResumeCommand(
        kind=ResumeInputKind.HOST_ACTION_RESULT,
        expected_mission_version=first.mission_version,
        expected_execution_id=first.context.execution_id,
        idempotency_key="unknown-action",
        host_action_result=bogus,
    )
    with pytest.raises(StateTransitionError, match="Unknown host action_id"):
        runtime.resume(first, command, environment="development")


def test_host_result_for_another_mission_rejected(host_repo: Path):
    runtime, first = _run_to_host_action(host_repo)
    pending = first.context.pending_host_action
    _implement_subtract(host_repo)
    wrong = _result_for(pending, str(uuid4()))
    command = MissionResumeCommand(
        kind=ResumeInputKind.HOST_ACTION_RESULT,
        expected_mission_version=first.mission_version,
        expected_execution_id=first.context.execution_id,
        idempotency_key="wrong-mission",
        host_action_result=wrong,
    )
    with pytest.raises(StateTransitionError, match="another mission"):
        runtime.resume(first, command, environment="development")


def test_stale_attempt_rejected(host_repo: Path):
    runtime, first = _run_to_host_action(host_repo)
    pending = first.context.pending_host_action
    _implement_subtract(host_repo)
    stale = _result_for(pending, first.context.mission_id, attempt=pending.attempt + 1)
    command = MissionResumeCommand(
        kind=ResumeInputKind.HOST_ACTION_RESULT,
        expected_mission_version=first.mission_version,
        expected_execution_id=first.context.execution_id,
        idempotency_key="stale-attempt",
        host_action_result=stale,
    )
    with pytest.raises(StateTransitionError, match="Stale host action attempt"):
        runtime.resume(first, command, environment="development")


def test_source_commit_drift_rejected(host_repo: Path):
    runtime, first = _run_to_host_action(host_repo)
    pending = first.context.pending_host_action
    _implement_subtract(host_repo)
    drifted = _result_for(pending, first.context.mission_id, source_commit_before="f" * 40)
    command = MissionResumeCommand(
        kind=ResumeInputKind.HOST_ACTION_RESULT,
        expected_mission_version=first.mission_version,
        expected_execution_id=first.context.execution_id,
        idempotency_key="source-drift",
        host_action_result=drifted,
    )
    with pytest.raises(StateTransitionError, match="source commit drift"):
        runtime.resume(first, command, environment="development")


def test_scope_violation_rejected_at_claim_level(host_repo: Path):
    runtime, first = _run_to_host_action(host_repo)
    pending = first.context.pending_host_action
    _implement_subtract(host_repo)
    out_of_scope = _result_for(
        pending, first.context.mission_id, changed_files=["server/app.py", "server/unrelated_secret.py"]
    )
    command = MissionResumeCommand(
        kind=ResumeInputKind.HOST_ACTION_RESULT,
        expected_mission_version=first.mission_version,
        expected_execution_id=first.context.execution_id,
        idempotency_key="scope-violation",
        host_action_result=out_of_scope,
    )
    with pytest.raises(StateTransitionError, match="allowed_scope"):
        runtime.resume(first, command, environment="development")


# --------------------------------------------------------------------------
# 12 / 13. Real git/tests independence: fake claims and false PASS never win
# --------------------------------------------------------------------------


def test_fake_changed_files_claim_rejected_by_real_git_inspection(host_repo: Path):
    """Host only touches server/app.py but claims it also touched
    checks/app_checks.py (still in-scope, so the cheap claim-level check in
    prepare_resume cannot catch it) -- real git diff must catch the lie."""
    runtime, first = _run_to_host_action(host_repo)
    pending = first.context.pending_host_action
    (host_repo / "server" / "app.py").write_text(
        "def add(a, b):\n    return a + b\n\n\ndef subtract(a, b):\n    return a - b\n", encoding="utf-8"
    )
    _git(host_repo, "add", "-A")
    _git(host_repo, "commit", "-q", "-m", "only touched server/app.py")
    after_sha = _head(host_repo)

    claim = _result_for(pending, first.context.mission_id, after_sha=after_sha)
    command = MissionResumeCommand(
        kind=ResumeInputKind.HOST_ACTION_RESULT,
        expected_mission_version=first.mission_version,
        expected_execution_id=first.context.execution_id,
        idempotency_key="fake-changed-files",
        host_action_result=claim,
    )
    resumed = runtime.resume(first, command, environment="development")

    assert resumed.state == MissionState.FAILED
    diff_evidence = next(
        item
        for item in resumed.evidence
        if item.check_id == "backend.platform-engineering.host_action.git_diff_scope"
    )
    assert diff_evidence.authority == EvidenceAuthority.MECHANICALLY_VERIFIED
    assert "git diff" in resumed.context.blockers[0].reason


def test_host_claims_tests_pass_but_real_tests_fail_mission_does_not_pass(host_repo: Path):
    runtime, first = _run_to_host_action(host_repo)
    pending = first.context.pending_host_action
    # Broken implementation: subtract() actually adds -- real pytest must fail.
    after_sha = _implement_subtract(host_repo, correct=False)

    claim = _result_for(
        pending,
        first.context.mission_id,
        status=HostActionStatus.SUCCEEDED,
        after_sha=after_sha,
    )
    command = MissionResumeCommand(
        kind=ResumeInputKind.HOST_ACTION_RESULT,
        expected_mission_version=first.mission_version,
        expected_execution_id=first.context.execution_id,
        idempotency_key="false-claim-tests-pass",
        host_action_result=claim,
    )
    resumed = runtime.resume(first, command, environment="development")

    assert resumed.state == MissionState.FAILED
    tests_evidence = next(
        item
        for item in resumed.evidence
        if item.check_id == "backend.platform-engineering.host_action.tests_pass"
    )
    assert tests_evidence.authority == EvidenceAuthority.MECHANICALLY_VERIFIED
    # The host's own SUCCEEDED claim never appears anywhere as accepted truth.
    assert "tests" in resumed.context.blockers[0].reason


# --------------------------------------------------------------------------
# 11. Executor-missing fail-closed behaviour is untouched by this vertical slice
# --------------------------------------------------------------------------


def test_unregistered_executor_still_fails_closed():
    """The executor-missing path must survive the host-action work.

    This originally drove the check through systems.architecture, which was
    LEGACY_DESCRIPTOR at the time. Every catalogue skill is native now, so the
    honest way to reach the same engine branch is an explicitly empty executor
    registry rather than a skill that happens to have no implementation.
    """
    runtime = RuntimeV2(executors=ExecutorRegistry())
    context = MissionContext(
        goal="Design system",
        original_intent="Define the component responsibility boundaries for this system.",
        repository=".",
    )
    result = runtime.run(context)
    assert result.state == MissionState.BLOCKED
    assert result.events[-1].event_type == "EXECUTOR_MISSING"
    assert result.context.blockers
    assert result.context.blockers[0].id.startswith("executor-")


# --------------------------------------------------------------------------
# REST + MCP surface (persistence, idempotency, crash recovery, competing resumes)
# --------------------------------------------------------------------------


@pytest.fixture
def host_db() -> Session:
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine, expire_on_commit=False)()
    yield session
    session.close()
    Base.metadata.drop_all(engine)


@pytest.fixture
def host_client(host_db: Session):
    def override_db():
        yield host_db

    get_runtime_v2.cache_clear()
    app.dependency_overrides[get_db] = override_db
    with TestClient(app) as client:
        yield client
    app.dependency_overrides.clear()
    get_runtime_v2.cache_clear()


def _run_payload(repo: Path) -> dict:
    return {
        "task": REQUIREMENT,
        "goal": "Add a subtract function to the backend service",
        "context": {
            "requirements": [REQUIREMENT],
            "repository": str(repo),
            "known_facts": {
                "backend.platform-engineering.test_command": ["pytest", "checks/app_checks.py", "-q"]
            },
        },
    }


def test_host_action_persisted_with_mission_and_returned_through_rest_and_mcp(
    host_client: TestClient, host_db: Session, host_repo: Path, monkeypatch: pytest.MonkeyPatch
):
    run = host_client.post("/api/v2/missions/run", headers=HEADERS, json=_run_payload(host_repo))
    assert run.status_code == 201
    body = run.json()
    assert body["state"] == "HOST_ACTION_REQUIRED"
    pending = body["context"]["pending_host_action"]
    assert pending["skill_id"] == "backend.platform-engineering"
    mission_id = body["context"]["mission_id"]

    fetched = host_client.get(f"/api/v2/missions/{mission_id}", headers=HEADERS)
    assert fetched.status_code == 200
    assert fetched.json()["context"]["pending_host_action"]["action_id"] == pending["action_id"]

    session_factory = sessionmaker(bind=host_db.get_bind(), expire_on_commit=False)
    monkeypatch.setattr(mcp_server, "SessionLocal", session_factory)
    via_mcp = osa_get_mission(mission_id)
    assert via_mcp["context"]["pending_host_action"]["action_id"] == pending["action_id"]
    assert via_mcp["state"] == "HOST_ACTION_REQUIRED"


def test_valid_host_result_accepted_through_resume_endpoint(host_client: TestClient, host_repo: Path):
    run = host_client.post("/api/v2/missions/run", headers=HEADERS, json=_run_payload(host_repo))
    body = run.json()
    pending = body["context"]["pending_host_action"]
    after_sha = _implement_subtract(host_repo)

    resume = host_client.post(
        f"/api/v2/missions/{body['context']['mission_id']}/resume",
        headers=HEADERS,
        json={
            "expected_mission_version": body["mission_version"],
            "expected_execution_id": body["context"]["execution_id"],
            "idempotency_key": "rest-valid-result",
            "host_action_result": {
                "action_id": pending["action_id"],
                "status": "SUCCEEDED",
                "changed_files": ["server/app.py", "checks/app_checks.py"],
                "commands_run": ["pytest checks/app_checks.py -q"],
                "source_commit_before": pending["expected_source_commit"],
                "source_commit_after": after_sha,
                "host_identity": "claude-code:rest-test",
            },
        },
    )
    assert resume.status_code == 200
    assert resume.json()["state"] == "COMPLETED"


def test_replay_same_idempotency_key_is_duplicate_and_conflicting_replay_rejected(
    host_client: TestClient, host_repo: Path
):
    run = host_client.post("/api/v2/missions/run", headers=HEADERS, json=_run_payload(host_repo))
    body = run.json()
    pending = body["context"]["pending_host_action"]
    after_sha = _implement_subtract(host_repo)

    def _resume_body(status: str) -> dict:
        return {
            "expected_mission_version": body["mission_version"],
            "expected_execution_id": body["context"]["execution_id"],
            "idempotency_key": "replay-key",
            "host_action_result": {
                "action_id": pending["action_id"],
                "status": status,
                "changed_files": ["server/app.py", "checks/app_checks.py"],
                "source_commit_before": pending["expected_source_commit"],
                "source_commit_after": after_sha,
                "host_identity": "claude-code:replay-test",
            },
        }

    mission_id = body["context"]["mission_id"]
    first = host_client.post(
        f"/api/v2/missions/{mission_id}/resume", headers=HEADERS, json=_resume_body("SUCCEEDED")
    )
    assert first.status_code == 200
    assert first.json()["resume"]["duplicate"] is False

    replay = host_client.post(
        f"/api/v2/missions/{mission_id}/resume", headers=HEADERS, json=_resume_body("SUCCEEDED")
    )
    assert replay.status_code == 200
    assert replay.json()["resume"]["duplicate"] is True
    assert replay.json()["state"] == first.json()["state"]

    conflicting = host_client.post(
        f"/api/v2/missions/{mission_id}/resume", headers=HEADERS, json=_resume_body("FAILED")
    )
    assert conflicting.status_code == 409


def test_two_competing_host_resumes_have_a_single_winner(host_client: TestClient, host_repo: Path):
    from sqlalchemy import select, update
    from sqlalchemy.orm import sessionmaker as _sessionmaker

    from app.main import RuntimeMissionV2

    run = host_client.post("/api/v2/missions/run", headers=HEADERS, json=_run_payload(host_repo))
    body = run.json()
    mission_id = body["context"]["mission_id"]

    engine_db = host_client.app.dependency_overrides[get_db]
    db = next(engine_db())
    factory = _sessionmaker(bind=db.get_bind(), expire_on_commit=False)
    first_session = factory()
    second_session = factory()
    try:
        first_claim = first_session.execute(
            update(RuntimeMissionV2)
            .where(
                RuntimeMissionV2.id == mission_id,
                RuntimeMissionV2.version == 1,
                RuntimeMissionV2.state == "HOST_ACTION_REQUIRED",
            )
            .values(state="RESUMING", version=2)
        )
        first_session.commit()
        second_claim = second_session.execute(
            update(RuntimeMissionV2)
            .where(
                RuntimeMissionV2.id == mission_id,
                RuntimeMissionV2.version == 1,
                RuntimeMissionV2.state == "HOST_ACTION_REQUIRED",
            )
            .values(state="RESUMING", version=2)
        )
        second_session.commit()
        assert first_claim.rowcount == 1
        assert second_claim.rowcount == 0
    finally:
        first_session.close()
        second_session.close()
        row = db.execute(select(RuntimeMissionV2).where(RuntimeMissionV2.id == mission_id)).scalar_one()
        row.state = "HOST_ACTION_REQUIRED"
        row.version = 1
        db.commit()


def test_process_crash_after_lease_acquired_recovers_on_retry(host_client: TestClient, host_repo: Path):
    from app.main import (
        RuntimeMissionV2,
        RuntimeResumeRequestV2,
        _acquire_runtime_resume_lease,
        _load_runtime_snapshot,
    )
    from app.runtime_v2.contracts import MissionResumeCommand as _Command

    run = host_client.post("/api/v2/missions/run", headers=HEADERS, json=_run_payload(host_repo))
    body = run.json()
    mission_id = body["context"]["mission_id"]
    pending = body["context"]["pending_host_action"]
    after_sha = _implement_subtract(host_repo)

    idempotency_key = "crash-recovery-key"
    payload = {
        "expected_mission_version": body["mission_version"],
        "expected_execution_id": body["context"]["execution_id"],
        "idempotency_key": idempotency_key,
        "host_action_result": {
            "action_id": pending["action_id"],
            "status": "SUCCEEDED",
            "changed_files": ["server/app.py", "checks/app_checks.py"],
            "source_commit_before": pending["expected_source_commit"],
            "source_commit_after": after_sha,
            "host_identity": "claude-code:crash-test",
        },
    }
    value = ResumeMissionV2In.model_validate(payload)

    engine_db = host_client.app.dependency_overrides[get_db]
    db = next(engine_db())
    item = db.get(RuntimeMissionV2, mission_id)
    snapshot = _load_runtime_snapshot(db, item)
    from app.runtime_v2.contracts import HostActionResult as _HostActionResult
    from app.runtime_v2.contracts import ResumeInputKind as _Kind

    command = _Command(
        kind=_Kind.HOST_ACTION_RESULT,
        expected_mission_version=value.expected_mission_version,
        expected_execution_id=value.expected_execution_id,
        idempotency_key=value.idempotency_key,
        host_action_result=_HostActionResult.model_validate(
            value.host_action_result.model_dump(mode="json") | {"mission_id": mission_id}
        ),
    )
    prepared = get_runtime_v2().prepare_resume(snapshot, command)
    import hashlib
    import json as _json

    # Must match app.main.resume_mission_v2's own canonicalisation exactly:
    # value.model_dump(mode="json") (with pydantic defaults filled in), not
    # the raw request payload, or the retry looks like a payload mismatch.
    request_hash = hashlib.sha256(
        _json.dumps(
            value.model_dump(mode="json"), ensure_ascii=False, sort_keys=True, separators=(",", ":")
        ).encode()
    ).hexdigest()
    record = RuntimeResumeRequestV2(
        mission_id=mission_id,
        idempotency_key=idempotency_key,
        request_hash=request_hash,
        expected_mission_version=value.expected_mission_version,
        expected_execution_id=value.expected_execution_id,
        kind="HOST_ACTION_RESULT",
        actor_id="osa",
        status="IN_PROGRESS",
    )
    db.add(record)
    db.flush()
    _acquire_runtime_resume_lease(db, item, record, prepared, "osa:worker-crashed", lease_seconds=1)
    db.commit()
    # Simulate the worker dying right after the lease/claim was durably
    # recorded, before the response was ever returned to any caller -- expire
    # the lease directly rather than sleeping, so the retry sees a dead lease.
    from datetime import UTC, datetime, timedelta

    from sqlalchemy import update as _update

    db.execute(
        _update(RuntimeMissionV2)
        .where(RuntimeMissionV2.id == mission_id)
        .values(resume_lease_expires_at=datetime.now(UTC) - timedelta(seconds=5))
    )
    db.commit()

    retried = host_client.post(f"/api/v2/missions/{mission_id}/resume", headers=HEADERS, json=payload)
    assert retried.status_code == 200
    assert retried.json()["state"] == "COMPLETED"
    assert retried.json()["resume"]["recovered"] is True


def test_mcp_resume_mission_accepts_host_action_result(
    host_db: Session, host_repo: Path, monkeypatch: pytest.MonkeyPatch
):
    session_factory = sessionmaker(bind=None, expire_on_commit=False)
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    session_factory = sessionmaker(bind=engine, expire_on_commit=False)
    monkeypatch.setattr(mcp_server, "SessionLocal", session_factory)

    run_result = osa_run_mission(RunMissionV2In.model_validate(_run_payload(host_repo)))
    assert run_result["state"] == "HOST_ACTION_REQUIRED"
    pending = run_result["context"]["pending_host_action"]
    mission_id = run_result["context"]["mission_id"]
    after_sha = _implement_subtract(host_repo)

    resumed = osa_resume_mission(
        mission_id,
        ResumeMissionV2In.model_validate(
            {
                "expected_mission_version": run_result["mission_version"],
                "expected_execution_id": run_result["context"]["execution_id"],
                "idempotency_key": "mcp-host-action",
                "host_action_result": {
                    "action_id": pending["action_id"],
                    "status": "SUCCEEDED",
                    "changed_files": ["server/app.py", "checks/app_checks.py"],
                    "source_commit_before": pending["expected_source_commit"],
                    "source_commit_after": after_sha,
                    "host_identity": "claude-code:mcp-test",
                },
            }
        ),
    )
    assert resumed["state"] == "COMPLETED"


def test_mcp_surface_remains_exactly_five_tools():
    import asyncio

    tools = asyncio.run(mcp_server.mcp.list_tools())
    assert sorted(tool.name for tool in tools) == sorted(
        [
            "osa_resolve_skill",
            "osa_run_mission",
            "osa_get_mission",
            "osa_resume_mission",
            "osa_runtime_info",
        ]
    )
