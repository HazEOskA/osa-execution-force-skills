from __future__ import annotations

import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.runtime_v2.code_author import (
    CodeAuthorError,
    CodeAuthorWorker,
    build_author_prompt,
    extract_unified_diff,
    read_scope_context,
    repository_tree,
    resolve_provider,
)
from app.runtime_v2.code_author_cli import (
    blocked_result,
    clone_url_for,
    describe_test_failure,
    read_snapshot,
    reset_workspace,
    run,
)
from app.runtime_v2.contracts import HostActionRequest, HostActionResult, HostActionStatus
from app.runtime_v2.host_worker import HostWorkerError, normalize_public_github_url


def _git(repo: Path, *args: str) -> str:
    completed = subprocess.run(["git", *args], cwd=repo, capture_output=True, text=True, check=True)
    return completed.stdout.strip()


def _fixture_repo(tmp_path: Path) -> Path:
    """A small real service with a real test suite, and a secret outside scope."""
    repo = tmp_path / "service"
    (repo / "src" / "api").mkdir(parents=True)
    (repo / "tests").mkdir(parents=True)
    _git(repo, "init")
    _git(repo, "config", "user.email", "osa-tests@example.invalid")
    _git(repo, "config", "user.name", "OSA Tests")

    # A root conftest.py puts the repository root on sys.path, so the fixture's
    # own test suite imports the package the same way a real project would.
    (repo / "conftest.py").write_text("", encoding="utf-8")
    (repo / "src" / "__init__.py").write_text("", encoding="utf-8")
    (repo / "src" / "api" / "__init__.py").write_text("", encoding="utf-8")
    (repo / "src" / "api" / "app.py").write_text(
        'VERSION = "1.4.2"\n\n\ndef health():\n    return {"status": "ok"}\n',
        encoding="utf-8",
    )
    (repo / "tests" / "test_app.py").write_text(
        'from src.api.app import health\n\n\ndef test_health():\n    assert health()["status"] == "ok"\n',
        encoding="utf-8",
    )
    # Deliberately outside the authorized scope.
    (repo / "DEPLOY_NOTES.md").write_text("internal deployment notes\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "baseline")
    return repo.resolve()


def _request(repo: Path, *, instructions: str, scope: list[str] | None = None) -> HostActionRequest:
    return HostActionRequest(
        mission_id="mission-code-author-1",
        skill_id="backend.platform-engineering",
        operation="implement_backend_change",
        repository=str(repo),
        expected_source_commit=None,
        allowed_scope=scope if scope is not None else ["src/api/"],
        instructions=instructions,
        constraints=["No modifications outside allowed_scope."],
        required_evidence=[
            "backend.platform-engineering.host_action.git_diff_scope",
            "backend.platform-engineering.host_action.tests_pass",
        ],
    )


_DETAILS_PATCH = """diff --git a/src/api/app.py b/src/api/app.py
--- a/src/api/app.py
+++ b/src/api/app.py
@@ -1,5 +1,9 @@
 VERSION = "1.4.2"


 def health():
     return {"status": "ok"}
+
+
+def health_details():
+    return {"status": "ok", "version": VERSION}
"""


def test_reads_only_the_authorized_scope(tmp_path):
    repo = _fixture_repo(tmp_path)
    files = dict(read_scope_context(repo, ["src/api/"]))
    assert "src/api/app.py" in files
    assert 'VERSION = "1.4.2"' in files["src/api/app.py"]
    # The whole repository is listed for orientation, but only scope is read.
    assert "DEPLOY_NOTES.md" not in files
    assert "tests/test_app.py" not in files
    assert "DEPLOY_NOTES.md" in repository_tree(repo)


def test_scope_that_does_not_exist_yet_is_not_an_error(tmp_path):
    repo = _fixture_repo(tmp_path)
    assert read_scope_context(repo, ["src/brand_new/"]) == []


def test_extracts_diff_from_fenced_bare_and_rejects_prose():
    fenced = "Here you go:\n```diff\n" + _DETAILS_PATCH + "```\n"
    assert extract_unified_diff(fenced).startswith("diff --git a/src/api/app.py")
    assert extract_unified_diff("preamble\n" + _DETAILS_PATCH).startswith("diff --git")
    assert extract_unified_diff(_DETAILS_PATCH).endswith("\n")
    with pytest.raises(CodeAuthorError):
        extract_unified_diff("I would add a function to app.py.")
    with pytest.raises(CodeAuthorError):
        extract_unified_diff("")


def test_prompt_is_built_from_the_request_and_differs_per_task(tmp_path):
    repo = _fixture_repo(tmp_path)
    tree = repository_tree(repo)
    files = read_scope_context(repo, ["src/api/"])

    first = build_author_prompt(
        _request(repo, instructions="Add /health/details returning the app version."),
        spec={"change_items": [{"requirement": "expose version"}]},
        test_command=["pytest", "-q"],
        tree=tree,
        files=files,
    )
    second = build_author_prompt(
        _request(repo, instructions="Add a uptime_seconds field to the health payload."),
        spec={"change_items": [{"requirement": "expose uptime"}]},
        test_command=["pytest", "-q"],
        tree=tree,
        files=files,
    )

    assert "src/api/" in first
    assert "pytest -q" in first
    assert 'VERSION = "1.4.2"' in first
    assert "expose version" in first
    assert first != second
    assert "uptime" in second and "uptime" not in first


def test_authors_a_patch_and_reports_the_files_it_changed(tmp_path):
    repo = _fixture_repo(tmp_path)
    seen: list[str] = []

    def complete(system: str, user: str) -> str:
        seen.append(user)
        return "```diff\n" + _DETAILS_PATCH + "```"

    worker = CodeAuthorWorker(complete, model="test-model")
    result = worker.author(
        _request(repo, instructions="Add /health/details returning the app version."),
        repo,
        spec={"change_items": [{"requirement": "expose version"}]},
    )

    assert result.status == "AUTHORED"
    assert result.changed_files == ["src/api/app.py"]
    assert result.attempts == 1
    assert result.patch is not None and "health_details" in result.patch
    assert len(seen) == 1
    # Authoring is a proposal only: nothing was applied to the working tree.
    assert _git(repo, "status", "--porcelain") == ""


def test_rejection_is_fed_back_and_the_second_attempt_can_succeed(tmp_path):
    repo = _fixture_repo(tmp_path)
    answers = ["I cannot show a diff here.", "```diff\n" + _DETAILS_PATCH + "```"]
    prompts: list[str] = []

    def complete(system: str, user: str) -> str:
        prompts.append(user)
        return answers[len(prompts) - 1]

    result = CodeAuthorWorker(complete, model="test-model").author(
        _request(repo, instructions="Add /health/details."), repo
    )

    assert result.status == "AUTHORED"
    assert result.attempts == 2
    assert "YOUR PREVIOUS PATCH WAS REJECTED" in prompts[1]
    assert "no `diff --git` unified diff" in prompts[1]


def test_patch_outside_authorized_scope_is_refused(tmp_path):
    repo = _fixture_repo(tmp_path)
    escaping = (
        "diff --git a/DEPLOY_NOTES.md b/DEPLOY_NOTES.md\n"
        "--- a/DEPLOY_NOTES.md\n"
        "+++ b/DEPLOY_NOTES.md\n"
        "@@ -1 +1,2 @@\n"
        " internal deployment notes\n"
        "+leaked\n"
    )

    result = CodeAuthorWorker(lambda s, u: escaping, model="test-model", max_attempts=1).author(
        _request(repo, instructions="Add /health/details."), repo
    )

    assert result.status == "BLOCKED"
    assert "allowed_scope" in result.reason
    assert result.patch is None


def test_patch_that_git_cannot_apply_is_refused(tmp_path):
    repo = _fixture_repo(tmp_path)
    wrong_context = (
        "diff --git a/src/api/app.py b/src/api/app.py\n"
        "--- a/src/api/app.py\n"
        "+++ b/src/api/app.py\n"
        "@@ -1,2 +1,3 @@\n"
        " THIS LINE IS NOT IN THE FILE\n"
        "+added\n"
    )

    result = CodeAuthorWorker(lambda s, u: wrong_context, model="test-model", max_attempts=2).author(
        _request(repo, instructions="Add /health/details."), repo
    )

    assert result.status == "BLOCKED"
    assert result.attempts == 2
    assert result.patch is None


def test_model_declining_is_reported_as_blocked_not_as_a_stub(tmp_path):
    repo = _fixture_repo(tmp_path)
    result = CodeAuthorWorker(
        lambda s, u: "NO_PATCH_POSSIBLE the change requires a database migration outside scope.",
        model="test-model",
    ).author(_request(repo, instructions="Add /health/details."), repo)

    assert result.status == "BLOCKED"
    assert "declined" in result.reason
    assert result.patch is None
    assert _git(repo, "status", "--porcelain") == ""


def test_missing_allowed_scope_blocks_before_any_model_call(tmp_path):
    repo = _fixture_repo(tmp_path)
    called: list[int] = []

    def complete(system: str, user: str) -> str:
        called.append(1)
        return _DETAILS_PATCH

    result = CodeAuthorWorker(complete, model="test-model").author(
        _request(repo, instructions="Add /health/details.", scope=[]), repo
    )

    assert result.status == "BLOCKED"
    assert result.attempts == 0
    assert called == []


def test_model_failure_is_reported_not_swallowed(tmp_path):
    repo = _fixture_repo(tmp_path)

    def boom(system: str, user: str) -> str:
        raise RuntimeError("upstream unavailable")

    result = CodeAuthorWorker(boom, model="test-model").author(
        _request(repo, instructions="Add /health/details."), repo
    )

    assert result.status == "BLOCKED"
    assert "upstream unavailable" in result.reason


def test_worker_rejects_a_nonsense_attempt_budget():
    with pytest.raises(CodeAuthorError):
        CodeAuthorWorker(lambda s, u: "", max_attempts=0)


def test_author_requires_a_real_clone(tmp_path):
    with pytest.raises(CodeAuthorError):
        CodeAuthorWorker(lambda s, u: "").author(
            _request(tmp_path / "nope", instructions="Add /health/details."), tmp_path / "nope"
        )


def _snapshot(repo: Path, instructions: str) -> dict:
    request = _request(repo, instructions=instructions)
    return {
        "context": {
            "pending_host_action": request.model_dump(mode="json"),
            "known_facts": {
                "backend.platform-engineering.host_action_test_command": ["pytest", "-q"],
                "backend.platform-engineering.host_action_test_timeout_seconds": 120,
                "backend.platform-engineering.spec": {
                    "change_items": [{"requirement": "expose the application version"}]
                },
            },
        }
    }


def test_snapshot_reader_extracts_the_authorized_action(tmp_path):
    repo = _fixture_repo(tmp_path)
    request, spec, command, timeout = read_snapshot(_snapshot(repo, "Add /health/details."))
    assert request.allowed_scope == ["src/api/"]
    assert command == ["pytest", "-q"]
    assert timeout == 120
    assert spec["change_items"][0]["requirement"] == "expose the application version"


def test_snapshot_without_pending_action_fails_closed():
    with pytest.raises(CodeAuthorError):
        read_snapshot({"context": {}})
    with pytest.raises(CodeAuthorError):
        read_snapshot({})


def test_blocked_result_is_failed_and_carries_the_reason(tmp_path):
    repo = _fixture_repo(tmp_path)
    request = _request(repo, instructions="Add /health/details.")
    result = blocked_result(request, "model declined", {"attempts": 3})
    assert result.status is HostActionStatus.FAILED
    assert result.changed_files == []
    assert result.host_metadata["blocked_reason"] == "model declined"
    assert result.host_metadata["runtime_verification_required"] is True


def test_cli_hands_the_authored_patch_to_the_existing_host_worker(tmp_path, monkeypatch):
    """The full mechanical chain: author -> scope check -> apply -> tests -> result.

    The model call is stubbed here because this suite must stay hermetic; the
    live two-task check lives in scripts/live_code_author_check.py. Everything
    after the model -- validation, apply, the real pytest run -- is real.
    """
    repo = _fixture_repo(tmp_path)

    monkeypatch.setattr(
        "app.runtime_v2.code_author_cli.clone_public_repository",
        lambda url, **kwargs: {"workspace": str(repo), "head_sha": "local", "origin": url},
    )
    monkeypatch.setattr(
        "app.runtime_v2.code_author_cli.CodeAuthorWorker.from_environment",
        classmethod(lambda cls: cls(lambda s, u: "```diff\n" + _DETAILS_PATCH + "```")),
    )

    result = run(_snapshot(repo, "Add a health_details function returning the app version."))

    assert result["status"] == "SUCCEEDED"
    assert result["changed_files"] == ["src/api/app.py"]
    assert result["test_results"][0]["status"] == "PASS"
    assert result["host_metadata"]["code_author_attempts"] == 1
    assert result["host_metadata"]["runtime_verification_required"] is True
    assert "health_details" in (repo / "src" / "api" / "app.py").read_text(encoding="utf-8")


def test_cli_reports_blocked_when_the_author_cannot_write_the_change(tmp_path, monkeypatch):
    repo = _fixture_repo(tmp_path)
    monkeypatch.setattr(
        "app.runtime_v2.code_author_cli.clone_public_repository",
        lambda url, **kwargs: {"workspace": str(repo), "head_sha": "local", "origin": url},
    )
    monkeypatch.setattr(
        "app.runtime_v2.code_author_cli.CodeAuthorWorker.from_environment",
        classmethod(lambda cls: cls(lambda s, u: "NO_PATCH_POSSIBLE not reachable in scope.")),
    )

    result = run(_snapshot(repo, "Rewrite the deployment pipeline."))

    assert result["status"] == "FAILED"
    assert result["changed_files"] == []
    assert "declined" in result["host_metadata"]["blocked_reason"]
    assert _git(repo, "status", "--porcelain") == ""


def test_source_carries_no_embedded_patch(tmp_path):
    """The author must not be able to fall back on a canned diff."""
    source = Path(__file__).resolve().parents[2] / "app" / "runtime_v2" / "code_author.py"
    text = source.read_text(encoding="utf-8")
    assert "diff --git a/" not in text.replace("`diff --git a/PATH b/PATH`", "")
    assert "@@ -" not in text


def test_provider_defaults_to_gemini_on_vertex(monkeypatch):
    monkeypatch.delenv("OSA_CODE_AUTHOR_PROVIDER", raising=False)
    monkeypatch.delenv("OSA_CODE_AUTHOR_MODEL", raising=False)
    assert resolve_provider() == ("gemini", "gemini-3.5-flash")


def test_provider_and_model_come_from_the_environment(monkeypatch):
    monkeypatch.setenv("OSA_CODE_AUTHOR_PROVIDER", "anthropic")
    monkeypatch.delenv("OSA_CODE_AUTHOR_MODEL", raising=False)
    assert resolve_provider() == ("anthropic", "claude-opus-5")

    monkeypatch.setenv("OSA_CODE_AUTHOR_MODEL", "gemini-3.5-flash")
    monkeypatch.setenv("OSA_CODE_AUTHOR_PROVIDER", "GEMINI")
    assert resolve_provider() == ("gemini", "gemini-3.5-flash")


def test_unknown_provider_is_refused_not_guessed(monkeypatch):
    monkeypatch.setenv("OSA_CODE_AUTHOR_PROVIDER", "openai")
    with pytest.raises(CodeAuthorError):
        resolve_provider()


def test_gemini_backend_requires_a_project_and_never_a_key(monkeypatch):
    monkeypatch.delenv("OSA_VERTEX_PROJECT", raising=False)
    monkeypatch.setenv("OSA_CODE_AUTHOR_PROVIDER", "gemini")
    with pytest.raises(CodeAuthorError, match="OSA_VERTEX_PROJECT"):
        CodeAuthorWorker.from_environment()


def test_gemini_backend_sends_system_and_prompt_and_returns_text(monkeypatch, tmp_path):
    """The Gemini binding is exercised against a stand-in client, not a network."""
    seen: dict[str, object] = {}

    class FakeModels:
        def generate_content(self, *, model, contents, config):
            seen["model"] = model
            seen["contents"] = contents
            seen["system"] = config.system_instruction
            seen["temperature"] = config.temperature
            return SimpleNamespace(text="```diff\n" + _DETAILS_PATCH + "```")

    class FakeClient:
        def __init__(self, **kwargs):
            seen["client_kwargs"] = kwargs
            self.models = FakeModels()

    # The real SDK stays imported; only the client constructor is replaced, so
    # this exercises the actual binding rather than a hand-made module.
    monkeypatch.setattr("google.genai.Client", FakeClient)
    monkeypatch.setenv("OSA_VERTEX_PROJECT", "proj-1")
    monkeypatch.setenv("OSA_VERTEX_REGION", "global")
    monkeypatch.setenv("OSA_CODE_AUTHOR_PROVIDER", "gemini")

    repo = _fixture_repo(tmp_path)
    worker = CodeAuthorWorker.from_environment()
    result = worker.author(_request(repo, instructions="Add /health/details."), repo)

    assert result.status == "AUTHORED"
    assert result.model == "gemini-3.5-flash"
    assert seen["model"] == "gemini-3.5-flash"
    assert seen["temperature"] == 0.0
    assert "unified diff" in str(seen["system"])
    assert "src/api/" in str(seen["contents"])
    assert seen["client_kwargs"] == {"vertexai": True, "project": "proj-1", "location": "global"}


_BROKEN_PATCH = """diff --git a/src/api/app.py b/src/api/app.py
--- a/src/api/app.py
+++ b/src/api/app.py
@@ -1,5 +1,9 @@
 VERSION = "1.4.2"


 def health():
     return {"status": "ok"}
+
+
+def validate_slot_request(line_id, slots):
+    if slots <= 0:
"""

_FIXED_PATCH = """diff --git a/src/api/app.py b/src/api/app.py
--- a/src/api/app.py
+++ b/src/api/app.py
@@ -1,5 +1,10 @@
 VERSION = "1.4.2"


 def health():
     return {"status": "ok"}
+
+
+def validate_slot_request(line_id, slots):
+    if slots <= 0:
+        raise ValueError("slots must be positive")
"""


def test_failed_tests_are_fed_back_and_the_repair_attempt_succeeds(tmp_path, monkeypatch):
    """The whole point: a patch that applies but breaks the tests gets repaired.

    Nothing is stubbed after the model: the broken patch is really applied, the
    real pytest really fails, the workspace is really reset, and the second
    patch is applied to the restored base.
    """
    repo = _fixture_repo(tmp_path)
    base = _git(repo, "rev-parse", "HEAD")
    prompts: list[str] = []
    answers = [_BROKEN_PATCH, _FIXED_PATCH]

    monkeypatch.setattr(
        "app.runtime_v2.code_author_cli.clone_public_repository",
        lambda url, **kwargs: {"workspace": str(repo), "head_sha": base, "origin": url},
    )
    monkeypatch.setattr(
        "app.runtime_v2.code_author_cli.CodeAuthorWorker.from_environment",
        classmethod(
            lambda cls: cls(
                lambda system, user: (prompts.append(user), answers[len(prompts) - 1])[1],
                model="test-model",
            )
        ),
    )

    result = run(_snapshot(repo, "Add validate_slot_request rejecting non-positive slots."))

    assert result["status"] == "SUCCEEDED"
    assert len(prompts) == 2
    # The second prompt carries the real failure, not a generic hint.
    assert "THE PATCH APPLIED CLEANLY BUT THE TEST COMMAND FAILED." in prompts[1]
    assert "exit_code: 2" in prompts[1]
    assert "IndentationError" in prompts[1]
    rounds = result["host_metadata"]["repair_rounds"]
    assert [entry["host_status"] for entry in rounds] == ["FAILED", "SUCCEEDED"]
    assert result["host_metadata"]["base_commit"] == base
    # The repair was applied to the restored base, not stacked on the broken one.
    assert 'raise ValueError("slots must be positive")' in (repo / "src" / "api" / "app.py").read_text(
        encoding="utf-8"
    )


def test_repair_loop_gives_up_without_claiming_success(tmp_path, monkeypatch):
    repo = _fixture_repo(tmp_path)
    base = _git(repo, "rev-parse", "HEAD")
    calls: list[int] = []

    monkeypatch.setattr(
        "app.runtime_v2.code_author_cli.clone_public_repository",
        lambda url, **kwargs: {"workspace": str(repo), "head_sha": base, "origin": url},
    )
    monkeypatch.setattr(
        "app.runtime_v2.code_author_cli.CodeAuthorWorker.from_environment",
        classmethod(
            lambda cls: cls(lambda system, user: (calls.append(1), _BROKEN_PATCH)[1], model="test-model")
        ),
    )

    result = run(_snapshot(repo, "Add validate_slot_request."))

    assert result["status"] == "FAILED"
    assert len(result["host_metadata"]["repair_rounds"]) == 3
    assert all(entry["host_status"] == "FAILED" for entry in result["host_metadata"]["repair_rounds"])


def test_workspace_reset_restores_the_authorized_base(tmp_path):
    repo = _fixture_repo(tmp_path)
    base = _git(repo, "rev-parse", "HEAD")
    (repo / "src" / "api" / "app.py").write_text("broken", encoding="utf-8")
    (repo / "src" / "api" / "stray.py").write_text("leftover", encoding="utf-8")

    reset_workspace(repo, base)

    assert _git(repo, "status", "--porcelain") == ""
    assert _git(repo, "rev-parse", "HEAD") == base
    assert not (repo / "src" / "api" / "stray.py").exists()
    assert 'VERSION = "1.4.2"' in (repo / "src" / "api" / "app.py").read_text(encoding="utf-8")


def test_failure_description_carries_the_real_command_and_output():
    result = HostActionResult(
        action_id="a1",
        mission_id="m1",
        status=HostActionStatus.FAILED,
        test_results=[
            {
                "command": ["pytest", "-q"],
                "exit_code": 2,
                "stdout": "IndentationError: expected an indented block",
                "stderr": "",
            }
        ],
        host_identity="osa-host:code-author-v0.1",
    )
    text = describe_test_failure(result)
    assert "command: pytest -q" in text
    assert "exit_code: 2" in text
    assert "IndentationError" in text
    assert "must have a body" in text


def test_canonical_owner_repo_slug_becomes_a_clonable_url():
    """Capital Engine derives `owner/repo`; the host worker clones only URLs."""
    assert clone_url_for("HazEOskA/osa-agent-e2e-fixture") == (
        "https://github.com/HazEOskA/osa-agent-e2e-fixture"
    )
    assert clone_url_for("  owner/repo  ") == "https://github.com/owner/repo"
    # Both forms end up at the same canonical clone URL the host worker accepts.
    assert normalize_public_github_url(
        clone_url_for("HazEOskA/osa-agent-e2e-fixture")
    ) == normalize_public_github_url("https://github.com/HazEOskA/osa-agent-e2e-fixture")


def test_full_github_url_passes_through_untouched():
    for url in (
        "https://github.com/HazEOskA/osa-agent-e2e-fixture",
        "https://github.com/owner/repo.git",
    ):
        assert clone_url_for(url) == url


def test_normalization_widens_no_security_rule():
    """Anything the host worker would refuse still reaches it unchanged."""
    refused = [
        "git@github.com:owner/repo.git",
        "https://gitlab.com/owner/repo",
        "https://token@github.com/owner/repo",
        "owner/repo/extra",
        "../../etc/passwd",
        "owner/../repo",
        "",
    ]
    for value in refused:
        assert clone_url_for(value) == value.strip()
        with pytest.raises(HostWorkerError):
            normalize_public_github_url(clone_url_for(value))
