from __future__ import annotations

import json
import os
import re
import subprocess
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from app.runtime_v2.contracts import HostActionRequest
from app.runtime_v2.host_worker import (
    HostWorkerError,
    _safe_patch_path,
    _sanitized_env,
    validate_unified_patch,
)

__all__ = [
    "CodeAuthorError",
    "CodeAuthorResult",
    "CodeAuthorWorker",
    "Completion",
    "build_author_prompt",
    "resolve_provider",
    "extract_unified_diff",
    "read_scope_context",
]


class CodeAuthorError(ValueError):
    """Fail-closed error raised by the code author worker."""


#: The model call, isolated behind one callable so the authoring loop is
#: testable without a network and so the provider can be swapped without
#: touching the loop. ``(system, user) -> assistant text``.
Completion = Callable[[str, str], str]

# Gemini na Vertex AI jest domyślnym backendem produkcyjnym: uwierzytelnia się
# kontem usługi kontenera, więc nie wymaga żadnego sekretu. Claude zostaje jako
# opcjonalny provider i nie jest potrzebny, żeby OSA działało.
_DEFAULT_PROVIDER = "gemini"
_DEFAULT_MODEL_BY_PROVIDER = {
    "gemini": "gemini-3.5-flash",
    "anthropic": "claude-opus-5",
}
_MAX_FILE_BYTES = 60_000
_MAX_CONTEXT_BYTES = 400_000
_MAX_TREE_ENTRIES = 400
_SKIP_DIR_PARTS = {".git", "node_modules", "__pycache__", ".venv", "dist", "build"}
_BINARY_SNIFF = b"\x00"


@dataclass(frozen=True)
class CodeAuthorResult:
    """What the author produced, and nothing it did not.

    ``AUTHORED`` means a unified diff exists that already passed the same
    scope validation and the same ``git apply --check`` that RuntimeV2 will run
    again later. It is still only a proposal: the patch is returned, never
    applied here and never pushed. ``BLOCKED`` means no valid patch was
    produced -- there is deliberately no third outcome, because a stub patch
    would be a fabricated claim of work.
    """

    status: Literal["AUTHORED", "BLOCKED"]
    patch: str | None
    reason: str
    model: str
    attempts: int
    changed_files: list[str] = field(default_factory=list)

    def as_json(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "reason": self.reason,
            "model": self.model,
            "attempts": self.attempts,
            "changed_files": list(self.changed_files),
            "patch_present": self.patch is not None,
        }


def _is_probably_text(path: Path) -> bool:
    try:
        head = path.open("rb").read(4096)
    except OSError:
        return False
    return _BINARY_SNIFF not in head


def _scope_roots(repository: Path, allowed_scope: Sequence[str]) -> list[Path]:
    roots: list[Path] = []
    for raw in allowed_scope:
        candidate = repository / _safe_patch_path(raw).rstrip("/")
        # A scope may name a directory that does not exist yet: the change can
        # legitimately create it. Such a scope simply contributes no context.
        if candidate.exists():
            roots.append(candidate)
    return roots


def repository_tree(repository: Path, limit: int = _MAX_TREE_ENTRIES) -> list[str]:
    """Repository layout as Git itself sees it, for orientation only."""
    env = _sanitized_env(repository.parent / ".home")
    try:
        listing = subprocess.run(
            ["git", "ls-files"],
            cwd=repository,
            env=env,
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        ).stdout
    except (OSError, subprocess.SubprocessError) as exc:
        raise CodeAuthorError(f"cannot list repository files: {exc}") from exc
    entries = [line for line in listing.splitlines() if line.strip()]
    return sorted(entries)[:limit]


def read_scope_context(repository: str | Path, allowed_scope: Sequence[str]) -> list[tuple[str, str]]:
    """Read the files the author is authorized to change.

    Only the authorized scope is read. Reading the whole repository would hand
    the model context the economic authorization never covered, and would make
    the prompt grow without bound on any real project.
    """
    repo = Path(repository).expanduser().resolve()
    if not repo.is_dir():
        raise CodeAuthorError("repository path does not exist")

    collected: list[tuple[str, str]] = []
    budget = _MAX_CONTEXT_BYTES
    for root in _scope_roots(repo, allowed_scope):
        candidates = sorted(root.rglob("*")) if root.is_dir() else [root]
        for item in candidates:
            if not item.is_file():
                continue
            if _SKIP_DIR_PARTS & set(item.relative_to(repo).parts):
                continue
            if not _is_probably_text(item):
                continue
            try:
                text = item.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                continue
            if len(text.encode("utf-8")) > _MAX_FILE_BYTES:
                text = text[:_MAX_FILE_BYTES] + "\n... [obcięte]\n"
            cost = len(text.encode("utf-8"))
            if cost > budget:
                break
            budget -= cost
            collected.append((item.relative_to(repo).as_posix(), text))
    return collected


_DIFF_FENCE = re.compile(r"```(?:diff|patch)?\s*\n(.*?)```", re.DOTALL)


def extract_unified_diff(text: str) -> str:
    """Pull the unified diff out of a model response, or fail closed.

    Accepts a fenced block or a bare diff. Anything before the first
    ``diff --git`` is prose and is dropped; anything that contains no
    ``diff --git`` at all is not a patch and is rejected rather than guessed at.
    """
    if not isinstance(text, str) or not text.strip():
        raise CodeAuthorError("model returned an empty response")

    candidates: list[str] = [block for block in _DIFF_FENCE.findall(text)]
    candidates.append(text)
    for candidate in candidates:
        marker = candidate.find("diff --git ")
        if marker == -1:
            continue
        patch = candidate[marker:].rstrip()
        # git apply requires the patch to end with a newline.
        return patch + "\n"
    raise CodeAuthorError("model response contains no `diff --git` unified diff")


_SYSTEM_PROMPT = """You are the code author for OSA Agent.

You receive one authorized change request and the current contents of the files
you are allowed to touch. You return exactly one unified diff that implements
the change. You never push, never commit and never run anything: your only
output is the patch.

The patch is applied by a separate worker with `git apply --index
--whitespace=error`, after being validated against a fixed contract. A patch
that violates the contract is rejected outright, so the contract is not advice:

1. Output ONE unified diff and nothing else. No prose, no explanation.
2. Every file header must be exactly `diff --git a/PATH b/PATH` with the same
   PATH on both sides, unquoted. Renames and file moves are rejected.
3. Every PATH must be inside the authorized scope. A path outside it is
   rejected and the whole change is discarded.
4. No binary patches, no symlinks, no submodules.
5. For a new file, use the standard form:
   `diff --git a/PATH b/PATH`, `new file mode 100644`, `--- /dev/null`,
   `+++ b/PATH`, then the hunk.
6. Hunk headers and line counts must be correct. Context lines must match the
   given file contents byte for byte, including indentation.
7. No trailing whitespace on any added line.

If the change cannot be implemented within the authorized scope, output the
single line NO_PATCH_POSSIBLE followed by one sentence explaining why. Never
invent a placeholder change to appear productive."""


def build_author_prompt(
    request: HostActionRequest,
    *,
    spec: dict[str, Any] | None,
    test_command: Sequence[str],
    tree: Sequence[str],
    files: Sequence[tuple[str, str]],
    previous_error: str | None = None,
) -> str:
    """The whole task, stated once, from the authorized request only."""
    parts: list[str] = []
    parts.append(f"REPOSITORY: {request.repository}")
    if request.expected_source_commit:
        parts.append(f"BASE COMMIT: {request.expected_source_commit}")
    parts.append(f"AUTHORIZED SCOPE (nothing outside this): {', '.join(request.allowed_scope)}")
    parts.append(f"TEST COMMAND (must exit 0): {' '.join(test_command)}")
    parts.append(f"\nTASK:\n{request.instructions}")

    if request.constraints:
        parts.append("\nCONSTRAINTS:\n" + "\n".join(f"- {item}" for item in request.constraints))

    change_items = (spec or {}).get("change_items")
    if isinstance(change_items, list) and change_items:
        rendered = json.dumps(change_items, ensure_ascii=False, indent=2)
        parts.append(f"\nCHANGE ITEMS (implement exactly these):\n{rendered}")

    if request.required_evidence:
        parts.append(
            "\nACCEPTANCE CRITERIA (checked mechanically after apply):\n"
            + "\n".join(f"- {item}" for item in request.required_evidence)
        )

    if tree:
        parts.append("\nREPOSITORY FILES:\n" + "\n".join(tree))

    if files:
        rendered_files = []
        for path, text in files:
            rendered_files.append(f"--- FILE: {path} ---\n{text}")
        parts.append("\nCURRENT CONTENTS OF FILES IN SCOPE:\n" + "\n".join(rendered_files))
    else:
        parts.append(
            "\nCURRENT CONTENTS OF FILES IN SCOPE:\n(the authorized scope is empty; you are creating it)"
        )

    if previous_error:
        parts.append(
            "\nYOUR PREVIOUS PATCH WAS REJECTED. Fix exactly this and output the corrected "
            f"full diff:\n{previous_error}"
        )

    parts.append("\nOutput the unified diff now.")
    return "\n".join(parts)


def _git_apply_check(repository: Path, patch: str, timeout_seconds: int = 60) -> None:
    env = _sanitized_env(repository.parent / ".home")
    result = subprocess.run(
        ["git", "apply", "--check", "--whitespace=error-all", "-"],
        cwd=repository,
        env=env,
        input=patch,
        capture_output=True,
        text=True,
        timeout=timeout_seconds,
        check=False,
    )
    if result.returncode != 0:
        raise CodeAuthorError(f"git apply --check rejected the patch: {result.stderr.strip()[:600]}")


class CodeAuthorWorker:
    """The missing link: specification in, real unified diff out.

    This worker is the only component in OSA that writes code. It does not
    decide whether the work is worth doing (Capital Engine did), it does not
    decide whether the patch is acceptable (RuntimeV2 does, by re-deriving the
    Git diff and re-running the tests), and it cannot promote its own output to
    anything more than a proposal.
    """

    def __init__(
        self,
        complete: Completion,
        *,
        model: str = "unspecified",
        max_attempts: int = 3,
    ) -> None:
        if max_attempts < 1:
            raise CodeAuthorError("max_attempts must be at least 1")
        self._complete = complete
        self._model = model
        self._max_attempts = max_attempts

    @property
    def model(self) -> str:
        """Which model actually authored, for the evidence trail."""
        return self._model

    @classmethod
    def from_environment(cls, *, model: str | None = None, max_attempts: int = 3) -> CodeAuthorWorker:
        """Build a worker against the backend this host is configured for.

        The provider and model come from the environment so the same image runs
        on either backend without a code change. Nothing here falls back to a
        second provider on failure: a backend that does not answer is BLOCKED,
        not silently swapped for another one.
        """
        provider, resolved = resolve_provider()
        chosen = model or resolved
        return cls(_resolve_completion(provider, chosen), model=chosen, max_attempts=max_attempts)

    def author(
        self,
        request: HostActionRequest,
        workspace: str | Path,
        *,
        spec: dict[str, Any] | None = None,
        test_command: Sequence[str] | None = None,
        feedback: str | None = None,
    ) -> CodeAuthorResult:
        """Author one patch proposal.

        ``feedback`` seeds the same rejection channel the internal retry loop
        uses, so a real test failure from a previous attempt reaches the model
        exactly like a malformed-patch rejection does. There is no second
        feedback system.
        """
        repository = Path(workspace).expanduser().resolve()
        if not repository.is_dir():
            raise CodeAuthorError("code author requires an existing local clone")
        if not request.allowed_scope:
            return CodeAuthorResult(
                status="BLOCKED",
                patch=None,
                reason="host action carries no allowed_scope; there is no authorized place to write",
                model=self._model,
                attempts=0,
            )

        command = list(test_command or ["pytest", "-q"])
        tree = repository_tree(repository)
        files = read_scope_context(repository, request.allowed_scope)
        previous_error: str | None = feedback
        last_reason = "model produced no valid patch"

        for attempt in range(1, self._max_attempts + 1):
            prompt = build_author_prompt(
                request,
                spec=spec,
                test_command=command,
                tree=tree,
                files=files,
                previous_error=previous_error,
            )
            try:
                answer = self._complete(_SYSTEM_PROMPT, prompt)
            except Exception as exc:  # noqa: BLE001 - provider errors are data here
                return CodeAuthorResult(
                    status="BLOCKED",
                    patch=None,
                    reason=f"model call failed: {type(exc).__name__}: {exc}"[:500],
                    model=self._model,
                    attempts=attempt,
                )

            if "NO_PATCH_POSSIBLE" in answer:
                return CodeAuthorResult(
                    status="BLOCKED",
                    patch=None,
                    reason=f"model declined the task: {answer.strip()[:400]}",
                    model=self._model,
                    attempts=attempt,
                )

            try:
                patch = extract_unified_diff(answer)
                changed = validate_unified_patch(patch, list(request.allowed_scope))
                _git_apply_check(repository, patch)
            except (CodeAuthorError, HostWorkerError, subprocess.SubprocessError) as exc:
                previous_error = str(exc)[:800]
                last_reason = previous_error
                continue

            return CodeAuthorResult(
                status="AUTHORED",
                patch=patch,
                reason=f"patch validated against allowed_scope and git apply --check on attempt {attempt}",
                model=self._model,
                attempts=attempt,
                changed_files=changed,
            )

        return CodeAuthorResult(
            status="BLOCKED",
            patch=None,
            reason=f"no valid patch after {self._max_attempts} attempts; last rejection: {last_reason}",
            model=self._model,
            attempts=self._max_attempts,
        )


def resolve_provider() -> tuple[str, str]:
    """Which backend and which model this host is configured to author with."""
    provider = os.environ.get("OSA_CODE_AUTHOR_PROVIDER", "").strip().lower() or _DEFAULT_PROVIDER
    if provider not in _DEFAULT_MODEL_BY_PROVIDER:
        raise CodeAuthorError(
            f"unknown code author provider {provider!r}; "
            f"supported: {', '.join(sorted(_DEFAULT_MODEL_BY_PROVIDER))}"
        )
    model = os.environ.get("OSA_CODE_AUTHOR_MODEL", "").strip() or _DEFAULT_MODEL_BY_PROVIDER[provider]
    return provider, model


def _resolve_completion(provider: str, model: str) -> Completion:
    """Bind the configured backend, or fail closed with what is missing."""
    if provider == "gemini":
        return _gemini_completion(model)
    if provider == "anthropic":
        return _anthropic_completion(model)
    raise CodeAuthorError(f"unknown code author provider {provider!r}")


def _gemini_completion(model: str) -> Completion:
    """Gemini on Vertex AI — the production backend.

    Authentication is the container's own service account through ADC: no API
    key, no new secret. Vertex is the only supported path here precisely
    because a key would be one.
    """
    try:
        from google import genai
        from google.genai import types as genai_types
    except ImportError as exc:  # pragma: no cover - dependency is declared
        raise CodeAuthorError("the google-genai SDK is not installed; the code author cannot run") from exc

    project = os.environ.get("OSA_VERTEX_PROJECT", "").strip()
    region = os.environ.get("OSA_VERTEX_REGION", "").strip() or "global"
    if not project:
        raise CodeAuthorError(
            "no Gemini backend configured: set OSA_VERTEX_PROJECT "
            "(service-account auth through ADC, no secret)"
        )

    client = genai.Client(vertexai=True, project=project, location=region)

    def complete(system: str, user: str) -> str:
        response = client.models.generate_content(
            model=model,
            contents=user,
            config=genai_types.GenerateContentConfig(
                system_instruction=system,
                # A whole-file diff needs room; a truncated patch is a rejected
                # patch, and the retry loop would only burn another attempt.
                max_output_tokens=32_000,
                # Deterministic authoring: the diff must match the given file
                # contents byte for byte, which is not a creative task.
                temperature=0.0,
            ),
        )
        text = response.text
        if not text:
            raise CodeAuthorError("Gemini returned no text content")
        return text

    return complete


def _anthropic_completion(model: str) -> Completion:
    """Claude — optional, kept working, never required for OSA to run."""
    try:
        import anthropic
    except ImportError as exc:
        raise CodeAuthorError("the anthropic SDK is not installed; the code author cannot run") from exc

    project = os.environ.get("OSA_VERTEX_PROJECT", "").strip()
    region = os.environ.get("OSA_VERTEX_REGION", "").strip()
    if project and region:
        client: Any = anthropic.AnthropicVertex(project_id=project, region=region)
    elif os.environ.get("ANTHROPIC_API_KEY", "").strip():
        client = anthropic.Anthropic()
    else:
        raise CodeAuthorError(
            "no Claude backend configured: set OSA_VERTEX_PROJECT and OSA_VERTEX_REGION "
            "(service-account auth, no secret) or ANTHROPIC_API_KEY"
        )

    def complete(system: str, user: str) -> str:
        # Streaming because a whole-file diff can be long, and a long
        # non-streaming request risks an HTTP timeout rather than an answer.
        with client.messages.stream(
            model=model,
            max_tokens=32_000,
            system=system,
            thinking={"type": "adaptive"},
            output_config={"effort": "xhigh"},
            messages=[{"role": "user", "content": user}],
        ) as stream:
            message = stream.get_final_message()
        if getattr(message, "stop_reason", None) == "refusal":
            raise CodeAuthorError("model refused the request")
        return "".join(block.text for block in message.content if getattr(block, "type", None) == "text")

    return complete
