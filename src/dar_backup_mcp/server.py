# SPDX-FileCopyrightText: 2027-2027 Per Jensen
# SPDX-License-Identifier: GPL-3.0-or-later

import argparse
import asyncio
import json
import logging
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Annotated, Any

from hypercorn.asyncio import serve
from hypercorn.config import Config
from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.transport_security import TransportSecuritySettings
from mcp_types import ToolAnnotations
from pydantic import Field
from starlette.types import ASGIApp, Message, Receive, Scope, Send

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
    set_allow_default_config,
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
from dar_backup_mcp.metrics import (
    MAX_HOSTNAME_LENGTH,
    MAX_RUN_ID_LENGTH,
    BackupFailedPhase,
    BackupRunResult,
    BackupRunsListing,
    BackupRunStatus,
    CleanupMode,
    CleanupRunsListing,
    CleanupRunStatus,
    MetricsStatus,
    MetricsSummaryResult,
    MetricsTimeBucket,
    MetricsTimeline,
    RestoreTestFailReasonsListing,
    RestoreTestResult,
    RestoreTestSamplesListing,
    VerificationRunResult,
    VerificationRunsListing,
    VerificationRunStatus,
    validate_archive_deleted_filter,
    validate_archive_name_filter,
    validate_backup_failed_phase,
    validate_backup_run_status,
    validate_cleanup_dry_run,
    validate_cleanup_mode,
    validate_cleanup_run_status,
    validate_date_range,
    validate_hostname_filter,
    validate_metrics_time_bucket,
    validate_restore_test_result,
    validate_row_id,
    validate_run_id,
    validate_verification_run_status,
)
from dar_backup_mcp.metrics import get_backup_run as read_backup_run_metrics
from dar_backup_mcp.metrics import get_metrics_status as read_metrics_status
from dar_backup_mcp.metrics import get_metrics_summary as query_metrics_summary
from dar_backup_mcp.metrics import get_metrics_timeline as query_metrics_timeline
from dar_backup_mcp.metrics import (
    get_verification_run as read_verification_run_metrics,
)
from dar_backup_mcp.metrics import list_backup_runs as query_backup_runs
from dar_backup_mcp.metrics import list_cleanup_runs as query_cleanup_runs
from dar_backup_mcp.metrics import (
    list_restore_test_fail_reasons as query_restore_test_fail_reasons,
)
from dar_backup_mcp.metrics import (
    list_restore_test_samples as query_restore_test_samples,
)
from dar_backup_mcp.metrics import (
    list_verification_runs as query_verification_runs,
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

LOG_TOKEN_REQUEST = "MCP_REQUEST"
LOG_TOKEN_RESULT = "MCP_RESULT"
LOG_TOKEN_RESPONSE = "MCP_RESPONSE"
LOG_TOKEN_WIDTH = 12
MAX_LOG_FIELD_CHARS = 200
MAX_REQUEST_BODY_BYTES = 1 * 1024 * 1024

_REQUEST_START_NS: ContextVar[int | None] = ContextVar(
    "dar_backup_mcp_request_start_ns",
    default=None,
)
_REQUEST_ID: ContextVar[str | None] = ContextVar(
    "dar_backup_mcp_request_id",
    default=None,
)


def _request_duration_ms() -> int:
    """Return elapsed request milliseconds, or 0 outside a request."""
    start = _REQUEST_START_NS.get()
    if start is None:
        return 0
    return max(0, (time.perf_counter_ns() - start) // 1_000_000)


def _request_id_for_log() -> str:
    """Return the current request id, or ``-`` outside a request."""
    return _REQUEST_ID.get() or "-"


def _truncate_log_field(value: object) -> str:
    """Return a repr'd, length-capped representation for logging."""
    text = repr(value)
    if len(text) > MAX_LOG_FIELD_CHARS:
        return text[: MAX_LOG_FIELD_CHARS - 3] + "..."
    return text


@contextmanager
def _expected_tool_errors() -> Iterator[None]:
    """Convert expected client-input validation errors into MCP ToolError.

    Yields:
        None while executing a client-input validation block.

    Raises:
        ToolError: If validation raises TypeError or ValueError.
    """
    try:
        yield
    except (TypeError, ValueError) as exc:
        raise ToolError(str(exc)) from None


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
        "one archive's entries. When dar-backup metrics are enabled, use "
        "metrics_status to check availability and list_backup_runs, "
        "get_backup_run (with optional row_id when run_id is shared), and "
        "list_restore_test_samples to inspect recorded "
        "backup history. Use list_verification_runs, get_verification_run, "
        "and list_cleanup_runs to inspect verification and cleanup audit "
        "records, list_restore_test_fail_reasons to discover failure codes, "
        "and get_metrics_summary or get_metrics_timeline for bounded "
        "cross-table reporting. Use ping to verify the server is reachable."
    ),
)


@mcp.tool(annotations=READ_ONLY_TOOL_ANNOTATIONS)
def ping() -> str:
    """Health check that confirms the dar-backup MCP server is reachable."""
    logger.info(
        "%-12s request_id=%s tool=ping result=pong duration_ms=%d",
        LOG_TOKEN_RESULT,
        _request_id_for_log(),
        _request_duration_ms(),
    )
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
    with _expected_tool_errors():
        limit = validate_limit(limit)
        offset = validate_offset(offset)
    names = await _read_backup_definitions()
    result = build_backup_definitions_listing(
        names,
        limit=limit,
        offset=offset,
    )
    logger.info(
        "%-12s request_id=%s tool=list_backup_definitions total=%d "
        "returned=%d truncated=%s duration_ms=%d",
        LOG_TOKEN_RESULT,
        _request_id_for_log(),
        result.total_count,
        result.returned_count,
        result.truncated,
        _request_duration_ms(),
    )
    return result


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
    with _expected_tool_errors():
        backup_definition = validate_backup_definition_name(backup_definition)
    max_content_bytes = _resolve_max_definition_content_bytes()
    result = await asyncio.to_thread(
        _read_backup_definition_sync,
        backup_definition,
        max_content_bytes,
    )
    logger.info(
        "%-12s request_id=%s tool=read_backup_definition name=%s "
        "bytes=%d duration_ms=%d",
        LOG_TOKEN_RESULT,
        _request_id_for_log(),
        _truncate_log_field(result.name),
        result.size_bytes,
        _request_duration_ms(),
    )
    return result


def _metrics_status_sync() -> MetricsStatus:
    """Load configuration and inspect the optional metrics database."""
    config = load_config()
    return read_metrics_status(config.metrics_db_path)


@mcp.tool(annotations=READ_ONLY_TOOL_ANNOTATIONS)
async def metrics_status() -> MetricsStatus:
    """Report whether optional dar-backup SQLite metrics are available."""
    result = await asyncio.to_thread(_metrics_status_sync)
    logger.info(
        "%-12s request_id=%s tool=metrics_status database_status=%s "
        "backup_runs=%s duration_ms=%d",
        LOG_TOKEN_RESULT,
        _request_id_for_log(),
        result.database_status,
        result.backup_runs_count,
        _request_duration_ms(),
    )
    return result


def _list_backup_runs_sync(
    *,
    backup_definition: str | None,
    backup_type: BackupType | None,
    status: BackupRunStatus | None,
    archive_name: str | None,
    hostname: str | None,
    failed_phase: BackupFailedPhase | None,
    archive_deleted: bool | None,
    started_from: str | None,
    started_to: str | None,
    limit: int,
    offset: int,
) -> BackupRunsListing:
    """Load configuration and query backup-run metrics from a worker thread."""
    config = load_config()
    return query_backup_runs(
        config.metrics_db_path,
        backup_definition=backup_definition,
        backup_type=backup_type,
        status=status,
        archive_name=archive_name,
        hostname=hostname,
        failed_phase=failed_phase,
        archive_deleted=archive_deleted,
        started_from=started_from,
        started_to=started_to,
        limit=limit,
        offset=offset,
    )


@mcp.tool(annotations=READ_ONLY_TOOL_ANNOTATIONS)
async def list_backup_runs(
    backup_definition: Annotated[
        str | None,
        Field(
            description="Only return runs for this backup definition.",
            max_length=MAX_BACKUP_DEFINITION_LENGTH,
        ),
    ] = None,
    backup_type: Annotated[
        BackupType | None,
        Field(description="Only return FULL, DIFF, or INCR runs."),
    ] = None,
    status: Annotated[
        BackupRunStatus | None,
        Field(
            description=(
                "Only return runs with this status: SUCCESS, WARNING, "
                "SKIPPED, or FAILURE."
            )
        ),
    ] = None,
    archive_name: Annotated[
        str | None,
        Field(
            description="Only return runs for this exact archive base name.",
            max_length=MAX_ARCHIVE_NAME_LENGTH,
        ),
    ] = None,
    hostname: Annotated[
        str | None,
        Field(
            description="Only return runs from this exact hostname.",
            max_length=MAX_HOSTNAME_LENGTH,
        ),
    ] = None,
    failed_phase: Annotated[
        BackupFailedPhase | None,
        Field(description="Only return runs that failed in this phase."),
    ] = None,
    archive_deleted: Annotated[
        bool | None,
        Field(description="True for deleted archives; False for active archives."),
    ] = None,
    started_from: Annotated[
        str | None,
        Field(
            description="Inclusive UTC start date in YYYY-MM-DD format.",
            min_length=10,
            max_length=10,
        ),
    ] = None,
    started_to: Annotated[
        str | None,
        Field(
            description="Inclusive UTC end date in YYYY-MM-DD format.",
            min_length=10,
            max_length=10,
        ),
    ] = None,
    limit: Annotated[
        int,
        Field(
            description="Maximum number of backup runs to return.",
            ge=1,
            le=MAX_LIST_LIMIT,
        ),
    ] = DEFAULT_LIST_LIMIT,
    offset: Annotated[
        int,
        Field(description="Number of backup runs to skip.", ge=0),
    ] = 0,
) -> BackupRunsListing:
    """List recorded dar-backup runs from the optional SQLite metrics database."""
    with _expected_tool_errors():
        backup_definition, backup_type = validate_archive_filters(
            backup_definition,
            backup_type,
        )
        status = validate_backup_run_status(status)
        archive_name = validate_archive_name_filter(archive_name)
        hostname = validate_hostname_filter(hostname)
        failed_phase = validate_backup_failed_phase(failed_phase)
        archive_deleted = validate_archive_deleted_filter(archive_deleted)
        started_from, started_to = validate_date_range(started_from, started_to)
        limit = validate_limit(limit)
        offset = validate_offset(offset)
    result = await asyncio.to_thread(
        _list_backup_runs_sync,
        backup_definition=backup_definition,
        backup_type=backup_type,
        status=status,
        archive_name=archive_name,
        hostname=hostname,
        failed_phase=failed_phase,
        archive_deleted=archive_deleted,
        started_from=started_from,
        started_to=started_to,
        limit=limit,
        offset=offset,
    )
    logger.info(
        "%-12s request_id=%s tool=list_backup_runs database_status=%s "
        "total=%d returned=%d truncated=%s duration_ms=%d",
        LOG_TOKEN_RESULT,
        _request_id_for_log(),
        result.database_status,
        result.total_count,
        result.returned_count,
        result.truncated,
        _request_duration_ms(),
    )
    return result


def _get_backup_run_sync(
    run_id: str,
    row_id: int | None,
) -> BackupRunResult:
    """Load configuration and query one backup run from a worker thread."""
    config = load_config()
    return read_backup_run_metrics(
        config.metrics_db_path,
        run_id,
        row_id=row_id,
    )


@mcp.tool(annotations=READ_ONLY_TOOL_ANNOTATIONS)
async def get_backup_run(
    run_id: Annotated[
        str,
        Field(
            description="Run identifier returned by list_backup_runs.",
            min_length=1,
            max_length=MAX_RUN_ID_LENGTH,
        ),
    ],
    row_id: Annotated[
        int | None,
        Field(
            description=(
                "Database row id from list_backup_runs, used when run_id is "
                "shared by multiple backup definitions."
            ),
            ge=1,
        ),
    ] = None,
) -> BackupRunResult:
    """Return detailed metrics for one recorded dar-backup run."""
    with _expected_tool_errors():
        run_id = validate_run_id(run_id)
        row_id = validate_row_id(row_id)
    result = await asyncio.to_thread(
        _get_backup_run_sync,
        run_id,
        row_id,
    )
    logger.info(
        "%-12s request_id=%s tool=get_backup_run database_status=%s "
        "found=%s ambiguous=%s matching_rows=%d duration_ms=%d",
        LOG_TOKEN_RESULT,
        _request_id_for_log(),
        result.database_status,
        result.found,
        result.ambiguous,
        result.matching_rows,
        _request_duration_ms(),
    )
    return result


def _list_restore_test_samples_sync(
    *,
    run_id: str,
    result: RestoreTestResult | None,
    archive_type: BackupType | None,
    archive_name: str | None,
    tested_from: str | None,
    tested_to: str | None,
    limit: int,
    offset: int,
) -> RestoreTestSamplesListing:
    """Load configuration and query restore-test samples from a worker thread."""
    config = load_config()
    return query_restore_test_samples(
        config.metrics_db_path,
        run_id,
        result=result,
        archive_type=archive_type,
        archive_name=archive_name,
        tested_from=tested_from,
        tested_to=tested_to,
        limit=limit,
        offset=offset,
    )


@mcp.tool(annotations=READ_ONLY_TOOL_ANNOTATIONS)
async def list_restore_test_samples(
    run_id: Annotated[
        str,
        Field(
            description="Run identifier returned by list_backup_runs.",
            min_length=1,
            max_length=MAX_RUN_ID_LENGTH,
        ),
    ],
    result: Annotated[
        RestoreTestResult | None,
        Field(description="Only return PASS, FAIL, or SKIP samples."),
    ] = None,
    archive_type: Annotated[
        BackupType | None,
        Field(description="Only return samples for FULL, DIFF, or INCR archives."),
    ] = None,
    archive_name: Annotated[
        str | None,
        Field(
            description="Only return samples for this exact archive base name.",
            max_length=MAX_ARCHIVE_NAME_LENGTH,
        ),
    ] = None,
    tested_from: Annotated[
        str | None,
        Field(
            description="Inclusive UTC start date in YYYY-MM-DD format.",
            min_length=10,
            max_length=10,
        ),
    ] = None,
    tested_to: Annotated[
        str | None,
        Field(
            description="Inclusive UTC end date in YYYY-MM-DD format.",
            min_length=10,
            max_length=10,
        ),
    ] = None,
    limit: Annotated[
        int,
        Field(
            description="Maximum number of restore-test samples to return.",
            ge=1,
            le=MAX_LIST_LIMIT,
        ),
    ] = DEFAULT_LIST_LIMIT,
    offset: Annotated[
        int,
        Field(description="Number of restore-test samples to skip.", ge=0),
    ] = 0,
) -> RestoreTestSamplesListing:
    """List path-free restore-test results for one recorded backup run."""
    with _expected_tool_errors():
        run_id = validate_run_id(run_id)
        result = validate_restore_test_result(result)
        _, archive_type = validate_archive_filters(None, archive_type)
        archive_name = validate_archive_name_filter(archive_name)
        tested_from, tested_to = validate_date_range(
            tested_from,
            tested_to,
            from_name="tested_from",
            to_name="tested_to",
        )
        limit = validate_limit(limit)
        offset = validate_offset(offset)
    listing = await asyncio.to_thread(
        _list_restore_test_samples_sync,
        run_id=run_id,
        result=result,
        archive_type=archive_type,
        archive_name=archive_name,
        tested_from=tested_from,
        tested_to=tested_to,
        limit=limit,
        offset=offset,
    )
    logger.info(
        "%-12s request_id=%s tool=list_restore_test_samples "
        "database_status=%s total=%d returned=%d truncated=%s duration_ms=%d",
        LOG_TOKEN_RESULT,
        _request_id_for_log(),
        listing.database_status,
        listing.total_count,
        listing.returned_count,
        listing.truncated,
        _request_duration_ms(),
    )
    return listing


def _list_verification_runs_sync(
    *,
    backup_definition: str | None,
    archive_type: BackupType | None,
    status: VerificationRunStatus | None,
    archive_name: str | None,
    hostname: str | None,
    started_from: str | None,
    started_to: str | None,
    limit: int,
    offset: int,
) -> VerificationRunsListing:
    """Load configuration and query verification metrics from a worker thread."""
    config = load_config()
    return query_verification_runs(
        config.metrics_db_path,
        backup_definition=backup_definition,
        archive_type=archive_type,
        status=status,
        archive_name=archive_name,
        hostname=hostname,
        started_from=started_from,
        started_to=started_to,
        limit=limit,
        offset=offset,
    )


@mcp.tool(annotations=READ_ONLY_TOOL_ANNOTATIONS)
async def list_verification_runs(
    backup_definition: Annotated[
        str | None,
        Field(
            description="Only return runs for this backup definition.",
            max_length=MAX_BACKUP_DEFINITION_LENGTH,
        ),
    ] = None,
    archive_type: Annotated[
        BackupType | None,
        Field(description="Only return FULL, DIFF, or INCR runs."),
    ] = None,
    status: Annotated[
        VerificationRunStatus | None,
        Field(
            description=(
                "Only return runs with this status: SUCCESS, WARNING, or FAILURE."
            )
        ),
    ] = None,
    archive_name: Annotated[
        str | None,
        Field(
            description="Only return runs for this exact archive base name.",
            max_length=MAX_ARCHIVE_NAME_LENGTH,
        ),
    ] = None,
    hostname: Annotated[
        str | None,
        Field(
            description="Only return runs from this exact hostname.",
            max_length=MAX_HOSTNAME_LENGTH,
        ),
    ] = None,
    started_from: Annotated[
        str | None,
        Field(
            description="Inclusive UTC start date in YYYY-MM-DD format.",
            min_length=10,
            max_length=10,
        ),
    ] = None,
    started_to: Annotated[
        str | None,
        Field(
            description="Inclusive UTC end date in YYYY-MM-DD format.",
            min_length=10,
            max_length=10,
        ),
    ] = None,
    limit: Annotated[
        int,
        Field(
            description="Maximum number of verification runs to return.",
            ge=1,
            le=MAX_LIST_LIMIT,
        ),
    ] = DEFAULT_LIST_LIMIT,
    offset: Annotated[
        int,
        Field(description="Number of verification runs to skip.", ge=0),
    ] = 0,
) -> VerificationRunsListing:
    """List recorded dar-backup verification runs from SQLite metrics."""
    with _expected_tool_errors():
        backup_definition, archive_type = validate_archive_filters(
            backup_definition,
            archive_type,
        )
        status = validate_verification_run_status(status)
        archive_name = validate_archive_name_filter(archive_name)
        hostname = validate_hostname_filter(hostname)
        started_from, started_to = validate_date_range(started_from, started_to)
        limit = validate_limit(limit)
        offset = validate_offset(offset)
    result = await asyncio.to_thread(
        _list_verification_runs_sync,
        backup_definition=backup_definition,
        archive_type=archive_type,
        status=status,
        archive_name=archive_name,
        hostname=hostname,
        started_from=started_from,
        started_to=started_to,
        limit=limit,
        offset=offset,
    )
    logger.info(
        "%-12s request_id=%s tool=list_verification_runs "
        "database_status=%s total=%d returned=%d truncated=%s duration_ms=%d",
        LOG_TOKEN_RESULT,
        _request_id_for_log(),
        result.database_status,
        result.total_count,
        result.returned_count,
        result.truncated,
        _request_duration_ms(),
    )
    return result


def _get_verification_run_sync(run_id: str) -> VerificationRunResult:
    """Load configuration and query one verification run from a worker thread."""
    config = load_config()
    return read_verification_run_metrics(config.metrics_db_path, run_id)


@mcp.tool(annotations=READ_ONLY_TOOL_ANNOTATIONS)
async def get_verification_run(
    run_id: Annotated[
        str,
        Field(
            description="Verification run identifier returned by list_verification_runs.",
            min_length=1,
            max_length=MAX_RUN_ID_LENGTH,
        ),
    ],
) -> VerificationRunResult:
    """Return detailed metrics for one recorded verification run."""
    with _expected_tool_errors():
        run_id = validate_run_id(run_id)
    result = await asyncio.to_thread(_get_verification_run_sync, run_id)
    logger.info(
        "%-12s request_id=%s tool=get_verification_run "
        "database_status=%s found=%s duration_ms=%d",
        LOG_TOKEN_RESULT,
        _request_id_for_log(),
        result.database_status,
        result.found,
        _request_duration_ms(),
    )
    return result


def _list_cleanup_runs_sync(
    *,
    backup_definition: str | None,
    mode: CleanupMode | None,
    status: CleanupRunStatus | None,
    dry_run: bool | None,
    run_id: str | None,
    archive_name: str | None,
    archive_type: BackupType | None,
    hostname: str | None,
    started_from: str | None,
    started_to: str | None,
    limit: int,
    offset: int,
) -> CleanupRunsListing:
    """Load configuration and query cleanup metrics from a worker thread."""
    config = load_config()
    return query_cleanup_runs(
        config.metrics_db_path,
        backup_definition=backup_definition,
        mode=mode,
        status=status,
        dry_run=dry_run,
        run_id=run_id,
        archive_name=archive_name,
        archive_type=archive_type,
        hostname=hostname,
        started_from=started_from,
        started_to=started_to,
        limit=limit,
        offset=offset,
    )


@mcp.tool(annotations=READ_ONLY_TOOL_ANNOTATIONS)
async def list_cleanup_runs(
    backup_definition: Annotated[
        str | None,
        Field(
            description="Only return cleanup rows for this backup definition.",
            max_length=MAX_BACKUP_DEFINITION_LENGTH,
        ),
    ] = None,
    mode: Annotated[
        CleanupMode | None,
        Field(description="Only return AGE_DIFF, AGE_INCR, or SPECIFIC runs."),
    ] = None,
    status: Annotated[
        CleanupRunStatus | None,
        Field(
            description=(
                "Only return runs with this status: SUCCESS, PARTIAL, "
                "FAILURE, DRY_RUN, or SKIPPED."
            )
        ),
    ] = None,
    dry_run: Annotated[
        bool | None,
        Field(description="Only return dry-run or non-dry-run cleanup rows."),
    ] = None,
    run_id: Annotated[
        str | None,
        Field(
            description="Only return rows from this cleanup invocation run_id.",
            min_length=1,
            max_length=MAX_RUN_ID_LENGTH,
        ),
    ] = None,
    archive_name: Annotated[
        str | None,
        Field(
            description="Only return rows for this exact archive base name.",
            max_length=MAX_ARCHIVE_NAME_LENGTH,
        ),
    ] = None,
    archive_type: Annotated[
        BackupType | None,
        Field(description="Only return FULL, DIFF, or INCR cleanup rows."),
    ] = None,
    hostname: Annotated[
        str | None,
        Field(
            description="Only return rows from this exact hostname.",
            max_length=MAX_HOSTNAME_LENGTH,
        ),
    ] = None,
    started_from: Annotated[
        str | None,
        Field(
            description="Inclusive UTC start date in YYYY-MM-DD format.",
            min_length=10,
            max_length=10,
        ),
    ] = None,
    started_to: Annotated[
        str | None,
        Field(
            description="Inclusive UTC end date in YYYY-MM-DD format.",
            min_length=10,
            max_length=10,
        ),
    ] = None,
    limit: Annotated[
        int,
        Field(
            description="Maximum number of cleanup rows to return.",
            ge=1,
            le=MAX_LIST_LIMIT,
        ),
    ] = DEFAULT_LIST_LIMIT,
    offset: Annotated[
        int,
        Field(description="Number of cleanup rows to skip.", ge=0),
    ] = 0,
) -> CleanupRunsListing:
    """List recorded dar-backup cleanup audit rows from SQLite metrics."""
    with _expected_tool_errors():
        backup_definition, archive_type = validate_archive_filters(
            backup_definition,
            archive_type,
        )
        mode = validate_cleanup_mode(mode)
        status = validate_cleanup_run_status(status)
        dry_run = validate_cleanup_dry_run(dry_run)
        run_id = validate_run_id(run_id) if run_id is not None else None
        archive_name = validate_archive_name_filter(archive_name)
        hostname = validate_hostname_filter(hostname)
        started_from, started_to = validate_date_range(started_from, started_to)
        limit = validate_limit(limit)
        offset = validate_offset(offset)
    result = await asyncio.to_thread(
        _list_cleanup_runs_sync,
        backup_definition=backup_definition,
        mode=mode,
        status=status,
        dry_run=dry_run,
        run_id=run_id,
        archive_name=archive_name,
        archive_type=archive_type,
        hostname=hostname,
        started_from=started_from,
        started_to=started_to,
        limit=limit,
        offset=offset,
    )
    logger.info(
        "%-12s request_id=%s tool=list_cleanup_runs "
        "database_status=%s total=%d returned=%d truncated=%s duration_ms=%d",
        LOG_TOKEN_RESULT,
        _request_id_for_log(),
        result.database_status,
        result.total_count,
        result.returned_count,
        result.truncated,
        _request_duration_ms(),
    )
    return result


def _list_restore_test_fail_reasons_sync(
    *,
    limit: int,
    offset: int,
) -> RestoreTestFailReasonsListing:
    """Load configuration and query restore-test failure reasons."""
    config = load_config()
    return query_restore_test_fail_reasons(
        config.metrics_db_path,
        limit=limit,
        offset=offset,
    )


@mcp.tool(annotations=READ_ONLY_TOOL_ANNOTATIONS)
async def list_restore_test_fail_reasons(
    limit: Annotated[
        int,
        Field(
            description="Maximum number of failure reason codes to return.",
            ge=1,
            le=MAX_LIST_LIMIT,
        ),
    ] = DEFAULT_LIST_LIMIT,
    offset: Annotated[
        int,
        Field(description="Number of failure reason codes to skip.", ge=0),
    ] = 0,
) -> RestoreTestFailReasonsListing:
    """List stable restore-test failure reason codes from SQLite metrics."""
    with _expected_tool_errors():
        limit = validate_limit(limit)
        offset = validate_offset(offset)
    result = await asyncio.to_thread(
        _list_restore_test_fail_reasons_sync,
        limit=limit,
        offset=offset,
    )
    logger.info(
        "%-12s request_id=%s tool=list_restore_test_fail_reasons "
        "database_status=%s total=%d returned=%d truncated=%s duration_ms=%d",
        LOG_TOKEN_RESULT,
        _request_id_for_log(),
        result.database_status,
        result.total_count,
        result.returned_count,
        result.truncated,
        _request_duration_ms(),
    )
    return result


def _get_metrics_summary_sync(
    *,
    backup_definition: str | None,
    archive_type: BackupType | None,
    started_from: str | None,
    started_to: str | None,
    limit: int,
    offset: int,
) -> MetricsSummaryResult:
    """Load configuration and query the cross-table metrics summary."""
    config = load_config()
    return query_metrics_summary(
        config.metrics_db_path,
        backup_definition=backup_definition,
        archive_type=archive_type,
        started_from=started_from,
        started_to=started_to,
        limit=limit,
        offset=offset,
    )


@mcp.tool(annotations=READ_ONLY_TOOL_ANNOTATIONS)
async def get_metrics_summary(
    backup_definition: Annotated[
        str | None,
        Field(
            description="Only aggregate rows for this backup definition.",
            max_length=MAX_BACKUP_DEFINITION_LENGTH,
        ),
    ] = None,
    archive_type: Annotated[
        BackupType | None,
        Field(description="Only aggregate FULL, DIFF, or INCR archive rows."),
    ] = None,
    started_from: Annotated[
        str | None,
        Field(
            description="Inclusive UTC start date in YYYY-MM-DD format.",
            min_length=10,
            max_length=10,
        ),
    ] = None,
    started_to: Annotated[
        str | None,
        Field(
            description="Inclusive UTC end date in YYYY-MM-DD format.",
            min_length=10,
            max_length=10,
        ),
    ] = None,
    limit: Annotated[
        int,
        Field(
            description="Maximum backup definitions in the breakdown.",
            ge=1,
            le=MAX_LIST_LIMIT,
        ),
    ] = DEFAULT_LIST_LIMIT,
    offset: Annotated[
        int,
        Field(description="Number of definitions to skip in the breakdown.", ge=0),
    ] = 0,
) -> MetricsSummaryResult:
    """Return bounded cross-table aggregate metrics for the selected range."""
    with _expected_tool_errors():
        backup_definition, archive_type = validate_archive_filters(
            backup_definition,
            archive_type,
        )
        started_from, started_to = validate_date_range(started_from, started_to)
        limit = validate_limit(limit)
        offset = validate_offset(offset)
    result = await asyncio.to_thread(
        _get_metrics_summary_sync,
        backup_definition=backup_definition,
        archive_type=archive_type,
        started_from=started_from,
        started_to=started_to,
        limit=limit,
        offset=offset,
    )
    summary = result.summary
    logger.info(
        "%-12s request_id=%s tool=get_metrics_summary database_status=%s "
        "backup_runs=%s verification_runs=%s restore_samples=%s "
        "cleanup_runs=%s definitions_returned=%s definitions_truncated=%s "
        "duration_ms=%d",
        LOG_TOKEN_RESULT,
        _request_id_for_log(),
        result.database_status,
        summary.backup_runs_count if summary is not None else None,
        summary.verification_runs_count if summary is not None else None,
        summary.restore_samples_count if summary is not None else None,
        summary.cleanup_runs_count if summary is not None else None,
        summary.returned_definitions if summary is not None else None,
        summary.truncated if summary is not None else None,
        _request_duration_ms(),
    )
    return result


def _get_metrics_timeline_sync(
    *,
    backup_definition: str | None,
    archive_type: BackupType | None,
    started_from: str | None,
    started_to: str | None,
    bucket: MetricsTimeBucket,
    limit: int,
    offset: int,
) -> MetricsTimeline:
    """Load configuration and query the cross-table metrics timeline."""
    config = load_config()
    return query_metrics_timeline(
        config.metrics_db_path,
        backup_definition=backup_definition,
        archive_type=archive_type,
        started_from=started_from,
        started_to=started_to,
        bucket=bucket,
        limit=limit,
        offset=offset,
    )


@mcp.tool(annotations=READ_ONLY_TOOL_ANNOTATIONS)
async def get_metrics_timeline(
    backup_definition: Annotated[
        str | None,
        Field(
            description="Only aggregate rows for this backup definition.",
            max_length=MAX_BACKUP_DEFINITION_LENGTH,
        ),
    ] = None,
    archive_type: Annotated[
        BackupType | None,
        Field(description="Only aggregate FULL, DIFF, or INCR archive rows."),
    ] = None,
    started_from: Annotated[
        str | None,
        Field(
            description="Inclusive UTC start date in YYYY-MM-DD format.",
            min_length=10,
            max_length=10,
        ),
    ] = None,
    started_to: Annotated[
        str | None,
        Field(
            description="Inclusive UTC end date in YYYY-MM-DD format.",
            min_length=10,
            max_length=10,
        ),
    ] = None,
    bucket: Annotated[
        MetricsTimeBucket,
        Field(description="UTC time bucket: DAY, WEEK, or MONTH."),
    ] = "DAY",
    limit: Annotated[
        int,
        Field(
            description="Maximum number of timeline buckets to return.",
            ge=1,
            le=MAX_LIST_LIMIT,
        ),
    ] = DEFAULT_LIST_LIMIT,
    offset: Annotated[
        int,
        Field(description="Number of timeline buckets to skip.", ge=0),
    ] = 0,
) -> MetricsTimeline:
    """Return bounded cross-table metrics grouped into UTC time buckets."""
    with _expected_tool_errors():
        backup_definition, archive_type = validate_archive_filters(
            backup_definition,
            archive_type,
        )
        started_from, started_to = validate_date_range(started_from, started_to)
        bucket = validate_metrics_time_bucket(bucket)
        limit = validate_limit(limit)
        offset = validate_offset(offset)
    result = await asyncio.to_thread(
        _get_metrics_timeline_sync,
        backup_definition=backup_definition,
        archive_type=archive_type,
        started_from=started_from,
        started_to=started_to,
        bucket=bucket,
        limit=limit,
        offset=offset,
    )
    logger.info(
        "%-12s request_id=%s tool=get_metrics_timeline database_status=%s "
        "bucket=%s total=%d returned=%d truncated=%s duration_ms=%d",
        LOG_TOKEN_RESULT,
        _request_id_for_log(),
        result.database_status,
        result.bucket,
        result.total_count,
        result.returned_count,
        result.truncated,
        _request_duration_ms(),
    )
    return result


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
    with _expected_tool_errors():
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
    result = await asyncio.to_thread(
        _list_archive_contents_sync,
        name,
        max_listing_chars,
        filter,
    )
    logger.info(
        "%-12s request_id=%s tool=list_archive_contents name=%s filter=%s "
        "lines=%d chars=%d truncated=%s duration_ms=%d",
        LOG_TOKEN_RESULT,
        _request_id_for_log(),
        _truncate_log_field(result.name),
        _truncate_log_field(result.filter),
        result.line_count,
        result.returned_chars,
        result.truncated,
        _request_duration_ms(),
    )
    return result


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
    with _expected_tool_errors():
        backup_definition, backup_type = validate_archive_filters(
            backup_definition,
            backup_type,
        )
        limit = validate_limit(limit)
        offset = validate_offset(offset)
    max_entries = _resolve_max_dir_entries()
    result = await asyncio.to_thread(
        _list_archives_sync,
        backup_definition=backup_definition,
        backup_type=backup_type,
        limit=limit,
        offset=offset,
        max_entries=max_entries,
    )
    logger.info(
        "%-12s request_id=%s tool=list_archives total=%d returned=%d "
        "truncated=%s duration_ms=%d",
        LOG_TOKEN_RESULT,
        _request_id_for_log(),
        result.total_count,
        result.returned_count,
        result.truncated,
        _request_duration_ms(),
    )
    return result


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


class _RequestLogMiddleware:
    """Log one summary line per MCP HTTP request."""

    def __init__(self, app: ASGIApp) -> None:
        """Wrap an ASGI app with request logging.

        Args:
            app: The inner ASGI application.
        """
        self.app = app

    def __getattr__(self, name: str) -> Any:
        """Delegate unknown attributes to the wrapped ASGI app."""
        return getattr(self.app, name)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Log the request before dispatching to the inner app."""
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return

        client = scope.get("client")
        client_host = "-"
        if isinstance(client, (tuple, list)) and client:
            client_host = str(client[0])

        request_id = str(uuid.uuid4())
        _REQUEST_ID.set(request_id)

        body, overflow = await self._read_request_body(receive)
        if overflow:
            logger.warning(
                "Rejecting oversized MCP request body client=%s request_id=%s",
                client_host,
                request_id,
            )
            await self._send_plain_response(send, 413, b"request body too large")
            self._log_response(client_host, None, request_id, 413)
            return

        parsed = self._parse_payload(body)
        self._log_request(client_host, parsed, request_id)

        _REQUEST_START_NS.set(time.perf_counter_ns())
        body_sent = False
        status = 0

        async def wrapped_send(message: Message) -> None:
            nonlocal status
            if message.get("type") == "http.response.start":
                status = int(message.get("status", 0))
            await send(message)

        async def replay_receive() -> Message:
            nonlocal body_sent
            if not body_sent:
                body_sent = True
                return {
                    "type": "http.request",
                    "body": body,
                    "more_body": False,
                }
            return await receive()

        await self.app(scope, replay_receive, wrapped_send)
        self._log_response(client_host, parsed, request_id, status)

    async def _read_request_body(self, receive: Receive) -> tuple[bytes, bool]:
        """Buffer the HTTP request body up to the configured cap.

        Args:
            receive: ASGI receive callable.

        Returns:
            A tuple of the buffered body bytes and whether the body exceeded
            the configured cap.
        """
        chunks: list[bytes] = []
        total = 0
        overflow = False
        while True:
            message = await receive()
            message_type = message.get("type")
            if message_type == "http.request":
                chunk = message.get("body", b"")
                if isinstance(chunk, (bytes, bytearray)):
                    if total + len(chunk) > MAX_REQUEST_BODY_BYTES:
                        overflow = True
                        break
                    chunks.append(bytes(chunk))
                    total += len(chunk)
                if not message.get("more_body", False):
                    break
            elif message_type == "http.disconnect":
                break
        return b"".join(chunks), overflow

    async def _send_plain_response(
        self,
        send: Send,
        status: int,
        body: bytes,
    ) -> None:
        """Send a minimal plain-text HTTP response."""
        await send(
            {
                "type": "http.response.start",
                "status": status,
                "headers": [
                    (b"content-type", b"text/plain"),
                    (b"content-length", str(len(body)).encode("ascii")),
                ],
            }
        )
        await send({"type": "http.response.body", "body": body})

    def _log_request(
        self,
        client: str,
        parsed: tuple[str | None, str | None, str | None, str | None],
        request_id: str,
    ) -> None:
        """Emit the request summary line from a parsed JSON-RPC payload."""
        method, tool, user, args_summary = parsed
        details = []
        if method:
            details.append(f"method={_truncate_log_field(method)}")
        details.append(f"user={_truncate_log_field(user) if user else '-'}")
        if tool:
            details.append(f"tool={_truncate_log_field(tool)}")
        if args_summary:
            if len(args_summary) > MAX_LOG_FIELD_CHARS:
                args_summary = args_summary[: MAX_LOG_FIELD_CHARS - 3] + "..."
            details.append(f"args={args_summary}")
        suffix = (" " + " ".join(details)) if details else ""
        logger.info(
            "%-12s request_id=%s client=%s%s",
            LOG_TOKEN_REQUEST,
            request_id,
            client,
            suffix,
        )

    def _log_response(
        self,
        client: str,
        parsed: tuple[str | None, str | None, str | None, str | None] | None,
        request_id: str,
        status: int,
    ) -> None:
        """Emit the HTTP status line after the response completes."""
        method: str | None = None
        tool: str | None = None
        if parsed is not None:
            method, tool, _, _ = parsed
        details = [f"status={status}"]
        if method:
            details.append(f"method={_truncate_log_field(method)}")
        if tool:
            details.append(f"tool={_truncate_log_field(tool)}")
        logger.info(
            "%-12s request_id=%s client=%s %s",
            LOG_TOKEN_RESPONSE,
            request_id,
            client,
            " ".join(details),
        )

    def _parse_payload(
        self,
        body: bytes,
    ) -> tuple[str | None, str | None, str | None, str | None]:
        """Extract method, tool, user, and args summary from a JSON-RPC body."""
        method: str | None = None
        tool: str | None = None
        user: str | None = None
        args_summary: str | None = None
        try:
            payload = json.loads(body.decode("utf-8", errors="replace"))
        except (json.JSONDecodeError, UnicodeDecodeError):
            return method, tool, user, args_summary
        if not isinstance(payload, dict):
            return method, tool, user, args_summary

        raw_method = payload.get("method")
        if isinstance(raw_method, str):
            method = raw_method
        params = payload.get("params")
        if not isinstance(params, dict):
            return method, tool, user, args_summary

        if method == "initialize":
            client_info = params.get("clientInfo")
            if isinstance(client_info, dict):
                raw_name = client_info.get("name")
                if isinstance(raw_name, str):
                    user = raw_name
        elif method == "tools/call":
            raw_tool = params.get("name")
            if isinstance(raw_tool, str):
                tool = raw_tool
            arguments = params.get("arguments")
            if isinstance(arguments, dict):
                args_summary = json.dumps(arguments, sort_keys=True, default=str)

        return method, tool, user, args_summary


def create_app() -> Any:
    """Build the ASGI application from the current environment settings."""
    return _RequestLogMiddleware(
        mcp.streamable_http_app(
            stateless_http=True,
            transport_security=_build_transport_security(),
        )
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
    parser.add_argument(
        "--allow-default-config",
        action="store_true",
        help=(
            "Allow the default dar-backup.conf path when no --config-file or "
            f"{CONFIG_FILE_ENV_VAR} is provided."
        ),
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
    if args.allow_default_config:
        set_allow_default_config(True)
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
        logger.info(
            "METRICS_DB_PATH: %s",
            (
                config.metrics_db_path
                if config.metrics_db_path is not None
                else "(not set)"
            ),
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
