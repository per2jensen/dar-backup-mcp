# SPDX-FileCopyrightText: 2027-2027 Per Jensen
# SPDX-License-Identifier: GPL-3.0-or-later

import argparse
import asyncio
import logging
from typing import Annotated, Any

from hypercorn.asyncio import serve
from hypercorn.config import Config
from mcp.server.mcpserver import Context, MCPServer
from mcp.server.transport_security import TransportSecuritySettings
from mcp_types import ToolAnnotations
from pydantic import Field

from dar_backup_mcp import __about__ as about
from dar_backup_mcp.archive_listing import ArchiveContentsListing
from dar_backup_mcp.archive_listing import list_archive_contents as run_archive_listing
from dar_backup_mcp.archives import (
    MAX_ARCHIVE_NAME_LENGTH,
    MAX_BACKUP_DEFINITION_LENGTH,
    ArchiveListing,
    BackupType,
    discover_archives,
    validate_archive_filters,
    validate_archive_name,
)
from dar_backup_mcp.config import (
    ConfigError,
    DarBackupConfig,
    load_config,
    set_effective_config_file,
)
from dar_backup_mcp.definitions import (
    BackupDefinitionContents,
    BackupDefinitionsListing,
    build_backup_definitions_listing,
    list_backup_definition_names,
    read_backup_definition_contents,
    validate_backup_definition_name,
)
from dar_backup_mcp.environment import (
    CONFIG_FILE_ENV_VAR,
    MAX_ARCHIVE_LISTING_CHARS_ENV_VAR,
    MAX_DEFINITION_CONTENT_BYTES_ENV_VAR,
    MAX_DIR_ENTRIES_ENV_VAR,
    AppEnvironment,
)
from dar_backup_mcp.validation import (
    DEFAULT_LIST_LIMIT,
    DEFAULT_MAX_ARCHIVE_LISTING_CHARS,
    DEFAULT_MAX_DEFINITION_CONTENT_BYTES,
    DEFAULT_MAX_DIR_ENTRIES,
    MAX_ARCHIVE_FILTER_LENGTH,
    MAX_ARCHIVE_LISTING_CHARS_UPPER_BOUND,
    MAX_DEFINITION_CONTENT_BYTES_UPPER_BOUND,
    MAX_DIR_ENTRIES_UPPER_BOUND,
    MAX_LIST_LIMIT,
    validate_limit,
    validate_offset,
)

PACKAGE_LOGGER_NAME = "dar_backup_mcp"

logger = logging.getLogger(__name__)

READ_ONLY_TOOL_ANNOTATIONS = ToolAnnotations(
    read_only_hint=True,
    idempotent_hint=True,
    open_world_hint=False,
)

mcp = MCPServer(
    "dar-backup",
    version=about.__version__,
    instructions=(
        "Use this server to inspect Disk Archive (dar) backups managed by "
        "dar-backup. Each backup definition produces archives named "
        "<backup_definition>_<FULL|DIFF|INCR>_<YYYY-MM-DD>. Use "
        "list_backup_definitions (also available as the "
        "dar://backup-definitions resource) to discover valid names, "
        "list_archives with backup_definition and backup_type filters, "
        "read_backup_definition to fetch a definition's contents, and "
        "list_archive_contents with an optional literal filter to inspect "
        "one archive's entries. Use ping to verify the server is reachable."
    ),
)


@mcp.tool(annotations=READ_ONLY_TOOL_ANNOTATIONS)
def ping() -> str:
    """Health check that confirms the dar-backup MCP server is reachable."""
    return "pong"


def _debug_tools_enabled() -> bool:
    """Return True when the optional debug tools are enabled."""
    value = AppEnvironment.from_environ().enable_debug_tools
    return value.strip().lower() in (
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


def _read_backup_definition_sync(
    backup_definition: str,
    max_content_bytes: int,
) -> BackupDefinitionContents:
    """Load configuration and read one definition from a worker thread."""
    config = load_config()
    return read_backup_definition_contents(
        config.backup_d_dir,
        backup_definition,
        max_content_bytes=max_content_bytes,
    )


@mcp.tool(annotations=READ_ONLY_TOOL_ANNOTATIONS)
async def read_backup_definition(
    backup_definition: Annotated[
        str,
        Field(
            description="Backup definition name returned by list_backup_definitions.",
            min_length=1,
            max_length=MAX_BACKUP_DEFINITION_LENGTH,
        ),
    ],
) -> BackupDefinitionContents:
    """Read the contents of one backup definition from BACKUP.D_DIR."""
    backup_definition = validate_backup_definition_name(backup_definition)
    max_content_bytes = _resolve_max_definition_content_bytes()
    return await asyncio.to_thread(
        _read_backup_definition_sync,
        backup_definition,
        max_content_bytes,
    )


def _list_archive_contents_sync(
    name: str,
    max_listing_chars: int,
    filter_text: str | None,
) -> ArchiveContentsListing:
    """Load configuration and run dar -l on one archive from a worker thread."""
    config = load_config()
    return run_archive_listing(
        config.backup_dir,
        name,
        max_listing_chars=max_listing_chars,
        filter_text=filter_text,
    )


@mcp.tool(annotations=READ_ONLY_TOOL_ANNOTATIONS)
async def list_archive_contents(
    name: Annotated[
        str,
        Field(
            description="Archive name returned by list_archives.",
            min_length=1,
            max_length=MAX_ARCHIVE_NAME_LENGTH,
        ),
    ],
    filter: Annotated[
        str | None,
        Field(
            description="Literal substring filter; regular expression characters "
            "are matched literally.",
            max_length=MAX_ARCHIVE_FILTER_LENGTH,
        ),
    ] = None,
) -> ArchiveContentsListing:
    """List one dar archive's contents with dar -l, capped by character count."""
    name = validate_archive_name(name)
    if filter is not None:
        if not isinstance(filter, str):
            raise TypeError("filter must be a string")
        if len(filter) > MAX_ARCHIVE_FILTER_LENGTH:
            raise ValueError(
                f"filter must be at most {MAX_ARCHIVE_FILTER_LENGTH} characters"
            )
        if not filter:
            filter = None
    max_listing_chars = _resolve_max_archive_listing_chars()
    return await asyncio.to_thread(
        _list_archive_contents_sync,
        name,
        max_listing_chars,
        filter,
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
    raw = AppEnvironment.from_environ().max_dir_entries or ""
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


def _resolve_max_definition_content_bytes() -> int:
    """Resolve the backup definition content cap from the environment."""
    raw = AppEnvironment.from_environ().max_definition_content_bytes or ""
    if not raw.strip():
        return DEFAULT_MAX_DEFINITION_CONTENT_BYTES
    try:
        max_content_bytes = int(raw)
    except ValueError as exc:
        raise ValueError(
            f"{MAX_DEFINITION_CONTENT_BYTES_ENV_VAR} must be an integer"
        ) from exc
    if not 1 <= max_content_bytes <= MAX_DEFINITION_CONTENT_BYTES_UPPER_BOUND:
        raise ValueError(
            f"{MAX_DEFINITION_CONTENT_BYTES_ENV_VAR} must be between 1 and "
            f"{MAX_DEFINITION_CONTENT_BYTES_UPPER_BOUND}"
        )
    return max_content_bytes


def _resolve_max_archive_listing_chars() -> int:
    """Resolve the archive listing character cap from the environment."""
    raw = AppEnvironment.from_environ().max_archive_listing_chars or ""
    if not raw.strip():
        return DEFAULT_MAX_ARCHIVE_LISTING_CHARS
    try:
        max_listing_chars = int(raw)
    except ValueError as exc:
        raise ValueError(
            f"{MAX_ARCHIVE_LISTING_CHARS_ENV_VAR} must be an integer"
        ) from exc
    if not 1 <= max_listing_chars <= MAX_ARCHIVE_LISTING_CHARS_UPPER_BOUND:
        raise ValueError(
            f"{MAX_ARCHIVE_LISTING_CHARS_ENV_VAR} must be between 1 and "
            f"{MAX_ARCHIVE_LISTING_CHARS_UPPER_BOUND}"
        )
    return max_listing_chars


def _build_transport_security() -> TransportSecuritySettings:
    """Allow localhost by default plus any comma-separated hosts in MCP_ALLOWED_HOSTS."""
    allowed_hosts = ["127.0.0.1:*", "localhost:*", "[::1]:*"]
    extra_hosts = AppEnvironment.from_environ().allowed_hosts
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
    app_env = AppEnvironment.from_environ()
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
        default=app_env.host,
        help="Host interface to bind (default: 127.0.0.1).",
    )
    parser.add_argument(
        "--port",
        default=app_env.port,
        help="Port to bind (default: 8000).",
    )
    parser.add_argument(
        "--verbose",
        action="store_true",
        help="Log startup settings and enable DEBUG logging.",
    )
    return parser


def _validate_port(parser: argparse.ArgumentParser, raw_port: str) -> int:
    """Validate the resolved server port and return it as an integer.

    Args:
        parser: CLI parser used to report a clean usage error.
        raw_port: Port value from the environment or CLI.

    Returns:
        The validated port in the range 1 through 65535.

    Raises:
        SystemExit: If raw_port is not an integer in the valid range.
    """
    try:
        port = int(raw_port)
    except ValueError:
        parser.error("--port must be an integer between 1 and 65535")
    if not 1 <= port <= 65535:
        parser.error("--port must be between 1 and 65535")
    return port


def _apply_startup_config(
    parser: argparse.ArgumentParser,
    args: argparse.Namespace,
) -> DarBackupConfig:
    """Apply the CLI config-file selection and validate it loads.

    The CLI path is recorded through :func:`set_effective_config_file` rather
    than written into ``os.environ``, so later tool-handler reads of the
    configuration resolve to the same file.

    Args:
        parser: CLI parser used to report a clean usage error.
        args: Parsed server CLI arguments.

    Returns:
        The validated dar-backup configuration.

    Raises:
        SystemExit: If the selected config file cannot be loaded.
    """
    if args.config_file:
        set_effective_config_file(args.config_file)
    try:
        return load_config(args.config_file)
    except ConfigError as exc:
        parser.error(str(exc))


def _configure_logging(verbose: bool) -> None:
    """Configure logging for the dar-backup-mcp package.

    The MCP SDK installs an INFO handler on the root logger when the server is
    constructed, so non-verbose startup messages already reach stderr through
    it. With ``--verbose``, attach a dedicated DEBUG handler to the package
    logger and stop propagation so records are not printed twice.

    Args:
        verbose: When True, enable DEBUG level logging.
    """
    package_logger = logging.getLogger(PACKAGE_LOGGER_NAME)
    for handler in list(package_logger.handlers):
        package_logger.removeHandler(handler)
    if not verbose:
        package_logger.setLevel(logging.NOTSET)
        package_logger.propagate = True
        return
    package_logger.setLevel(logging.DEBUG)
    package_logger.propagate = False
    handler = logging.StreamHandler()
    handler.setLevel(logging.DEBUG)
    handler.setFormatter(logging.Formatter("%(asctime)s - %(levelname)s - %(message)s"))
    package_logger.addHandler(handler)


def _log_startup(
    config: DarBackupConfig,
    host: str,
    port: int,
    verbose: bool,
) -> None:
    """Log startup details to stderr.

    Args:
        config: Resolved dar-backup configuration.
        host: Bind host.
        port: Validated bind port.
        verbose: When True, log the full startup settings block.
    """
    if verbose:
        logger.info("========== Startup Settings ==========")
        logger.info("dar-backup-mcp: %s", about.__version__)
        logger.info("Bind:           %s:%s", host, port)
        logger.info("Config file:    %s", config.config_file)
        logger.info("BACKUP_DIR:     %s", config.backup_dir)
        logger.info(
            "BACKUP.D_DIR:   %s",
            config.backup_d_dir if config.backup_d_dir is not None else "(not set)",
        )
        logger.info("=====================================")
    else:
        logger.info("Config file: %s", config.config_file)
    logger.info("MCP endpoint: http://%s:%s/mcp", host, port)


def main() -> None:
    """Start the MCP server over HTTP/2 (h2c) via Hypercorn."""
    parser = _build_arg_parser()
    args = parser.parse_args()
    port = _validate_port(parser, args.port)
    _configure_logging(args.verbose)
    startup_config = _apply_startup_config(parser, args)
    _log_startup(startup_config, args.host, port, args.verbose)

    config = Config()
    config.bind = [f"{args.host}:{port}"]
    asyncio.run(serve(app, config))
