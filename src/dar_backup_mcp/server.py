# SPDX-FileCopyrightText: 2027-2027 Per Jensen
# SPDX-License-Identifier: GPL-3.0-or-later

import argparse
import asyncio
import os
from typing import Annotated, Any

from hypercorn.asyncio import serve
from hypercorn.config import Config
from mcp.server.mcpserver import Context, MCPServer
from mcp.server.transport_security import TransportSecuritySettings
from mcp_types import ToolAnnotations
from pydantic import Field

from dar_backup_mcp.archives import (
    MAX_BACKUP_DEFINITION_LENGTH,
    ArchiveListing,
    BackupType,
    discover_archives,
    validate_archive_filters,
)
from dar_backup_mcp.config import CONFIG_FILE_ENV_VAR, ConfigError, load_config
from dar_backup_mcp.definitions import (
    BackupDefinitionsListing,
    build_backup_definitions_listing,
    list_backup_definition_names,
)
from dar_backup_mcp.validation import (
    DEFAULT_LIST_LIMIT,
    DEFAULT_MAX_DIR_ENTRIES,
    MAX_DIR_ENTRIES_UPPER_BOUND,
    MAX_LIST_LIMIT,
    validate_limit,
    validate_offset,
)

MAX_DIR_ENTRIES_ENV_VAR = "DAR_BACKUP_MCP_MAX_DIR_ENTRIES"
DEBUG_TOOLS_ENV_VAR = "DAR_BACKUP_MCP_ENABLE_DEBUG_TOOLS"
READ_ONLY_TOOL_ANNOTATIONS = ToolAnnotations(
    read_only_hint=True,
    idempotent_hint=True,
    open_world_hint=False,
)

mcp = MCPServer(
    "dar-backup",
    version="0.1.0",
    instructions=(
        "Use this server to inspect Disk Archive (dar) backups managed by "
        "dar-backup. Each backup definition produces archives named "
        "<backup_definition>_<FULL|DIFF|INCR>_<YYYY-MM-DD>; use "
        "list_backup_definitions to discover valid names, then list_archives "
        "with backup_definition and backup_type filters."
    ),
)


@mcp.tool(annotations=READ_ONLY_TOOL_ANNOTATIONS)
def ping() -> str:
    """Health check tool to verify MCP HTTP/2 connectivity."""
    return "pong"


def _debug_tools_enabled() -> bool:
    """Return True when the optional debug tools are enabled."""
    return os.environ.get(DEBUG_TOOLS_ENV_VAR, "0").strip().lower() in (
        "1",
        "true",
        "yes",
    )


def _read_backup_definitions_sync() -> list[str]:
    """Load configuration and scan BACKUP.D_DIR from a worker thread."""
    config = load_config()
    max_entries = _resolve_max_dir_entries()
    return list_backup_definition_names(
        config.backup_d_dir,
        max_entries=max_entries,
    )


async def _read_backup_definitions() -> list[str]:
    """Read configured backup definitions without blocking the event loop."""
    return await asyncio.to_thread(_read_backup_definitions_sync)


@mcp.resource(
    uri="dar://backup-definitions",
    name="configured backup definitions",
    description="Names of configured dar-backup backup definitions.",
    mime_type="application/json",
)
async def backup_definitions_resource() -> list[str]:
    """Return configured backup definition names from BACKUP.D_DIR."""
    return await _read_backup_definitions()


@mcp.tool(annotations=READ_ONLY_TOOL_ANNOTATIONS)
async def list_backup_definitions(
    limit: Annotated[
        int,
        Field(
            description="Maximum number of backup definitions to return.",
            ge=1,
            le=MAX_LIST_LIMIT,
        ),
    ] = DEFAULT_LIST_LIMIT,
    offset: Annotated[
        int,
        Field(description="Number of backup definitions to skip.", ge=0),
    ] = 0,
) -> BackupDefinitionsListing:
    """List configured backup definitions in BACKUP.D_DIR."""
    limit = validate_limit(limit)
    offset = validate_offset(offset)
    names = await _read_backup_definitions()
    return build_backup_definitions_listing(
        names,
        limit=limit,
        offset=offset,
    )


if _debug_tools_enabled():

    @mcp.tool(annotations=READ_ONLY_TOOL_ANNOTATIONS)
    async def stream_test(
        ctx: Context,
        steps: Annotated[
            int,
            Field(description="Number of progress steps.", ge=1, le=20),
        ] = 3,
        delay: Annotated[
            float,
            Field(description="Seconds between progress steps.", ge=0.0, le=5.0),
        ] = 0.2,
    ) -> str:
        """Emit incremental progress notifications to prove unbuffered HTTP/2 streaming."""
        for step in range(1, steps + 1):
            await ctx.report_progress(
                step, total=steps, message=f"Step {step} of {steps}"
            )
            await asyncio.sleep(delay)
        return "Streaming complete"


def _list_archives_sync(
    *,
    backup_definition: str | None,
    backup_type: BackupType | None,
    limit: int,
    offset: int,
    max_entries: int,
) -> ArchiveListing:
    """Load configuration and discover archives from a worker thread."""
    config = load_config()
    return discover_archives(
        config.backup_dir,
        backup_definition=backup_definition,
        backup_type=backup_type,
        limit=limit,
        offset=offset,
        max_entries=max_entries,
    )


@mcp.tool(annotations=READ_ONLY_TOOL_ANNOTATIONS)
async def list_archives(
    backup_definition: Annotated[
        str | None,
        Field(
            description="Only return archives for this backup definition.",
            max_length=MAX_BACKUP_DEFINITION_LENGTH,
        ),
    ] = None,
    backup_type: Annotated[
        BackupType | None,
        Field(description="Only return FULL, DIFF, or INCR archives."),
    ] = None,
    limit: Annotated[
        int,
        Field(
            description="Maximum number of archives to return.",
            ge=1,
            le=MAX_LIST_LIMIT,
        ),
    ] = DEFAULT_LIST_LIMIT,
    offset: Annotated[
        int,
        Field(description="Number of archives to skip.", ge=0),
    ] = 0,
) -> ArchiveListing:
    """List available dar archives in the configured BACKUP_DIR."""
    backup_definition, backup_type = validate_archive_filters(
        backup_definition,
        backup_type,
    )
    limit = validate_limit(limit)
    offset = validate_offset(offset)
    max_entries = _resolve_max_dir_entries()
    return await asyncio.to_thread(
        _list_archives_sync,
        backup_definition=backup_definition,
        backup_type=backup_type,
        limit=limit,
        offset=offset,
        max_entries=max_entries,
    )


def _resolve_max_dir_entries() -> int:
    """Resolve the per-call directory entry limit from the environment."""
    raw = os.environ.get(MAX_DIR_ENTRIES_ENV_VAR, "")
    if not raw.strip():
        return DEFAULT_MAX_DIR_ENTRIES
    try:
        max_entries = int(raw)
    except ValueError as exc:
        raise ValueError(f"{MAX_DIR_ENTRIES_ENV_VAR} must be an integer") from exc
    if not 1 <= max_entries <= MAX_DIR_ENTRIES_UPPER_BOUND:
        raise ValueError(
            f"{MAX_DIR_ENTRIES_ENV_VAR} must be between 1 and "
            f"{MAX_DIR_ENTRIES_UPPER_BOUND}"
        )
    return max_entries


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


def create_app() -> Any:
    """Build the ASGI application from the current environment settings."""
    return mcp.streamable_http_app(
        stateless_http=True,
        transport_security=_build_transport_security(),
    )


# ASGI application for Hypercorn (serves Streamable HTTP at /mcp)
app = create_app()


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
        default=os.environ.get("DAR_BACKUP_MCP_PORT", "8000"),
        help="Port to bind (default: 8000).",
    )
    return parser


def main() -> None:
    """Start the MCP server over HTTP/2 (h2c) via Hypercorn."""
    parser = _build_arg_parser()
    args = parser.parse_args()
    try:
        port = int(args.port)
    except ValueError:
        parser.error("--port must be an integer between 1 and 65535")
    if not 1 <= port <= 65535:
        parser.error("--port must be between 1 and 65535")
    if args.config_file:
        os.environ[CONFIG_FILE_ENV_VAR] = os.path.expanduser(args.config_file)

    try:
        load_config(args.config_file)
    except ConfigError as exc:
        parser.error(str(exc))

    config = Config()
    config.bind = [f"{args.host}:{port}"]
    asyncio.run(serve(app, config))
