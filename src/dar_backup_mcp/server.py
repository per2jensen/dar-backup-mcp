# SPDX-FileCopyrightText: 2027-2027 Per Jensen
# SPDX-License-Identifier: GPL-3.0-or-later

import argparse
import asyncio
import os
from typing import Annotated

from hypercorn.asyncio import serve
from hypercorn.config import Config
from mcp.server.mcpserver import Context, MCPServer
from mcp.server.transport_security import TransportSecuritySettings
from mcp_types import ToolAnnotations
from pydantic import Field

from dar_backup_mcp.archives import ArchiveListing, BackupType, discover_archives
from dar_backup_mcp.config import CONFIG_FILE_ENV_VAR, load_config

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


@mcp.tool(annotations=ToolAnnotations(read_only_hint=True))
async def list_archives(
    definition: Annotated[
        str | None,
        Field(description="Only return archives for this backup definition."),
    ] = None,
    backup_type: Annotated[
        BackupType | None,
        Field(description="Only return FULL, DIFF, or INCR archives."),
    ] = None,
    limit: Annotated[
        int,
        Field(description="Maximum number of archives to return.", ge=1, le=100),
    ] = 20,
    offset: Annotated[
        int,
        Field(description="Number of archives to skip.", ge=0),
    ] = 0,
) -> ArchiveListing:
    """List available dar archives in the configured BACKUP_DIR."""
    config = load_config()
    return await asyncio.to_thread(
        discover_archives,
        config.backup_dir,
        definition=definition,
        backup_type=backup_type,
        limit=limit,
        offset=offset,
    )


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


def _build_arg_parser() -> argparse.ArgumentParser:
    """Build the server CLI argument parser."""
    parser = argparse.ArgumentParser(
        prog="dar-backup-mcp",
        description="MCP server for inspecting dar-backup archives over Streamable HTTP.",
    )
    parser.add_argument(
        "--config-file",
        default=None,
        help=(
            "Path to dar-backup.conf "
            f"(default: ${CONFIG_FILE_ENV_VAR} or ~/.config/dar-backup/dar-backup.conf)"
        ),
    )
    parser.add_argument(
        "--host",
        default=os.environ.get("DAR_BACKUP_MCP_HOST", "127.0.0.1"),
        help="Host interface to bind (default: 127.0.0.1).",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=int(os.environ.get("DAR_BACKUP_MCP_PORT", "8000")),
        help="Port to bind (default: 8000).",
    )
    return parser


def main() -> None:
    """Start the MCP server over HTTP/2 (h2c) via Hypercorn."""
    parser = _build_arg_parser()
    args = parser.parse_args()
    if not 1 <= args.port <= 65535:
        parser.error("--port must be between 1 and 65535")
    if args.config_file:
        os.environ[CONFIG_FILE_ENV_VAR] = os.path.expanduser(args.config_file)

    config = Config()
    config.bind = [f"{args.host}:{args.port}"]
    asyncio.run(serve(app, config))
