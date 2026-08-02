from __future__ import annotations

import app.start as start


def test_start_najpierw_migruje_potem_uruchamia_serwer(monkeypatch):
    calls = []
    monkeypatch.setattr(start, "uruchom_migracje", lambda: calls.append("migracja"))
    monkeypatch.setattr(start.uvicorn, "run", lambda *args, **kwargs: calls.append((args, kwargs)))
    monkeypatch.setenv("OSA_HOST", "127.0.0.1")
    monkeypatch.setenv("OSA_PORT", "8765")
    start.main()
    assert calls[0] == "migracja"
    assert calls[1][0] == ("app.main:app",)
    assert calls[1][1]["host"] == "127.0.0.1"
    assert calls[1][1]["port"] == 8765


def test_start_przekazuje_url_do_alembic(monkeypatch):
    values = {}

    class FakeConfig:
        def __init__(self, path):
            values["path"] = path

        def set_main_option(self, key, value):
            values[key] = value

    monkeypatch.setattr(start, "Config", FakeConfig)
    monkeypatch.setattr(start.command, "upgrade", lambda config, revision: values.update(revision=revision))
    monkeypatch.setenv("OSA_DATABASE_URL", "postgresql+psycopg://osa:p%40ss@db/osa")
    start.uruchom_migracje()
    assert values == {
        "path": "alembic.ini",
        "sqlalchemy.url": "postgresql+psycopg://osa:p%%40ss@db/osa",
        "revision": "head",
    }
