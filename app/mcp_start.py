from __future__ import annotations

import os

import uvicorn

from app.start import uruchom_migracje


def main_stdio() -> None:
    uruchom_migracje()
    from app.mcp_server import mcp

    mcp.run()


def main_http() -> None:
    uruchom_migracje()
    uvicorn.run(
        "app.mcp_server:app",
        host=os.environ.get("OSA_MCP_BIND_HOST", "0.0.0.0"),
        port=int(os.environ.get("PORT") or os.environ.get("OSA_MCP_PORT", "8080")),
        proxy_headers=True,
        forwarded_allow_ips=os.environ.get("OSA_FORWARDED_ALLOW_IPS", "127.0.0.1"),
    )


if __name__ == "__main__":
    main_stdio()
