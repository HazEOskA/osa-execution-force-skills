"""Bounded-analysis paths that only a real, slightly awkward repository hits.

The analyses are replayed byte-for-byte during verification, so anything they
skip or refuse has to be deterministic: a tracked file that is not Python, a
tracked file that is no longer on disk, a compose service that is not a
mapping, a file that is not decodable text, a git tree with no reportable top
level. These drive each of those against real git repositories.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from app.runtime_v2.analysis import (
    AnalysisError,
    _read_text,
    _release_analysis,
    build_architecture_analysis,
    build_distributed_topology_analysis,
    git_source_snapshot,
)


def _git(repo: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-c", "user.name=OSA", "-c", "user.email=osa@example.invalid", *args],
        cwd=repo,
        check=True,
        capture_output=True,
        text=True,
    )


# --- git primitives ----------------------------------------------------------


def test_a_tree_with_no_reportable_top_level_is_refused(monkeypatch, tmp_path: Path):
    import app.runtime_v2.analysis as analysis

    monkeypatch.setattr(analysis, "git_read", lambda *args, **kwargs: None)
    with pytest.raises(AnalysisError, match="Git top-level is unavailable"):
        git_source_snapshot(str(tmp_path))


def test_a_file_that_is_not_decodable_text_is_refused_not_guessed(tmp_path: Path):
    (tmp_path / "binary.py").write_bytes(b"\xff\xfe\x00\x01 not utf-8")
    with pytest.raises(AnalysisError, match="Nie można odczytać"):
        _read_text(tmp_path, "binary.py")


def test_a_missing_file_reads_as_absent_rather_than_raising(tmp_path: Path):
    assert _read_text(tmp_path, "definitely-absent.py") is None


# --- architecture analysis ---------------------------------------------------


def test_non_python_tracked_files_under_a_module_root_are_skipped():
    """This repository tracks app/web/*.html|css|js under the `app` module root.
    They must be skipped, not parsed as Python."""
    analysis = build_architecture_analysis({"repository": ".", "requirements": ["map the module topology"]})
    modules = [item["module"] for item in analysis["modules"]]
    assert modules, "the analysis must actually find modules"
    assert all(str(item).endswith(".py") for item in modules)
    assert not any("web/" in str(item) for item in modules)


def test_a_tracked_python_file_that_is_no_longer_on_disk_is_skipped(tmp_path: Path):
    repo = tmp_path / "repo"
    (repo / "app").mkdir(parents=True)
    _git(repo, "init", "-q")
    (repo / "app" / "present.py").write_text("import app.other\n", encoding="utf-8")
    (repo / "app" / "vanished.py").write_text("import app.present\n", encoding="utf-8")
    (repo / "pyproject.toml").write_text('requires-python = ">=3.12"\n', encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "initial")
    # Tracked, but removed from the working tree: the analysis must skip it
    # rather than fail the whole mission.
    (repo / "app" / "vanished.py").unlink()

    analysis = build_architecture_analysis(
        {"repository": str(repo), "requirements": ["map the module topology"]}
    )
    modules = [str(item["module"]) for item in analysis["modules"]]
    assert "app/present.py" in modules
    assert "app/vanished.py" not in modules


# --- distributed topology ----------------------------------------------------


def test_a_compose_service_that_is_not_a_mapping_is_skipped(tmp_path: Path):
    repo = tmp_path / "compose-repo"
    repo.mkdir()
    _git(repo, "init", "-q")
    (repo / "docker-compose.yml").write_text(
        "services:\n  api:\n    image: osa/api\n  broken: null\n  also-broken: 'just a string'\n",
        encoding="utf-8",
    )
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "compose")

    analysis = build_distributed_topology_analysis({"repository": str(repo)})
    names = [str(item["service"]) for item in analysis["services"]]
    assert names == ["api"]


def test_a_repository_with_no_compose_file_is_refused_rather_than_reported_as_empty(tmp_path: Path):
    """No compose file is not the same as no services -- reporting an empty
    topology would be a guess presented as a finding."""
    repo = tmp_path / "bare-repo"
    repo.mkdir()
    _git(repo, "init", "-q")
    (repo / "README.md").write_text("bare\n", encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "bare")
    with pytest.raises(AnalysisError, match="Brak czytelnego pliku compose"):
        build_distributed_topology_analysis({"repository": str(repo)})


# --- release readiness status ladder ----------------------------------------


@pytest.mark.parametrize(
    ("requires_approval", "expected"),
    [(False, "READY"), (True, "REQUIRES_APPROVAL")],
)
def test_a_fully_backed_release_capability_set_reaches_the_top_of_the_status_ladder(
    requires_approval, expected
):
    """The shipped release skills declare unbacked deploy capabilities, so they
    can only ever report EXECUTOR_MISSING. The ladder above that rung still has
    to be right: with every required capability genuinely backed, an execution
    request resolves to READY, or to REQUIRES_APPROVAL when the tier demands
    one -- never to a silent success."""
    analysis = _release_analysis(
        {"repository": ".", "requirements": ["deploy the release to the target environment"]},
        capabilities=("tests.run", "git.status"),
        environment="preview",
        requires_approval=requires_approval,
    )
    assert analysis["execution_status"] == expected
    assert analysis["requires_approval"] is requires_approval
    assert analysis["missing_capabilities"] == []


def test_an_unbacked_release_capability_keeps_the_status_at_executor_missing():
    analysis = _release_analysis(
        {"repository": ".", "requirements": ["deploy the release to production"]},
        capabilities=("deploy.production", "tests.run"),
        environment="production",
        requires_approval=True,
    )
    assert analysis["execution_status"] == "EXECUTOR_MISSING"
    assert "deploy.production" in analysis["missing_capabilities"]


def test_a_release_analysis_without_requirements_is_refused():
    with pytest.raises(AnalysisError, match="Brak jawnych wymagań wydania"):
        _release_analysis(
            {"repository": ".", "requirements": []},
            capabilities=("tests.run",),
            environment="preview",
            requires_approval=False,
        )
