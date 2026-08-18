"""``shell.run`` -- bounded process execution for Runtime v2.

This capability generalises the ``tests.run`` primitive already proven in
``engine.py`` and keeps every one of its refusals: argv only, never a shell
string, never ``shell=True``. Pipes, redirection and chaining are therefore
structurally impossible rather than filtered out afterwards.

Two things make it a *verifiable* capability rather than a way to run commands.
First, the executable is resolved against a fixed system PATH and refused if it
resolves inside the workspace, so a repository-local ``git`` shim cannot hijack
the run. Second, an exit code is not treated as proof: an independent verifier
re-reads the real Git working tree afterwards, and a process that mutated files
it was never scoped to mutate fails even when it exited zero.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import time
from collections.abc import Callable
from pathlib import Path, PurePosixPath

from pydantic import Field, JsonValue, field_validator, model_validator

from app.runtime_v2.capabilities.contracts import (
    CapabilityExecutionError,
    CapabilityExecutionReceipt,
    canonical_sha256,
    content_sha256,
    current_commit,
    new_operation_id,
    resolve_workspace,
)
from app.runtime_v2.capabilities.repository import git_changed_paths, path_within_scope
from app.runtime_v2.contracts import StrictModel

CAPABILITY_ID = "shell.run"

PROCESS_RUN_DEFAULT_TIMEOUT_SECONDS = 120
PROCESS_RUN_MAX_TIMEOUT_SECONDS = 3600
PROCESS_RUN_DEFAULT_MAX_OUTPUT_CHARS = 20_000
PROCESS_RUN_MAX_OUTPUT_CHARS = 200_000
_POLL_INTERVAL_SECONDS = 0.05
_TERMINATE_GRACE_SECONDS = 5.0

# Policy-controlled executable resolution. A capability contract names the
# program it needs; the model never gets to name an arbitrary binary.
ALLOWED_EXECUTABLES: frozenset[str] = frozenset(
    {
        "cargo",
        "git",
        "go",
        "mypy",
        "node",
        "npm",
        "npx",
        "pnpm",
        "pytest",
        "python",
        "python3",
        "ruff",
        "yarn",
    }
)
_SHELL_METACHARACTERS = frozenset("&|;$`<>\n\r\t")

# Resolution happens against this, never against an inherited PATH: a poisoned
# PATH is one of the cheapest ways to turn an allowlisted name into someone
# else's binary.
SAFE_PATH = "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"

# Names that rewrite how a process loads code. Allowing a request to set any of
# them would hand back exactly the arbitrary execution the allowlist removes.
FORBIDDEN_ENVIRONMENT_NAMES: frozenset[str] = frozenset(
    {
        "BASH_ENV",
        "ENV",
        "IFS",
        "LD_AUDIT",
        "LD_LIBRARY_PATH",
        "LD_PRELOAD",
        "NODE_OPTIONS",
        "PATH",
        "PERL5OPT",
        "PYTHONHOME",
        "PYTHONPATH",
        "PYTHONSTARTUP",
    }
)


class ProcessRunError(CapabilityExecutionError):
    """Base failure for process execution. Every subclass is fail-closed."""


class ProcessPolicyError(ProcessRunError):
    """The requested argv, executable, cwd or environment violates policy."""


def resolve_executable(name: str, workspace: Path) -> Path:
    """Resolve an allowlisted program name against the fixed system PATH.

    Refusing a resolution that lands inside the workspace is the point: the
    repository under test is exactly the place an attacker-controlled shim
    would live.
    """
    if name not in ALLOWED_EXECUTABLES:
        raise ProcessPolicyError(f"shell.run: program spoza allowlisty: {name}")
    found = shutil.which(name, path=SAFE_PATH)
    if found is None:
        raise ProcessPolicyError(f"shell.run: nie znaleziono programu na bezpiecznym PATH: {name}")
    resolved = Path(found).resolve()
    workspace_resolved = workspace.resolve()
    if resolved == workspace_resolved or workspace_resolved in resolved.parents:
        raise ProcessPolicyError(f"shell.run: program rozwiązał się wewnątrz workspace: {resolved}")
    return resolved


def resolve_cwd(workspace: Path, cwd_relative: str | None) -> Path:
    """Confine the working directory to the workspace or a directory under it."""
    if cwd_relative is None:
        return workspace
    pure = PurePosixPath(cwd_relative)
    if pure.is_absolute() or any(part == ".." for part in pure.parts):
        raise ProcessPolicyError(f"shell.run: cwd musi być względne i bez '..': {cwd_relative}")
    candidate = (workspace / pure).resolve()
    workspace_resolved = workspace.resolve()
    if candidate != workspace_resolved and workspace_resolved not in candidate.parents:
        raise ProcessPolicyError(f"shell.run: cwd wychodzi poza workspace: {cwd_relative}")
    if not candidate.is_dir():
        raise ProcessPolicyError(f"shell.run: cwd nie jest katalogiem: {cwd_relative}")
    return candidate


def sanitized_environment(extra: dict[str, str]) -> dict[str, str]:
    """Build the child environment from a fixed base plus validated extras."""
    environment = {
        "PATH": SAFE_PATH,
        "HOME": os.environ.get("HOME", "/tmp"),
        "LANG": "C.UTF-8",
        "PYTHONDONTWRITEBYTECODE": "1",
        "CI": "1",
    }
    for name, value in extra.items():
        if name in FORBIDDEN_ENVIRONMENT_NAMES:
            raise ProcessPolicyError(f"shell.run: zabroniona zmienna środowiskowa: {name}")
        if not name or not name.replace("_", "").isalnum():
            raise ProcessPolicyError(f"shell.run: niepoprawna nazwa zmiennej środowiskowej: {name!r}")
        if any(char in value for char in "\x00\n\r"):
            raise ProcessPolicyError(f"shell.run: wartość zmiennej {name} zawiera znak sterujący")
        environment[name] = value
    return environment


def bounded_output(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    return text[:limit] + f"...<truncated {len(text) - limit} chars>"


class ProcessRunRequest(StrictModel):
    repository: str = Field(min_length=1)
    reason: str = Field(min_length=3)
    argv: list[str] = Field(min_length=1, max_length=64)
    cwd_relative: str | None = None
    timeout_seconds: int = PROCESS_RUN_DEFAULT_TIMEOUT_SECONDS
    max_output_chars: int = PROCESS_RUN_DEFAULT_MAX_OUTPUT_CHARS
    environment: dict[str, str] = Field(default_factory=dict)
    expected_exit_codes: list[int] = Field(default_factory=lambda: [0], min_length=1)
    allowed_scope: list[str] | None = None
    mission_id: str | None = Field(default=None, min_length=3)
    idempotency_key: str = Field(min_length=8, max_length=128)

    @field_validator("timeout_seconds")
    @classmethod
    def bounded_timeout(cls, value: int) -> int:
        if value <= 0:
            raise ValueError("timeout_seconds musi być większe od zera")
        if value > PROCESS_RUN_MAX_TIMEOUT_SECONDS:
            raise ValueError(f"timeout_seconds przekracza twardy limit {PROCESS_RUN_MAX_TIMEOUT_SECONDS}s")
        return value

    @field_validator("max_output_chars")
    @classmethod
    def bounded_output_limit(cls, value: int) -> int:
        if value <= 0:
            raise ValueError("max_output_chars musi być większe od zera")
        if value > PROCESS_RUN_MAX_OUTPUT_CHARS:
            raise ValueError(f"max_output_chars przekracza twardy limit {PROCESS_RUN_MAX_OUTPUT_CHARS}")
        return value

    @model_validator(mode="after")
    def argv_is_clean(self) -> ProcessRunRequest:
        for token in self.argv:
            if not token:
                raise ValueError("argv nie może zawierać pustych tokenów")
            if any(char in _SHELL_METACHARACTERS for char in token):
                raise ValueError(f"argv zawiera zabroniony metaznak shella: {token!r}")
            if "\x00" in token:
                raise ValueError("argv zawiera bajt NUL")
        return self

    def fingerprint(self) -> str:
        return canonical_sha256(self.model_dump(mode="json"))


VerifierResult = tuple[bool, dict[str, JsonValue], str | None]
ProcessVerifier = Callable[[Path, "ProcessRunRequest", dict[str, JsonValue], set[str]], VerifierResult]


def default_process_verifier(
    workspace: Path,
    request: ProcessRunRequest,
    outcome: dict[str, JsonValue],
    changed_before: set[str],
) -> VerifierResult:
    """Independent postcondition check for a finished process.

    An exit code is a claim about the process, not about the repository. This
    re-reads the real Git working tree: a command that exited zero but touched
    files outside its declared scope did not pass.
    """
    observed: dict[str, JsonValue] = {}
    if outcome.get("timed_out"):
        return False, observed, "Proces przekroczył timeout"
    if outcome.get("cancelled"):
        return False, observed, "Proces został anulowany"
    exit_code = outcome.get("exit_code")
    if exit_code not in request.expected_exit_codes:
        return False, observed, f"Nieoczekiwany exit code: {exit_code}"

    changed_after = git_changed_paths(workspace)
    delta = sorted(changed_after - changed_before)
    observed["git_changed_delta"] = delta  # type: ignore[assignment]
    if request.allowed_scope is None:
        if delta:
            return False, observed, f"Proces read-only zmienił pliki: {', '.join(delta)}"
        return True, observed, None
    out_of_scope = [item for item in delta if not path_within_scope(item, request.allowed_scope)]
    if out_of_scope:
        observed["out_of_scope"] = out_of_scope  # type: ignore[assignment]
        return False, observed, f"Proces zmienił pliki poza zakresem: {', '.join(out_of_scope)}"
    return True, observed, None


class ProcessRunExecutor:
    """Fail-closed executor for ``shell.run``."""

    identity = "osa-runtime:process-run-executor:v1"
    verifier_identity = "osa-runtime:process-run-postcondition-verifier:v1"
    capability_id = CAPABILITY_ID

    def __init__(
        self,
        verifier: ProcessVerifier = default_process_verifier,
        cancel_requested: Callable[[], bool] | None = None,
    ) -> None:
        self.verifier = verifier
        self.cancel_requested = cancel_requested or (lambda: False)

    def execute(self, request: ProcessRunRequest) -> CapabilityExecutionReceipt:
        operation_id = new_operation_id()
        workspace = resolve_workspace(request.repository)
        operation_hash = canonical_sha256(
            {"capability": CAPABILITY_ID, "request": request.model_dump(mode="json")}
        )
        source_state: dict[str, JsonValue] = {
            "workspace": str(workspace),
            "source_commit": current_commit(workspace),
            "argv": list(request.argv),
        }

        try:
            executable = resolve_executable(request.argv[0], workspace)
            cwd = resolve_cwd(workspace, request.cwd_relative)
            environment = sanitized_environment(request.environment)
        except ProcessRunError as exc:
            return self._blocked(request, operation_id, operation_hash, source_state, str(exc))

        source_state["executable"] = str(executable)
        source_state["cwd"] = str(cwd)
        changed_before = git_changed_paths(workspace)
        source_state["git_changed_before"] = sorted(changed_before)  # type: ignore[assignment]

        outcome = self._spawn(request, executable, cwd, environment)
        verified, observed, failure = self.verifier(workspace, request, outcome, changed_before)
        target_state: dict[str, JsonValue] = {**outcome, "observed": observed}
        return CapabilityExecutionReceipt(
            capability_id=CAPABILITY_ID,
            operation_id=operation_id,
            operation_hash=operation_hash,
            mission_id=request.mission_id,
            executor_identity=self.identity,
            verifier_identity=self.verifier_identity,
            request_fingerprint=request.fingerprint(),
            source_state=source_state,
            target_state=target_state,
            execution_performed=True,
            postcondition_verified=verified,
            result="PASS" if verified else "FAIL",
            failure_reason=None if verified else (failure or "Weryfikacja postcondition nie powiodła się"),
            evidence_digest=canonical_sha256({"source": source_state, "target": target_state}),
            verification_method="exit-code-plus-independent-git-worktree-reread",
            exact_assertion=(
                "Exit code mieści się w expected_exit_codes, proces nie przekroczył timeoutu ani "
                "nie został anulowany, a delta git status nie wychodzi poza zadeklarowany zakres."
            ),
        )

    def _blocked(
        self,
        request: ProcessRunRequest,
        operation_id: str,
        operation_hash: str,
        source_state: dict[str, JsonValue],
        reason: str,
    ) -> CapabilityExecutionReceipt:
        target_state: dict[str, JsonValue] = {"spawned": False}
        return CapabilityExecutionReceipt(
            capability_id=CAPABILITY_ID,
            operation_id=operation_id,
            operation_hash=operation_hash,
            mission_id=request.mission_id,
            executor_identity=self.identity,
            verifier_identity=None,
            request_fingerprint=request.fingerprint(),
            source_state=source_state,
            target_state=target_state,
            execution_performed=False,
            postcondition_verified=False,
            result="BLOCKED",
            failure_reason=reason,
            evidence_digest=canonical_sha256({"source": source_state, "target": target_state}),
            verification_method="fail-closed-policy-precondition",
            exact_assertion="Żądanie odrzucone przez politykę zanim jakikolwiek proces powstał.",
        )

    def _spawn(
        self,
        request: ProcessRunRequest,
        executable: Path,
        cwd: Path,
        environment: dict[str, str],
    ) -> dict[str, JsonValue]:
        """Run the process against temp files rather than pipes.

        Pipes would deadlock on a chatty command before the timeout ever fired,
        which would turn a bounded capability into an unbounded hang.
        """
        argv = [str(executable), *request.argv[1:]]
        deadline = time.monotonic() + request.timeout_seconds
        timed_out = False
        cancelled = False
        started = time.monotonic()
        with tempfile.TemporaryFile(mode="w+") as out, tempfile.TemporaryFile(mode="w+") as err:
            process = subprocess.Popen(  # noqa: S603 - argv only, shell=False, allowlisted executable
                argv,
                cwd=str(cwd),
                stdout=out,
                stderr=err,
                env=environment,
                shell=False,
                text=True,
                start_new_session=True,
            )
            while True:
                if process.poll() is not None:
                    break
                if self.cancel_requested():
                    cancelled = True
                    self._stop(process)
                    break
                if time.monotonic() >= deadline:
                    timed_out = True
                    self._stop(process)
                    break
                time.sleep(_POLL_INTERVAL_SECONDS)
            duration_seconds = time.monotonic() - started
            out.seek(0)
            err.seek(0)
            stdout = out.read(request.max_output_chars * 2)
            stderr = err.read(request.max_output_chars * 2)
        exit_code = process.returncode if not (timed_out or cancelled) else None
        return {
            "argv": list(request.argv),
            "cwd": str(cwd),
            "exit_code": exit_code,
            "duration_seconds": duration_seconds,
            "stdout": bounded_output(stdout, request.max_output_chars),
            "stderr": bounded_output(stderr, request.max_output_chars),
            "stdout_sha256": content_sha256(stdout.encode()),
            "stderr_sha256": content_sha256(stderr.encode()),
            "timed_out": timed_out,
            "cancelled": cancelled,
        }

    @staticmethod
    def _stop(process: subprocess.Popen[str]) -> None:
        """Terminate, then kill. A process that ignores SIGTERM does not get to
        outlive its own timeout."""
        process.terminate()
        try:
            process.wait(timeout=_TERMINATE_GRACE_SECONDS)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=_TERMINATE_GRACE_SECONDS)
