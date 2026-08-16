"""The registry guards that only a malformed package tree can reach.

A registry that compiles is the precondition for everything else in the
runtime, so its refusals are load-bearing: a duplicated skill identity, a
dependency graph that revisits a node, a skill that both forbids and rolls
back the same tool, a manifest naming a tool the catalogue does not declare,
and a package whose recorded checksum no longer matches its bytes.
"""

from __future__ import annotations

import re
import shutil
from pathlib import Path

import pytest
import yaml

from app.registry_compiler import (
    RegistryError,
    compile_registry,
    oblicz_checksum_pakietu,
    zbuduj_pakiet,
)


@pytest.fixture
def workspace(tmp_path: Path) -> Path:
    root = tmp_path / "workspace"
    (root / "registry").mkdir(parents=True)
    for name in ("skills.registry.yaml", "tools.registry.yaml"):
        shutil.copy(Path("registry") / name, root / "registry" / name)
    shutil.copytree(Path("skills"), root / "skills")
    return root


def _compile(workspace: Path):
    return compile_registry(
        directory=workspace / "registry",
        skills_directory=workspace / "skills",
        require_packages=True,
    )


def _restamp(package: Path) -> None:
    manifest_path = package / "manifest.yaml"
    manifest_path.write_text(
        re.sub(
            r'(?m)^(checksum_pakietu:\s*)["\']?[0-9a-f]{64}["\']?\s*$',
            rf'\g<1>"{oblicz_checksum_pakietu(package)}"',
            manifest_path.read_text(encoding="utf-8"),
        ),
        encoding="utf-8",
    )


def _edit_manifest(package: Path, **changes) -> None:
    manifest_path = package / "manifest.yaml"
    manifest = yaml.safe_load(manifest_path.read_text(encoding="utf-8"))
    manifest.update(changes)
    manifest_path.write_text(yaml.safe_dump(manifest, allow_unicode=True), encoding="utf-8")
    _restamp(package)


def test_two_packages_claiming_the_same_skill_identity_are_refused(workspace: Path):
    """`tools.capability-broker` sorts after `testing.strategy`, so the clone is
    the second package read and the duplicate-identity guard is what fires."""
    source = workspace / "skills" / "testing.strategy"
    clone = workspace / "skills" / "tools.capability-broker"
    shutil.rmtree(clone)
    shutil.copytree(source, clone)
    with pytest.raises(RegistryError, match="Zduplikowany manifest skilla"):
        _compile(workspace)


def test_a_manifest_naming_a_tool_outside_the_catalogue_is_refused(workspace: Path):
    package = workspace / "skills" / "testing.strategy"
    _edit_manifest(package, narzedzia=["definitely.not.a.tool"])
    with pytest.raises(RegistryError, match="Nieznane narzędzia manifestu"):
        _compile(workspace)


def test_a_skill_that_both_forbids_and_rolls_back_a_tool_is_refused(workspace: Path):
    registry_path = workspace / "registry" / "skills.registry.yaml"
    registry = yaml.safe_load(registry_path.read_text(encoding="utf-8"))
    entry = next(item for item in registry["skills"] if item["id"] == "testing.strategy")
    entry["forbidden"] = ["deploy.production"]
    entry["rollback"] = ["deploy.production"]
    registry_path.write_text(yaml.safe_dump(registry, allow_unicode=True), encoding="utf-8")
    with pytest.raises(RegistryError, match="Konflikt forbidden/rollback"):
        _compile(workspace)


def test_a_dependency_reached_twice_is_visited_once(workspace: Path):
    """A diamond dependency must compile: the second arrival at an already
    validated node returns instead of re-walking (or reporting a false cycle)."""
    registry_path = workspace / "registry" / "skills.registry.yaml"
    registry = yaml.safe_load(registry_path.read_text(encoding="utf-8"))
    for skill_id, dependencies in (
        ("audit.anti-shortcut", ["testing.strategy"]),
        ("professional.handover", ["testing.strategy", "audit.anti-shortcut"]),
    ):
        package = workspace / "skills" / skill_id
        _edit_manifest(package, zaleznosci=dependencies)
        entry = next(item for item in registry["skills"] if item["id"] == skill_id)
        entry.setdefault("tools", entry.get("tools", []))
    registry_path.write_text(yaml.safe_dump(registry, allow_unicode=True), encoding="utf-8")
    compiled = _compile(workspace)
    assert set(compiled.skills) >= {"testing.strategy", "audit.anti-shortcut", "professional.handover"}


def test_a_package_whose_checksum_no_longer_matches_cannot_be_built(workspace: Path):
    package = workspace / "skills" / "testing.strategy"
    (package / "SKILL.md").write_text("# tampered after stamping\n", encoding="utf-8")
    with pytest.raises(RegistryError, match="Nie można pakować skilla z błędnym checksumem"):
        zbuduj_pakiet("testing.strategy", workspace / "skills")


def test_a_faithfully_stamped_package_builds(workspace: Path):
    archive, digest = zbuduj_pakiet("testing.strategy", workspace / "skills")
    assert archive[:2] == b"PK"
    assert len(digest) == 64
