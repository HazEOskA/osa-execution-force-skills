"""Enforcement of the capability backing matrix.

The matrix exists to stop one specific lie: a skill declaring a tool it cannot
actually perform. These tests make that lie fail the suite rather than ship.
"""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from app.capability_backing import (
    Backing,
    BackingError,
    CapabilityBackingMatrix,
    capability_backing,
)
from app.runtime_v2.contracts import ExecutionMode

MATRIX = Path("registry/capability_backing.v1.yaml")


def _write(tmp_path: Path, payload: dict) -> Path:
    path = tmp_path / "backing.yaml"
    path.write_text(yaml.safe_dump(payload, allow_unicode=True), encoding="utf-8")
    return path


# A. the matrix is complete with respect to the declared catalogue -------------


def test_every_declared_tool_has_exactly_one_backing_entry():
    declared = {
        str(item["id"])
        for item in yaml.safe_load(Path("registry/tools.registry.yaml").read_text(encoding="utf-8"))["tools"]
    }
    matrix = capability_backing()
    assert set(matrix.tool_ids) == declared, (
        "Every tool the catalogue declares must state whether it is actually backed. "
        f"Missing from matrix: {sorted(declared - set(matrix.tool_ids))}; "
        f"unknown to catalogue: {sorted(set(matrix.tool_ids) - declared)}"
    )


def test_backed_and_unbacked_sets_are_the_measured_ones():
    matrix = capability_backing()
    assert matrix.backed == (
        "evidence.append",
        "git.diff",
        "git.status",
        "repository.clone_public",
        "repository.patch_apply",
        "rollback.execute",
        "tests.run",
    )
    assert matrix.unbacked == (
        "database.migrate",
        "deploy.preview",
        "deploy.production",
        "health.check",
        "metrics.read",
        "repository.write",
        "shell.run",
    )


# B. a BACKED claim must resolve to a real symbol -------------------------------


def test_every_backed_entry_resolves_to_a_real_implementation():
    matrix = capability_backing()
    for tool_id in matrix.backed:
        entry = matrix[tool_id]
        resolved = entry.resolve_implementation()
        assert resolved is not None, tool_id


def test_unbacked_entry_refuses_to_resolve_an_implementation():
    matrix = capability_backing()
    for tool_id in matrix.unbacked:
        with pytest.raises(BackingError, match="nie jest BACKED"):
            matrix[tool_id].resolve_implementation()


# C. the binding rule: no native skill may hold an unbacked tool ----------------


def test_no_native_contract_declares_an_unbacked_tool(runtime_v2):
    matrix = capability_backing()
    offenders: dict[str, list[str]] = {}
    for skill_id, contract in sorted(runtime_v2.catalog.contracts.items()):
        if contract.execution_mode is not ExecutionMode.NATIVE:
            continue
        unbacked = matrix.unbacked_among(contract.allowed_tools)
        if unbacked:
            offenders[skill_id] = unbacked
    assert offenders == {}, (
        "A native skill holding an unbacked tool in allowed_tools is a claim of "
        "executability with nothing behind it. A skill may plan around a missing "
        f"capability, but must not declare it. Offenders: {offenders}"
    )


def test_every_native_contract_declares_at_least_one_backed_tool(runtime_v2):
    matrix = capability_backing()
    for skill_id, contract in sorted(runtime_v2.catalog.contracts.items()):
        if contract.execution_mode is not ExecutionMode.NATIVE:
            continue
        assert contract.allowed_tools, f"{skill_id} declares no tools at all"
        assert all(matrix.is_backed(item) for item in contract.allowed_tools), skill_id


# D. the matrix fails closed on its own defects ---------------------------------


@pytest.mark.parametrize(
    ("payload", "match"),
    [
        ({"schema_version": "2.0", "tools": []}, "schema_version"),
        ({"schema_version": "1.0"}, "niepustej listy"),
        ({"schema_version": "1.0", "tools": []}, "niepustej listy"),
        ({"schema_version": "1.0", "tools": [{"backing": "BACKED"}]}, "pola 'id'"),
        (
            {"schema_version": "1.0", "tools": [{"id": "a.b", "backing": "MAYBE", "verification": "x"}]},
            "Nieznany backing",
        ),
        (
            {"schema_version": "1.0", "tools": [{"id": "a.b", "backing": "BACKED", "verification": "x"}]},
            "BACKED wymaga implementacji",
        ),
        (
            {
                "schema_version": "1.0",
                "tools": [
                    {
                        "id": "a.b",
                        "backing": "UNBACKED",
                        "implementation": "app.main:app",
                        "missing_reason": "x",
                    }
                ],
            },
            "UNBACKED nie może deklarować implementacji",
        ),
        (
            {
                "schema_version": "1.0",
                "tools": [{"id": "a.b", "backing": "BACKED", "implementation": "app.main:app"}],
            },
            "uzasadnienia",
        ),
        (
            {
                "schema_version": "1.0",
                "tools": [
                    {"id": "a.b", "backing": "UNBACKED", "missing_reason": "x"},
                    {"id": "a.b", "backing": "UNBACKED", "missing_reason": "y"},
                ],
            },
            "Zduplikowany",
        ),
    ],
)
def test_matrix_rejects_malformed_definitions(tmp_path, payload, match):
    with pytest.raises(BackingError, match=match):
        CapabilityBackingMatrix.load(_write(tmp_path, payload))


def test_matrix_rejects_unreadable_file(tmp_path):
    with pytest.raises(BackingError, match="Nie można odczytać"):
        CapabilityBackingMatrix.load(tmp_path / "absent.yaml")


def test_unknown_tool_lookup_fails_closed():
    with pytest.raises(BackingError, match="spoza macierzy"):
        capability_backing()["not.a.real.tool"]


def test_backed_entry_with_unresolvable_symbol_is_rejected(tmp_path):
    matrix = CapabilityBackingMatrix.load(
        _write(
            tmp_path,
            {
                "schema_version": "1.0",
                "tools": [
                    {
                        "id": "a.b",
                        "backing": "BACKED",
                        "implementation": "app.runtime_v2.engine:NoSuchSymbol",
                        "verification": "x",
                    }
                ],
            },
        )
    )
    with pytest.raises(BackingError, match="nie ma symbolu"):
        matrix["a.b"].resolve_implementation()


def test_backed_entry_with_unimportable_module_is_rejected(tmp_path):
    matrix = CapabilityBackingMatrix.load(
        _write(
            tmp_path,
            {
                "schema_version": "1.0",
                "tools": [
                    {
                        "id": "a.b",
                        "backing": "BACKED",
                        "implementation": "app.no_such_module:thing",
                        "verification": "x",
                    }
                ],
            },
        )
    )
    with pytest.raises(BackingError, match="Nie można zaimportować"):
        matrix["a.b"].resolve_implementation()


def test_malformed_implementation_reference_is_rejected(tmp_path):
    matrix = CapabilityBackingMatrix.load(
        _write(
            tmp_path,
            {
                "schema_version": "1.0",
                "tools": [
                    {"id": "a.b", "backing": "BACKED", "implementation": "no-colon", "verification": "x"}
                ],
            },
        )
    )
    with pytest.raises(BackingError, match="Niepoprawna referencja"):
        matrix["a.b"].resolve_implementation()


def test_unbacked_among_filters_only_known_unbacked_tools():
    matrix = capability_backing()
    assert matrix.unbacked_among(["evidence.append", "deploy.production", "unknown.tool"]) == [
        "deploy.production"
    ]
    assert matrix.unbacked_among([]) == []
    assert Backing("BACKED") is Backing.BACKED
