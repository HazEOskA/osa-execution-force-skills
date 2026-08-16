"""Coverage for the thin edges: process entrypoints, operator-facing CLI
translation, and the small guard clauses that only fire on malformed input.

These are short paths, but they are the ones nobody exercises by hand: a
broken `__main__` block or a swallowed adapter guard is only ever discovered
in production. Each test drives the real code path rather than asserting on
a mock's call list.
"""

from __future__ import annotations

import runpy
from pathlib import Path

import pytest

from app.adapters import BladAdaptera, GenericFilesystemAdapter
from app.capability_backing import BackingError, capability_backing
from app.polish_cli import PolskiParserArgumentow

# --- app.polish_cli ----------------------------------------------------------


def test_usage_and_help_are_translated_for_the_operator():
    parser = PolskiParserArgumentow(prog="osa-test")
    parser.add_argument("cel", help="show this help message and exit")
    parser.add_argument("--tryb", choices=["a", "b"])

    assert parser.format_usage().startswith("użycie:")
    help_text = parser.format_help()
    assert "użycie:" in help_text
    assert "argumenty pozycyjne:" in help_text
    assert "opcje:" in help_text
    assert "usage:" not in help_text


@pytest.mark.parametrize(
    ("argv", "expected_fragment"),
    [
        ([], "wymagane argumenty:"),
        (["cel", "extra"], "nierozpoznane argumenty:"),
        (["cel", "--tryb", "z"], "niepoprawny wybór:"),
        (["cel", "--tryb"], "oczekiwano jednego argumentu"),
    ],
)
def test_argument_errors_are_translated_and_exit_with_code_two(argv, expected_fragment, capsys):
    parser = PolskiParserArgumentow(prog="osa-test")
    parser.add_argument("cel")
    parser.add_argument("--tryb", choices=["a", "b"])

    with pytest.raises(SystemExit) as exit_info:
        parser.parse_args(argv)
    assert exit_info.value.code == 2
    stderr = capsys.readouterr().err
    assert "osa-test: błąd:" in stderr
    assert expected_fragment in stderr


# --- app.adapters ------------------------------------------------------------


def test_skill_path_outside_the_runtime_directory_is_refused(tmp_path: Path):
    """A well-formed skill id must still not be able to escape the runtime
    directory -- a symlink planted inside it is the realistic way that happens."""
    runtime = tmp_path / "runtime"
    runtime.mkdir()
    outside = tmp_path / "elsewhere"
    outside.mkdir()
    (runtime / "escaped-skill").symlink_to(outside, target_is_directory=True)

    adapter = GenericFilesystemAdapter(runtime)
    with pytest.raises(BladAdaptera, match="poza katalog"):
        adapter.sciezka_skilla("escaped-skill")


def test_malformed_skill_id_is_refused_before_any_path_work(tmp_path: Path):
    adapter = GenericFilesystemAdapter(tmp_path / "runtime")
    with pytest.raises(BladAdaptera, match="Niepoprawny identyfikator"):
        adapter.sciezka_skilla("nested/skill")


# --- app.capability_backing --------------------------------------------------


def test_matrix_membership_and_iteration_are_sorted_and_total():
    matrix = capability_backing()
    assert "tests.run" in matrix
    assert "definitely.not.a.tool" not in matrix
    assert list(matrix) == sorted(matrix.tool_ids)
    assert list(matrix) == list(matrix.tool_ids)
    with pytest.raises(BackingError, match="spoza macierzy"):
        matrix["definitely.not.a.tool"]


# --- process entrypoints -----------------------------------------------------


def _neutralise_side_effects(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """runpy re-executes the module, so patching the already-imported module
    object is useless. Patch the *shared* objects the fresh import will reach
    instead: alembic's command module, uvicorn, and the MCP server class."""
    import alembic.command
    import uvicorn
    from mcp.server import MCPServer

    import app.mcp_server as mcp_server

    calls: list[str] = []
    monkeypatch.setattr(alembic.command, "upgrade", lambda *a, **k: calls.append("migrate"))
    monkeypatch.setattr(uvicorn, "run", lambda *a, **k: calls.append("serve-http"))
    # Class-level covers the instance runpy builds when it re-executes the
    # module; instance-level covers the already-imported singleton that
    # app.mcp_start imports by name.
    monkeypatch.setattr(MCPServer, "run", lambda self, *a, **k: calls.append("serve-mcp"))
    monkeypatch.setattr(mcp_server.mcp, "run", lambda *a, **k: calls.append("serve-mcp"))
    return calls


def test_mcp_server_main_block_starts_the_server(monkeypatch):
    calls = _neutralise_side_effects(monkeypatch)
    runpy.run_module("app.mcp_server", run_name="__main__")
    assert calls == ["serve-mcp"]


def test_mcp_start_main_block_migrates_then_serves_stdio(monkeypatch):
    calls = _neutralise_side_effects(monkeypatch)
    runpy.run_module("app.mcp_start", run_name="__main__")
    assert calls == ["migrate", "serve-mcp"]


def test_start_main_block_migrates_then_serves_http(monkeypatch):
    calls = _neutralise_side_effects(monkeypatch)
    runpy.run_module("app.start", run_name="__main__")
    assert calls == ["migrate", "serve-http"]


def test_main_stdio_migrates_before_serving(monkeypatch):
    order: list[str] = []
    import app.mcp_server as mcp_server
    import app.mcp_start as mcp_start

    monkeypatch.setattr(mcp_start, "uruchom_migracje", lambda: order.append("migrate"))
    monkeypatch.setattr(mcp_server.mcp, "run", lambda: order.append("serve"))
    mcp_start.main_stdio()
    assert order == ["migrate", "serve"]


def test_main_http_migrates_before_serving(monkeypatch):
    order: list[str] = []
    import app.mcp_start as mcp_start

    monkeypatch.setattr(mcp_start, "uruchom_migracje", lambda: order.append("migrate"))
    monkeypatch.setattr(
        mcp_start.uvicorn, "run", lambda *args, **kwargs: order.append(("serve", kwargs["port"]))
    )
    monkeypatch.setenv("OSA_MCP_PORT", "8901")
    mcp_start.main_http()
    assert order == ["migrate", ("serve", 8901)]


def test_start_main_migrates_before_serving(monkeypatch):
    order: list[str] = []
    import app.start as start

    monkeypatch.setattr(start, "uruchom_migracje", lambda: order.append("migrate"))
    monkeypatch.setattr(start.uvicorn, "run", lambda *args, **kwargs: order.append(("serve", kwargs["host"])))
    monkeypatch.setenv("OSA_HOST", "127.0.0.1")
    start.main()
    assert order == ["migrate", ("serve", "127.0.0.1")]
