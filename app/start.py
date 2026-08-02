from __future__ import annotations

import os

import uvicorn
from alembic import command
from alembic.config import Config


def uruchom_migracje() -> None:
    config = Config("alembic.ini")
    database_url = os.environ.get("OSA_DATABASE_URL")
    if database_url:
        config.set_main_option("sqlalchemy.url", database_url.replace("%", "%%"))
    command.upgrade(config, "head")


def main() -> None:
    uruchom_migracje()
    uvicorn.run(
        "app.main:app",
        host=os.environ.get("OSA_HOST", "0.0.0.0"),
        port=int(os.environ.get("OSA_PORT", "8643")),
        proxy_headers=True,
        forwarded_allow_ips=os.environ.get("OSA_FORWARDED_ALLOW_IPS", "127.0.0.1"),
    )


if __name__ == "__main__":
    main()
