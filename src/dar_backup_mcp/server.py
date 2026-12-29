# SPDX-FileCopyrightText: 2027-2027 Per Jensen
# SPDX-License-Identifier: GPL-3.0-or-later

import asyncio
import os

from hypercorn.asyncio import serve
from hypercorn.config import Config
from mcp.server.mcpserver import Context, MCPServer
from mcp.server.transport_security import TransportSecuritySettings

mcp = MCPServer("dar-backup", version="0.1.0")


@mcp.tool()
def ping() -> str:
    """Health check tool to verify MCP HTTP/2 connectivity."""
    return "pong"


@mcp.tool()
async def stream_test(ctx: Context, steps: int = 3, delay: float = 0.2) -> str:
    """Emit incremental progress notifications to prove unbuffered HTTP/2 streaming."""
    for step in range(1, steps + 1):
        await ctx.report_progress(step, total=steps, message=f"Step {step} of {steps}")
        await asyncio.sleep(delay)
    return "Streaming complete"


def _build_transport_security() -> TransportSecuritySettings:
    """Allow localhost by default plus any comma-separated hosts in MCP_ALLOWED_HOSTS."""
    allowed_hosts = ["127.0.0.1:*", "localhost:*", "[::1]:*"]
    extra_hosts = os.environ.get("MCP_ALLOWED_HOSTS", "")
    if extra_hosts:
        allowed_hosts.extend(h.strip() for h in extra_hosts.split(",") if h.strip())
    return TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=allowed_hosts,
    )


# ASGI application for Hypercorn (serves Streamable HTTP at /mcp)
app = mcp.streamable_http_app(
    stateless_http=False,
    transport_security=_build_transport_security(),
)


def main() -> None:
    """Start the MCP server over HTTP/2 (h2c) via Hypercorn."""
    config = Config()
    config.bind = ["127.0.0.1:8000"]
    asyncio.run(serve(app, config))

