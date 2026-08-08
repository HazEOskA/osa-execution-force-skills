from __future__ import annotations

import hashlib
import json
import subprocess
import sys
import xml.etree.ElementTree as ET
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

ROOT = Path(__file__).parents[1]
REPORTS = ROOT / "reports"
EVIDENCE_ROOT = REPORTS / "acceptance-evidence-v2"
JUNIT = REPORTS / "acceptance-v2.junit.xml"
LOG = REPORTS / "acceptance-v2.log"


@dataclass(frozen=True)
class ExactExecution:
    run_id: str
    command: str
    suite_exit_code: int
    junit_testcase: str
    duration_seconds: float


@dataclass(frozen=True)
class AcceptanceCheck:
    check_id: str
    exact_assertion: str
    exact_execution: ExactExecution
    artifact: str
    source_artifact: str
    source_artifact_sha256: str
    commit_sha: str
    status: str
    verification_level: str
    failure_detail: str | None


def _run(command: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(command, cwd=ROOT, capture_output=True, text=True, check=False)


def _git_head() -> str:
    completed = _run(["git", "rev-parse", "HEAD"])
    value = completed.stdout.strip()
    if completed.returncode != 0 or len(value) != 40 or any(char not in "0123456789abcdef" for char in value):
        raise RuntimeError("Acceptance v2 wymaga jednoznacznego 40-znakowego commit SHA")
    return value


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _failure(testcase: ET.Element) -> tuple[str, str | None]:
    for tag in ("failure", "error", "skipped"):
        child = testcase.find(tag)
        if child is not None:
            detail = child.get("message") or (child.text or "").strip() or tag
            return "FAIL", f"{tag}: {detail}"
    return "PASS", None


def _testcases(root: ET.Element) -> list[ET.Element]:
    cases = root.findall(".//testcase")
    if not cases:
        raise RuntimeError("JUnit nie zawiera żadnego testcase; nie można utworzyć acceptance evidence")
    return cases


def main() -> int:
    REPORTS.mkdir(exist_ok=True)
    run_id = str(uuid4())
    evidence_dir = EVIDENCE_ROOT / run_id
    evidence_dir.mkdir(parents=True, exist_ok=False)
    commit_sha = _git_head()
    status_before = _run(["git", "status", "--porcelain"])
    working_tree_clean = status_before.returncode == 0 and not status_before.stdout.strip()

    command = [
        sys.executable,
        "-m",
        "pytest",
        "tests",
        "--ignore=tests/acceptance",
        "--junitxml=reports/acceptance-v2.junit.xml",
        "-q",
    ]
    completed = _run(command)
    shown = ["python" if value == sys.executable else value for value in command]
    command_text = " ".join(shown)
    LOG.write_text(
        f"$ {command_text}\nexit_code={completed.returncode}\n\n{completed.stdout}{completed.stderr}",
        encoding="utf-8",
    )
    if not JUNIT.is_file():
        raise RuntimeError(f"Pytest nie utworzył JUnit XML (exit_code={completed.returncode})")

    junit_sha256 = _sha256(JUNIT)
    try:
        root = ET.parse(JUNIT).getroot()
    except ET.ParseError as exc:
        raise RuntimeError(f"JUnit XML jest niepoprawny: {exc}") from exc

    checks: list[AcceptanceCheck] = []
    identities: set[str] = set()
    for index, testcase in enumerate(_testcases(root), 1):
        classname = testcase.get("classname", "UNKNOWN_CLASS")
        name = testcase.get("name", "UNKNOWN_TEST")
        identity = f"{classname}::{name}"
        if identity in identities:
            raise RuntimeError(f"JUnit ma zduplikowaną tożsamość testcase: {identity}")
        identities.add(identity)
        status, failure_detail = _failure(testcase)
        identity_hash = hashlib.sha256(identity.encode("utf-8")).hexdigest()[:16].upper()
        check_id = f"PYTEST-{identity_hash}"
        artifact = evidence_dir / f"{index:04d}-{identity_hash.lower()}.json"
        check = AcceptanceCheck(
            check_id=check_id,
            exact_assertion=(f"Testcase JUnit '{identity}' zakończył się bez failure, error ani skipped."),
            exact_execution=ExactExecution(
                run_id=run_id,
                command=command_text,
                suite_exit_code=completed.returncode,
                junit_testcase=identity,
                duration_seconds=float(testcase.get("time", "0")),
            ),
            artifact=artifact.relative_to(ROOT).as_posix(),
            source_artifact=JUNIT.relative_to(ROOT).as_posix(),
            source_artifact_sha256=junit_sha256,
            commit_sha=commit_sha,
            status=status,
            verification_level="MECHANICALLY_VERIFIED",
            failure_detail=failure_detail,
        )
        artifact.write_text(
            json.dumps(asdict(check), ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        checks.append(check)

    passed = sum(item.status == "PASS" for item in checks)
    overall_pass = completed.returncode == 0 and passed == len(checks)
    payload = {
        "schema_version": "2.0",
        "generated_at": datetime.now(UTC).isoformat(),
        "status": "PASS" if overall_pass else "FAIL",
        "commit_sha": commit_sha,
        "working_tree_clean_before_execution": working_tree_clean,
        "total": len(checks),
        "pass": passed,
        "fail": len(checks) - passed,
        "test_run": {
            "run_id": run_id,
            "command": command_text,
            "suite_exit_code": completed.returncode,
            "junit_artifact": JUNIT.relative_to(ROOT).as_posix(),
            "junit_sha256": junit_sha256,
            "log_artifact": LOG.relative_to(ROOT).as_posix(),
        },
        "checks": [asdict(item) for item in checks],
    }
    (REPORTS / "acceptance-v2.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    lines = [
        "# Acceptance evidence v2",
        "",
        f"Commit: `{commit_sha}`",
        f"Run ID: `{run_id}`",
        f"Wynik: **{passed}/{len(checks)} PASS**, **{len(checks) - passed} FAIL**",
        "",
        "Każdy wiersz pochodzi z odrębnego rekordu JUnit i ma własny artefakt. "
        "Nie ma fan-out statusu kategorii na wiele claimów.",
        "",
        "| Check ID | Exact assertion | JUnit testcase | Artifact | Status |",
        "|---|---|---|---|---:|",
    ]
    for item in checks:
        values = (
            item.check_id,
            item.exact_assertion,
            item.exact_execution.junit_testcase,
            item.artifact,
            item.status,
        )
        lines.append("| " + " | ".join(value.replace("|", "\\|") for value in values) + " |")
    (REPORTS / "ACCEPTANCE_V2.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(
        json.dumps(
            {
                "status": payload["status"],
                "pass": passed,
                "fail": len(checks) - passed,
                "commit_sha": commit_sha,
                "run_id": run_id,
            }
        )
    )
    return 0 if overall_pass else 1


if __name__ == "__main__":
    raise SystemExit(main())
