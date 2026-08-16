from pathlib import Path

import yaml


def test_dockerfile_ma_migracje_healthcheck_i_kontrolowany_start():
    source = Path("Dockerfile").read_text(encoding="utf-8")
    assert "COPY migrations ./migrations" in source
    assert "HEALTHCHECK" in source
    assert 'CMD ["python", "-m", "app.start"]' in source
    assert "curl" not in source


def test_workflow_ma_wszystkie_lokalnie_weryfikowalne_bramy():
    source = Path(".github/workflows/ci.yml").read_text(encoding="utf-8")
    required = [
        "validate-registry",
        "ruff check",
        "ruff format",
        "mypy app",
        "compileall",
        "cov-fail-under=100",
        "test_polish_language_lock.py",
        "alembic upgrade head",
        "docker build",
        "trivy-action",
        "raport-health.json",
        "upload-artifact",
    ]
    assert all(value in source for value in required)


def test_compose_produkcyjny_wymaga_postgresql_i_sekretow():
    value = yaml.safe_load(Path("docker-compose.production.yml").read_text(encoding="utf-8"))
    services = value["services"]
    assert services["postgres"]["healthcheck"]
    environment = services["api"]["environment"]
    assert environment["OSA_ENVIRONMENT"] == "production"
    assert str(environment["OSA_DATABASE_URL"]).startswith("postgresql+psycopg://")
    assert "Ustaw OSA_ACTIONS_API_KEY" in environment["OSA_ACTIONS_API_KEY"]
    assert "Ustaw OSA_APPROVAL_SIGNING_SECRET" in environment["OSA_APPROVAL_SIGNING_SECRET"]
