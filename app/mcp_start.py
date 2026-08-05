from __future__ import annotations

import os

import uvicorn


def main() -> None:
    uvicorn.run(
        "app.mcp_server:app",
        host=os.environ.get("OSA_MCP_BIND_HOST", "127.0.0.1"),
        port=int(os.environ.get("OSA_MCP_PORT", "8644")),
        proxy_headers=True,
        forwarded_allow_ips=os.environ.get("OSA_FORWARDED_ALLOW_IPS", "127.0.0.1"),
    )


if __name__ == "__main__":
    main()
