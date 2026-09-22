from __future__ import annotations

import os
import re
import subprocess
import tempfile
from pathlib import Path, PurePosixPath
from typing import TypedDict
from urllib.parse import urlsplit
from uuid import uuid4

from app.runtime_v2.contracts import HostActionRequest, HostActionResult, HostActionStatus
from app.runtime_v2.engine import JsonValue, TestsRunError, tests_run


class HostWorkerError(ValueError):
    """Fail-closed error raised by the external bounty host worker."""


class PatchApplyResult(TypedDict):
    repository: str
    changed_files: list[str]
    diff_stat: str
    patch_sha256: str
    status: str


_MAX_PATCH_BYTES = 1_000_000
_GITHUB_COMPONENT = re.compile(r"^[A-Za-z0-9_.-]+$")
_FORBIDDEN_PATCH_MARKERS = (
    "GIT binary patch",
    "Binary files ",
    "new file mode 120000",
    "old mode 120000",
    "new mode 160000",
    "old mode 160000",
)


def normalize_public_github_url(repository_url: str) -> str:
    """Return a canonical HTTPS GitHub clone URL or fail closed.

    No SSH, user-info, query string, fragment, enterprise host or arbitrary
    redirect target is accepted. The worker is intentionally public-GitHub-only
    in v0.1 so no repository credential can leak into an untrusted target.
    """
    value = repository_url.strip()
    parsed = urlsplit(value)
    if parsed.scheme != "https" or parsed.hostname != "github.com":
        raise HostWorkerError("repository.clone_public accepts only https://github.com repositories")
    if parsed.username or parsed.password or parsed.port or parsed.query or parsed.fragment:
        raise HostWorkerError("repository URL may not contain credentials, port, query or fragment")
    parts = [part for part in parsed.path.split("/") if part]
    if len(parts) != 2:
        raise HostWorkerError("repository URL must identify exactly owner/repository")
    owner, repo = parts
    if repo.endswith(".git"):
        repo = repo[:-4]
    valid_components = _GITHUB_COMPONENT.fullmatch(owner) and _GITHUB_COMPONENT.fullmatch(repo)
    if not owner or not repo or not valid_components:
        raise HostWorkerError("repository owner/name contains unsupported characters")
    if owner in {".", ".."} or repo in {".", ".."}:
        raise HostWorkerError("invalid repository owner/name")
    return f"https://github.com/{owner}/{repo}.git"


def _sanitized_env(home: Path) -> dict[str, str]:
    return {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "HOME": str(home),
        "XDG_CONFIG_HOME": str(home / ".config"),
        "LANG": "C.UTF-8",
        "LC_ALL": "C.UTF-8",
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_ASKPASS": "/bin/false",
        "GIT_CONFIG_NOSYSTEM": "1",
        "PYTHONDONTWRITEBYTECODE": "1",
        "CI": "1",
        "GIT_AUTHOR_NAME": "OSA Execution Force",
        "GIT_AUTHOR_EMAIL": "osa-worker@example.invalid",
        "GIT_COMMITTER_NAME": "OSA Execution Force",
        "GIT_COMMITTER_EMAIL": "osa-worker@example.invalid",
    }


def _run_git(
    repository: Path | None,
    args: list[str],
    *,
    env: dict[str, str],
    stdin: str | None = None,
    timeout: int = 120,
) -> subprocess.CompletedProcess[str]:
    command = [
        "git",
        "-c",
        "credential.helper=",
        "-c",
        "core.askPass=",
        "-c",
        "http.version=HTTP/1.1",
        "-c",
        "protocol.version=1",
        *args,
    ]
    completed = subprocess.run(
        command,
        cwd=repository,
        input=stdin,
        capture_output=True,
        text=True,
        check=False,
        timeout=timeout,
        env=env,
        shell=False,
    )
    if completed.returncode != 0:
        detail = completed.stderr.strip() or completed.stdout.strip() or str(completed.returncode)
        raise HostWorkerError(f"git command failed: {args[0] if args else 'git'}: {detail}")
    return completed


def _git_output(repository: Path, args: list[str], *, env: dict[str, str]) -> str:
    return _run_git(repository, args, env=env).stdout.strip()


def clone_public_repository(
    repository_url: str,
    *,
    workspace_root: str | Path | None = None,
    expected_source_commit: str | None = None,
    timeout_seconds: int = 180,
) -> dict[str, JsonValue]:
    """Clone one public GitHub repository into a fresh credential-free workspace.

    The returned workspace is deliberately disposable. The function never reads
    a GitHub token, never invokes a shell and never clones into a caller-supplied
    existing directory.
    """
    canonical = normalize_public_github_url(repository_url)
    if workspace_root is None:
        root = Path(tempfile.mkdtemp(prefix="osa-bounty-worker-"))
    else:
        root = Path(workspace_root).expanduser().resolve()
        root.mkdir(parents=True, exist_ok=True)
    home = root / ".home"
    home.mkdir(parents=True, exist_ok=True)
    env = _sanitized_env(home)

    repo_slug = canonical.removesuffix(".git").split("github.com/", 1)[1].replace("/", "-")
    target = root / f"repo-{repo_slug}-{uuid4().hex[:10]}"
    if target.exists():
        raise HostWorkerError("fresh clone target unexpectedly already exists")

    _run_git(
        None,
        ["clone", "--no-tags", "--depth=1", "--filter=blob:none", canonical, str(target)],
        env=env,
        timeout=timeout_seconds,
    )
    if expected_source_commit:
        head = _git_output(target, ["rev-parse", "HEAD"], env=env)
        if head != expected_source_commit:
            _run_git(
                target,
                ["fetch", "--no-tags", "--depth=1", "origin", expected_source_commit],
                env=env,
                timeout=timeout_seconds,
            )
            _run_git(target, ["checkout", "--detach", expected_source_commit], env=env)

    origin = _git_output(target, ["remote", "get-url", "origin"], env=env)
    if normalize_public_github_url(origin) != canonical:
        raise HostWorkerError("cloned repository origin does not match requested source")
    head = _git_output(target, ["rev-parse", "HEAD"], env=env)
    status = _git_output(target, ["status", "--porcelain"], env=env)
    if status:
        raise HostWorkerError("fresh clone is unexpectedly dirty")
    return {
        "workspace": str(target),
        "origin": canonical,
        "head_sha": head,
        "branch": _git_output(target, ["branch", "--show-current"], env=env) or "DETACHED",
        "credential_mode": "NONE_PUBLIC_GITHUB_ONLY",
    }


def _safe_patch_path(value: str) -> str:
    path = value.strip()
    if path.startswith("a/") or path.startswith("b/"):
        path = path[2:]
    pure = PurePosixPath(path)
    if path in {"", "."} or pure.is_absolute() or ".." in pure.parts or ".git" in pure.parts:
        raise HostWorkerError(f"unsafe patch path: {value!r}")
    return pure.as_posix()


def _path_within_scope(path: str, allowed_scope: list[str]) -> bool:
    if not allowed_scope:
        return False
    for raw_scope in allowed_scope:
        scope = _safe_patch_path(raw_scope).rstrip("/")
        if path == scope or path.startswith(scope + "/"):
            return True
    return False


def validate_unified_patch(patch: str, allowed_scope: list[str]) -> list[str]:
    if not isinstance(patch, str) or not patch.strip():
        raise HostWorkerError("repository.patch_apply requires a non-empty unified diff")
    if len(patch.encode("utf-8")) > _MAX_PATCH_BYTES:
        raise HostWorkerError("patch exceeds v0.1 size limit")
    if any(marker in patch for marker in _FORBIDDEN_PATCH_MARKERS):
        raise HostWorkerError("binary, symlink and submodule patches are not supported")
    if not allowed_scope:
        raise HostWorkerError("patch application requires an explicit non-empty allowed_scope")

    changed: set[str] = set()
    for line in patch.splitlines():
        if not line.startswith("diff --git "):
            continue
        parts = line.split(" ")
        if len(parts) != 4 or not parts[2].startswith("a/") or not parts[3].startswith("b/"):
            raise HostWorkerError("v0.1 accepts only standard unquoted diff --git paths")
        left = _safe_patch_path(parts[2])
        right = _safe_patch_path(parts[3])
        if left != right:
            raise HostWorkerError("renames are not supported by repository.patch_apply v0.1")
        changed.add(right)

    if not changed:
        raise HostWorkerError("patch contains no diff --git file entries")
    out_of_scope = sorted(path for path in changed if not _path_within_scope(path, allowed_scope))
    if out_of_scope:
        raise HostWorkerError(f"patch violates allowed_scope: {out_of_scope}")
    return sorted(changed)


def _changed_files(repository: Path, *, env: dict[str, str]) -> list[str]:
    status = _git_output(repository, ["status", "--porcelain"], env=env)
    changed: set[str] = set()
    for line in status.splitlines():
        if not line.strip():
            continue
        raw = line[3:].split(" -> ")[-1].strip()
        if raw:
            changed.add(_safe_patch_path(raw))
    return sorted(changed)


def apply_unified_patch(
    repository: str | Path,
    patch: str,
    *,
    allowed_scope: list[str],
    timeout_seconds: int = 60,
) -> PatchApplyResult:
    """Apply an agent-produced patch inside one already-cloned repository.

    This capability is intentionally narrower than repository.write: it cannot
    address arbitrary filesystem paths, cannot invoke a shell, cannot apply
    binary/symlink/submodule changes and refuses to run without explicit scope.
    """
    repo = Path(repository).expanduser().resolve()
    if not repo.is_dir():
        raise HostWorkerError("repository path does not exist")
    home = repo.parent / ".home"
    home.mkdir(parents=True, exist_ok=True)
    env = _sanitized_env(home)
    top_level = Path(_git_output(repo, ["rev-parse", "--show-toplevel"], env=env)).resolve()
    if top_level != repo:
        raise HostWorkerError("repository.patch_apply requires the repository top-level")
    if _git_output(repo, ["status", "--porcelain"], env=env):
        raise HostWorkerError("repository.patch_apply requires a clean working tree")

    declared = validate_unified_patch(patch, allowed_scope)
    _run_git(
        repo,
        ["apply", "--check", "--whitespace=error-all", "-"],
        env=env,
        stdin=patch,
        timeout=timeout_seconds,
    )
    _run_git(
        repo,
        ["apply", "--index", "--whitespace=error", "-"],
        env=env,
        stdin=patch,
        timeout=timeout_seconds,
    )
    actual = _changed_files(repo, env=env)
    if actual != declared:
        raise HostWorkerError(f"patch changed-file set drift: declared={declared}, actual={actual}")
    if any(not _path_within_scope(path, allowed_scope) for path in actual):
        raise HostWorkerError("post-apply changed files escaped allowed_scope")
    return {
        "repository": str(repo),
        "changed_files": actual,
        "diff_stat": _git_output(repo, ["diff", "--cached", "--stat"], env=env),
        "patch_sha256": __import__("hashlib").sha256(patch.encode("utf-8")).hexdigest(),
        "status": "APPLIED",
    }


def execute_patch_host_action(
    request: HostActionRequest,
    patch: str,
    *,
    test_argv: list[str],
    test_timeout_seconds: int = 120,
) -> HostActionResult:
    """Execute one already-approved HostActionRequest on its local workspace.

    The host result is still only CLAIMED provenance. RuntimeV2 must resume the
    mission and independently re-derive the Git diff and re-run tests before the
    mission can become PASS.
    """
    repository = Path(request.repository).expanduser().resolve()
    if not repository.is_dir():
        raise HostWorkerError("host action repository is not a local cloned workspace")
    home = repository.parent / ".home"
    home.mkdir(parents=True, exist_ok=True)
    env = _sanitized_env(home)
    source_before = _git_output(repository, ["rev-parse", "HEAD"], env=env)
    if request.expected_source_commit and source_before != request.expected_source_commit:
        raise HostWorkerError("host action source commit drift")

    apply_result = apply_unified_patch(repository, patch, allowed_scope=request.allowed_scope)
    try:
        test_result = tests_run(
            str(repository),
            list(test_argv),
            timeout_seconds=test_timeout_seconds,
        )
    except TestsRunError as exc:
        test_result = {
            "command": list(test_argv),
            "cwd": str(repository),
            "exit_code": None,
            "duration_seconds": 0.0,
            "stdout": "",
            "stderr": str(exc),
            "status": "FAIL",
            "timed_out": False,
        }

    succeeded = test_result.get("status") == "PASS"
    if succeeded:
        _run_git(
            repository,
            ["commit", "-m", f"osa: host action {request.action_id}"],
            env=env,
        )
    source_after = _git_output(repository, ["rev-parse", "HEAD"], env=env)
    return HostActionResult(
        action_id=request.action_id,
        mission_id=request.mission_id,
        status=HostActionStatus.SUCCEEDED if succeeded else HostActionStatus.FAILED,
        changed_files=list(apply_result["changed_files"]),
        commands_run=[
            "git apply --check --whitespace=error-all -",
            "git apply --index --whitespace=error -",
            " ".join(test_argv),
            *(
                [f"git commit -m osa: host action {request.action_id}"]
                if succeeded
                else []
            ),
        ],
        test_results=[dict(test_result)],
        source_commit_before=source_before,
        source_commit_after=source_after,
        host_identity="osa-host:bounty-worker-v0.1",
        host_metadata={
            "worker_version": "0.1.0",
            "patch_sha256": apply_result["patch_sha256"],
            "diff_stat": apply_result["diff_stat"],
            "credential_mode": "SANITIZED_ENV_NO_REPO_TOKEN",
            "runtime_verification_required": True,
            "result_commit_created": succeeded,
        },
        attempt=request.attempt,
    )
