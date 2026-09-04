from __future__ import annotations

import json
import os
import subprocess
import sys
import urllib.error
import urllib.request
from collections.abc import Sequence
from pathlib import Path
from typing import Any, cast

from app.runtime_v2.code_author import CodeAuthorError, CodeAuthorWorker
from app.runtime_v2.contracts import HostActionRequest, HostActionResult, HostActionStatus
from app.runtime_v2.host_worker import (
    _GITHUB_COMPONENT,
    HostWorkerError,
    _sanitized_env,
    clone_public_repository,
    execute_patch_host_action,
)

"""External host entrypoint for OSA Agent.

Reads one mission snapshot on stdin, writes one HostActionResult on stdout.

    python -m app.runtime_v2.code_author_cli < snapshot.json

The snapshot is the canonical persisted mission RuntimeV2 already serves from
`GET /api/v2/missions/{id}`. Everything this process does is bounded by the
`pending_host_action` inside it: which repository, which commit, which scope,
which test command. Nothing here decides what work is worth doing, and nothing
here can promote its own result -- the HostActionResult it prints is CLAIMED
provenance until RuntimeV2 re-derives the Git diff and re-runs the tests on
resume.
"""

_TEST_COMMAND_FACT = "backend.platform-engineering.host_action_test_command"
_TEST_TIMEOUT_FACT = "backend.platform-engineering.host_action_test_timeout_seconds"
_SPEC_FACT = "backend.platform-engineering.spec"
# Trzy podejścia łącznie: jedno pierwsze i najwyżej dwie naprawy. Więcej to już
# nie naprawa, tylko zgadywanie na koszt kogoś innego.
_MAX_HOST_ATTEMPTS = 3
_FAILURE_TEXT_BUDGET = 4000


def read_snapshot(payload: dict[str, Any]) -> tuple[HostActionRequest, dict[str, Any], list[str], int]:
    """Pull the authorized host action out of a mission snapshot, or fail closed."""
    context = payload.get("context")
    if not isinstance(context, dict):
        raise CodeAuthorError("snapshot carries no context")

    pending = context.get("pending_host_action")
    if not isinstance(pending, dict):
        raise CodeAuthorError("mission has no pending_host_action; there is nothing authorized to do")

    request = HostActionRequest.model_validate(pending)
    facts = context.get("known_facts")
    known_facts: dict[str, Any] = facts if isinstance(facts, dict) else {}

    raw_command = known_facts.get(_TEST_COMMAND_FACT)
    test_command = (
        [str(item) for item in raw_command]
        if isinstance(raw_command, list) and raw_command
        else ["pytest", "-q"]
    )

    raw_timeout = known_facts.get(_TEST_TIMEOUT_FACT)
    timeout = int(raw_timeout) if isinstance(raw_timeout, int | float) and raw_timeout > 0 else 120

    spec = known_facts.get(_SPEC_FACT)
    return request, (spec if isinstance(spec, dict) else {}), test_command, timeout


def blocked_result(request: HostActionRequest, reason: str, detail: dict[str, Any]) -> HostActionResult:
    """A refusal that stays a refusal: FAILED, with why, and no invented work."""
    return HostActionResult(
        action_id=request.action_id,
        mission_id=request.mission_id,
        status=HostActionStatus.FAILED,
        changed_files=[],
        commands_run=[],
        test_results=[],
        host_identity="osa-host:code-author-v0.1",
        host_metadata={
            "worker_version": "0.1.0",
            "blocked_reason": reason,
            "runtime_verification_required": True,
            **detail,
        },
        attempt=request.attempt,
    )


def clone_url_for(repository: str) -> str:
    """Turn what Capital Engine derived into what the host worker accepts.

    ``deriveRepository`` resolves a source URL down to the canonical
    ``owner/repo`` slug, and that slug is what reaches HostActionRequest. The
    host worker clones only full ``https://github.com`` URLs, so the two ends
    do not meet. This restores the scheme and nothing else.

    The accepted slug shape is the host worker's own ``_GITHUB_COMPONENT``, so
    nothing is admitted here that it would not admit itself. Every other input
    is passed through untouched and rejected by ``normalize_public_github_url``
    exactly as before -- this widens no security rule.
    """
    value = repository.strip()
    if "://" in value:
        return value
    parts = value.split("/")
    if len(parts) != 2:
        return value
    owner, repo = parts
    if not (_GITHUB_COMPONENT.fullmatch(owner) and _GITHUB_COMPONENT.fullmatch(repo)):
        return value
    return f"https://github.com/{owner}/{repo}"


def describe_test_failure(result: HostActionResult) -> str:
    """The test failure, verbatim, in the form the author can act on.

    A patch can be well-formed, inside scope and still wrong: `git apply
    --check` proves nothing about whether the code runs. The only authority on
    that is the test run the host worker already performs, so its exact output
    -- command, exit code, stdout, stderr -- is what goes back to the author.
    """
    lines = ["THE PATCH APPLIED CLEANLY BUT THE TEST COMMAND FAILED."]
    for entry in result.test_results:
        command = entry.get("command")
        rendered = " ".join(str(part) for part in command) if isinstance(command, list) else str(command)
        lines.append(f"command: {rendered}")
        lines.append(f"exit_code: {entry.get('exit_code')}")
        stdout = str(entry.get("stdout") or "")
        stderr = str(entry.get("stderr") or "")
        if stdout:
            lines.append(f"stdout:\n{stdout[-_FAILURE_TEXT_BUDGET:]}")
        if stderr:
            lines.append(f"stderr:\n{stderr[-_FAILURE_TEXT_BUDGET:]}")
    lines.append(
        "Output the complete corrected diff against the ORIGINAL files shown above, "
        "not a patch on top of your previous attempt. Every function and every "
        "statement you add must have a body."
    )
    return "\n".join(lines)


def reset_workspace(repository: str | Path, base_commit: str) -> None:
    """Put the disposable clone back exactly on its base commit.

    Without this the next attempt would be a patch layered on the previous
    failed one: `git apply` would reject it against drifted context, and a
    patch that did apply would carry the broken code forward.
    """
    repo = Path(repository).expanduser().resolve()
    env = _sanitized_env(repo.parent / ".home")
    for args in (["reset", "--hard", base_commit], ["clean", "-fdx"]):
        completed = subprocess.run(
            ["git", *args], cwd=repo, env=env, capture_output=True, text=True, check=False
        )
        if completed.returncode != 0:
            raise HostWorkerError(
                f"cannot restore workspace with git {args[0]}: {completed.stderr.strip()[:300]}"
            )


def run(payload: dict[str, Any], *, workspace_root: str | Path | None = None) -> dict[str, Any]:
    request, spec, test_command, timeout = read_snapshot(payload)

    clone = clone_public_repository(
        clone_url_for(request.repository),
        workspace_root=workspace_root,
        expected_source_commit=request.expected_source_commit,
    )
    repository = str(clone["workspace"])
    base_commit = str(clone["head_sha"])

    worker = CodeAuthorWorker.from_environment()
    feedback: str | None = None
    rounds: list[dict[str, Any]] = []
    last: HostActionResult | None = None

    for attempt in range(1, _MAX_HOST_ATTEMPTS + 1):
        authored = worker.author(request, repository, spec=spec, test_command=test_command, feedback=feedback)
        if authored.status != "AUTHORED" or authored.patch is None:
            detail = authored.as_json() | {"repair_rounds": rounds}
            return blocked_result(request, authored.reason, detail).model_dump(mode="json")

        # The patch goes to the existing host worker untouched. Scope validation,
        # apply and the test run all stay where they already were.
        last = execute_patch_host_action(
            request.model_copy(update={"repository": repository}),
            authored.patch,
            test_argv=test_command,
            test_timeout_seconds=timeout,
        )
        rounds.append(
            {
                "attempt": attempt,
                "host_status": last.status.value,
                "changed_files": list(last.changed_files),
                "code_author_attempts": authored.attempts,
            }
        )
        if last.status is HostActionStatus.SUCCEEDED:
            break

        # Failure is not a result to report as work: it becomes the next
        # attempt's input, on a workspace restored to the authorized base.
        feedback = describe_test_failure(last)
        if attempt < _MAX_HOST_ATTEMPTS:
            reset_workspace(repository, base_commit)

    assert last is not None
    enriched = last.model_copy(
        update={
            "host_metadata": {
                **last.host_metadata,
                "code_author_model": worker.model,
                "code_author_attempts": rounds[-1]["code_author_attempts"],
                "code_author_changed_files": list(last.changed_files),
                "source_repository": request.repository,
                "repair_rounds": rounds,
                "base_commit": base_commit,
            }
        }
    )
    return enriched.model_dump(mode="json")


def resume_mission(payload: dict[str, Any], result: dict[str, Any]) -> dict[str, Any]:
    """Hand the host result back to RuntimeV2 so it can verify and rule.

    This process never decides the mission's outcome. It posts what it did and
    RuntimeV2 re-derives the Git diff, re-runs the tests and writes the
    evidence. Optimistic concurrency is carried by the snapshot's own version
    and execution id: a stale snapshot is rejected by the runtime, not here.
    """
    base = os.environ.get("OSA_RUNTIME_URL", "").rstrip("/")
    key = os.environ.get("OSA_RUNTIME_API_KEY", "")
    if not base or not key:
        raise CodeAuthorError("resume requires OSA_RUNTIME_URL and OSA_RUNTIME_API_KEY")

    mission_id = str(payload.get("mission_id") or "")
    version = payload.get("mission_version")
    execution_id = str(payload.get("execution_id") or "")
    if not mission_id or not isinstance(version, int) or not execution_id:
        raise CodeAuthorError(
            "snapshot lacks mission_id, mission_version or execution_id; cannot resume safely"
        )

    body = json.dumps(
        {
            "kind": "HOST_ACTION_RESULT",
            "expected_mission_version": version,
            "expected_execution_id": execution_id,
            "idempotency_key": f"code-author-{result['action_id']}-{result['attempt']}",
            "host_action_result": result,
        }
    ).encode("utf-8")

    request = urllib.request.Request(
        f"{base}/api/v2/missions/{mission_id}/resume",
        data=body,
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {key}",
            "X-OSA-Worker-ID": "osa-code-author-v0.1",
        },
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=120) as response:
        return cast("dict[str, Any]", json.loads(response.read().decode("utf-8")))


def main(argv: Sequence[str] | None = None) -> int:
    args = list(argv if argv is not None else sys.argv[1:])
    try:
        payload = json.loads(sys.stdin.read())
    except json.JSONDecodeError as exc:
        print(json.dumps({"error": f"stdin is not valid JSON: {exc}"}), file=sys.stderr)
        return 2

    try:
        result = run(payload)
        output: dict[str, Any] = {"host_action_result": result}
        if "--resume" in args:
            output["resume"] = resume_mission(payload, result)
        print(json.dumps(output, ensure_ascii=False))
    except (CodeAuthorError, HostWorkerError) as exc:
        print(json.dumps({"error": str(exc)}), file=sys.stderr)
        return 1
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")[:600]
        print(json.dumps({"error": f"resume rejected: HTTP {exc.code}: {detail}"}), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
