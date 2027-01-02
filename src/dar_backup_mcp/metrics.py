# SPDX-FileCopyrightText: 2027-2027 Per Jensen
# SPDX-License-Identifier: GPL-3.0-or-later
#
# This file is part of dar-backup-mcp:
# https://github.com/per2jensen/dar-backup-mcp
#
# License terms and warranty disclaimer:
# https://github.com/per2jensen/dar-backup-mcp/blob/main/LICENSE
#
# or see the included `LICENSE` file.

"""Read-only access to optional dar-backup SQLite metrics."""

from __future__ import annotations

import logging
import sqlite3
from datetime import date
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

from dar_backup_mcp.archives import (
    BackupType,
    validate_archive_filters,
    validate_archive_name,
)
from dar_backup_mcp.validation import (
    DEFAULT_LIST_LIMIT,
    validate_limit,
    validate_offset,
)

logger = logging.getLogger(__name__)

BackupRunStatus = Literal["SUCCESS", "WARNING", "SKIPPED", "FAILURE"]
BackupFailedPhase = Literal[
    "PREFLIGHT",
    "PREREQ",
    "DAR",
    "CATALOG",
    "VERIFY",
    "PAR2",
]
VerificationRunStatus = Literal["SUCCESS", "WARNING", "FAILURE"]
CleanupMode = Literal["AGE_DIFF", "AGE_INCR", "SPECIFIC"]
CleanupRunStatus = Literal[
    "SUCCESS",
    "PARTIAL",
    "FAILURE",
    "DRY_RUN",
    "SKIPPED",
]
RestoreTestResult = Literal["PASS", "FAIL", "SKIP"]
MetricsTimeBucket = Literal["DAY", "WEEK", "MONTH"]
MetricsDatabaseStatus = Literal[
    "NOT_CONFIGURED",
    "NOT_CREATED",
    "UNAVAILABLE",
    "INCOMPATIBLE",
    "AVAILABLE",
]

MAX_RUN_ID_LENGTH = 128
MAX_HOSTNAME_LENGTH = 255

_BACKUP_RUN_STATUSES: frozenset[str] = frozenset(
    {"SUCCESS", "WARNING", "SKIPPED", "FAILURE"}
)
_BACKUP_FAILED_PHASES: frozenset[str] = frozenset(
    {"PREFLIGHT", "PREREQ", "DAR", "CATALOG", "VERIFY", "PAR2"}
)
_VERIFICATION_RUN_STATUSES: frozenset[str] = frozenset(
    {"SUCCESS", "WARNING", "FAILURE"}
)
_CLEANUP_MODES: frozenset[str] = frozenset({"AGE_DIFF", "AGE_INCR", "SPECIFIC"})
_CLEANUP_RUN_STATUSES: frozenset[str] = frozenset(
    {"SUCCESS", "PARTIAL", "FAILURE", "DRY_RUN", "SKIPPED"}
)
_RESTORE_TEST_RESULTS: frozenset[str] = frozenset({"PASS", "FAIL", "SKIP"})
_TIME_BUCKETS: frozenset[str] = frozenset({"DAY", "WEEK", "MONTH"})
_CORE_TABLES: frozenset[str] = frozenset(
    {"backup_runs", "restore_test_samples", "restore_test_fail_reasons"}
)
_VERIFICATION_REQUIRED_TABLES: frozenset[str] = _CORE_TABLES | frozenset(
    {"verification_runs"}
)
_CLEANUP_REQUIRED_TABLES: frozenset[str] = _CORE_TABLES | frozenset({"cleanup_runs"})
_ALL_METRICS_TABLES: frozenset[str] = _CORE_TABLES | frozenset(
    {"verification_runs", "cleanup_runs"}
)
_KNOWN_TABLES: tuple[str, ...] = (
    "backup_runs",
    "restore_test_samples",
    "verification_runs",
    "cleanup_runs",
)
_COUNT_SQL: dict[str, str] = {
    "backup_runs": "SELECT COUNT(*) FROM backup_runs",
    "restore_test_samples": "SELECT COUNT(*) FROM restore_test_samples",
    "verification_runs": "SELECT COUNT(*) FROM verification_runs",
    "cleanup_runs": "SELECT COUNT(*) FROM cleanup_runs",
}

_BACKUP_RUN_SUMMARY_COLUMNS = """
    id,
    run_id,
    backup_definition,
    backup_type,
    archive_name,
    archive_deleted_at,
    run_started_at,
    run_finished_at,
    duration_secs,
    status,
    dar_exit_code,
    failed_phase,
    archive_size_bytes,
    num_slices,
    verify_passed,
    restore_test_passed,
    par2_passed,
    prereq_status,
    postreq_status
"""

_BACKUP_RUN_DETAIL_COLUMNS = f"""
    {_BACKUP_RUN_SUMMARY_COLUMNS},
    reference_archive_name,
    dar_backup_version,
    dar_version,
    dar_duration_secs,
    verify_duration_secs,
    par2_duration_secs,
    catalog_updated,
    par2_size_bytes,
    files_verified,
    restore_test_files_eligible,
    restore_test_files_selected,
    restore_test_files_passed,
    restore_test_files_failed,
    restore_test_files_skipped,
    restore_test_slices_total,
    restore_test_slices_predicted,
    restore_test_slices_extracted,
    restore_test_slices_verified,
    restore_test_slices_unavailable,
    restore_test_unavailable_slice_numbers,
    restore_test_reason_code,
    backup_dir_free_bytes,
    hostname,
    inodes_saved,
    hard_links_treated,
    inodes_changed_during_backup,
    bytes_wasted,
    inodes_metadata_only,
    inodes_not_saved,
    inodes_failed,
    inodes_excluded,
    inodes_deleted,
    inodes_total,
    ea_saved,
    fsa_saved
"""

_VERIFICATION_RUN_SUMMARY_COLUMNS = """
    id,
    run_id,
    backup_definition,
    archive_name,
    archive_type,
    started_at,
    finished_at,
    duration_secs,
    status,
    integrity_passed,
    restore_test_passed
"""

_VERIFICATION_RUN_DETAIL_COLUMNS = f"""
    {_VERIFICATION_RUN_SUMMARY_COLUMNS},
    prereq_status,
    postreq_status,
    restore_test_files_eligible,
    restore_test_files_selected,
    restore_test_files_passed,
    restore_test_files_failed,
    restore_test_files_skipped,
    restore_test_slices_total,
    restore_test_slices_predicted,
    restore_test_slices_extracted,
    restore_test_slices_verified,
    restore_test_slices_unavailable,
    restore_test_unavailable_slice_numbers,
    restore_test_reason_code,
    hostname,
    dar_backup_version,
    dar_version
"""

_CLEANUP_RUN_COLUMNS = """
    id,
    run_id,
    started_at,
    finished_at,
    duration_secs,
    mode,
    dry_run,
    backup_definition,
    archive_name,
    archive_type,
    threshold_days,
    status,
    slices_matched,
    slices_deleted,
    slices_failed,
    par2_files_matched,
    par2_files_deleted,
    par2_files_failed,
    catalog_removed,
    metrics_marked,
    bytes_deleted,
    backup_dir_free_bytes_before,
    backup_dir_free_bytes_after,
    hostname,
    dar_backup_version
"""


class MetricsStatus(BaseModel):
    """Availability and row counts for the optional metrics database."""

    database_status: MetricsDatabaseStatus = Field(
        description="Metrics database availability state."
    )
    backup_runs_count: int | None = Field(
        description="Number of backup-run rows, or None when unavailable."
    )
    restore_test_samples_count: int | None = Field(
        description="Number of restore-test sample rows, or None when unavailable."
    )
    verification_runs_count: int | None = Field(
        description="Number of verification-run rows, or None when unavailable."
    )
    cleanup_runs_count: int | None = Field(
        description="Number of cleanup-run rows, or None when unavailable."
    )
    latest_verification_started_at: str | None = Field(
        description="Start timestamp of the newest verification-run row."
    )
    latest_cleanup_started_at: str | None = Field(
        description="Start timestamp of the newest cleanup-run row."
    )
    latest_backup_run_id: str | None = Field(
        description="Run identifier of the newest backup-run row."
    )
    latest_backup_run_started_at: str | None = Field(
        description="Start timestamp of the newest backup-run row."
    )
    latest_backup_run_status: str | None = Field(
        description="Status of the newest backup-run row."
    )


class BackupRunSummary(BaseModel):
    """Bounded summary of one backup-run metrics row."""

    id: int = Field(description="Database row identifier.")
    run_id: str | None = Field(description="Run identifier shared across tables.")
    backup_definition: str = Field(description="Backup definition name.")
    backup_type: BackupType = Field(description="Backup type: FULL, DIFF, or INCR.")
    archive_name: str | None = Field(description="Archive base name.")
    archive_deleted_at: str | None = Field(
        description="Timestamp when the archive was marked deleted."
    )
    run_started_at: str = Field(description="Run start timestamp.")
    run_finished_at: str | None = Field(description="Run finish timestamp.")
    duration_secs: float | None = Field(description="Overall run duration in seconds.")
    status: BackupRunStatus = Field(description="Overall backup-run status.")
    dar_exit_code: int | None = Field(description="dar process exit code.")
    failed_phase: str | None = Field(description="Phase in which the run failed.")
    archive_size_bytes: int | None = Field(description="Total archive size in bytes.")
    num_slices: int | None = Field(description="Number of archive slices.")
    verify_passed: bool | None = Field(description="Archive verification outcome.")
    restore_test_passed: bool | None = Field(description="Restore-test outcome.")
    par2_passed: bool | None = Field(description="PAR2 verification outcome.")
    prereq_status: str | None = Field(description="Prerequisite phase outcome.")
    postreq_status: str | None = Field(description="Postrequisite phase outcome.")


class BackupRunDetail(BackupRunSummary):
    """Detailed metrics for one backup run, excluding filesystem paths."""

    reference_archive_name: str | None = Field(
        description="Reference archive name for differential or incremental runs."
    )
    dar_backup_version: str | None = Field(
        description="dar-backup version that produced the metrics."
    )
    dar_version: str | None = Field(description="dar tool version.")
    dar_duration_secs: float | None = Field(
        description="dar execution duration in seconds."
    )
    verify_duration_secs: float | None = Field(
        description="Verification duration in seconds."
    )
    par2_duration_secs: float | None = Field(description="PAR2 duration in seconds.")
    catalog_updated: bool | None = Field(
        description="Whether the dar catalog was updated."
    )
    par2_size_bytes: int | None = Field(description="Total PAR2 size in bytes.")
    files_verified: int | None = Field(description="Number of files verified by dar.")
    restore_test_files_eligible: int | None = Field(
        description="Number of restore-test files eligible for selection."
    )
    restore_test_files_selected: int | None = Field(
        description="Number of restore-test files selected."
    )
    restore_test_files_passed: int | None = Field(
        description="Number of restore-test files that passed."
    )
    restore_test_files_failed: int | None = Field(
        description="Number of restore-test files that failed."
    )
    restore_test_files_skipped: int | None = Field(
        description="Number of restore-test files skipped."
    )
    restore_test_slices_total: int | None = Field(
        description="Total number of restore-test slices."
    )
    restore_test_slices_predicted: int | None = Field(
        description="Number of predicted restore-test slices."
    )
    restore_test_slices_extracted: int | None = Field(
        description="Number of extracted restore-test slices."
    )
    restore_test_slices_verified: int | None = Field(
        description="Number of verified restore-test slices."
    )
    restore_test_slices_unavailable: int | None = Field(
        description="Number of unavailable restore-test slices."
    )
    restore_test_unavailable_slice_numbers: str | None = Field(
        description="Persisted list of unavailable restore-test slice numbers."
    )
    restore_test_reason_code: str | None = Field(
        description="Restore-test reason code."
    )
    backup_dir_free_bytes: int | None = Field(
        description="Free bytes reported for backup storage."
    )
    hostname: str | None = Field(description="Hostname that produced the run.")
    inodes_saved: int | None = Field(description="Number of inodes saved.")
    hard_links_treated: int | None = Field(
        description="Number of hard links handled by dar."
    )
    inodes_changed_during_backup: int | None = Field(
        description="Number of inodes changed during the backup."
    )
    bytes_wasted: int | None = Field(description="Bytes wasted by dar.")
    inodes_metadata_only: int | None = Field(
        description="Number of inodes with metadata-only changes."
    )
    inodes_not_saved: int | None = Field(
        description="Number of unchanged inodes not saved."
    )
    inodes_failed: int | None = Field(
        description="Number of inodes that failed to save."
    )
    inodes_excluded: int | None = Field(description="Number of excluded inodes.")
    inodes_deleted: int | None = Field(
        description="Number of inodes recorded as deleted."
    )
    inodes_total: int | None = Field(description="Total number of inodes considered.")
    ea_saved: int | None = Field(description="Number of inodes with saved EAs.")
    fsa_saved: int | None = Field(description="Number of inodes with saved FSAs.")


class BackupRunsListing(BaseModel):
    """A bounded, paginated list of backup-run metrics."""

    database_status: MetricsDatabaseStatus = Field(
        description="Metrics database availability state."
    )
    runs: list[BackupRunSummary] = Field(description="Backup runs in this page.")
    total_count: int = Field(description="Total number of matching runs.")
    returned_count: int = Field(description="Number of runs in this page.")
    limit: int = Field(description="Maximum page size requested.")
    offset: int = Field(description="Number of runs skipped before this page.")
    next_offset: int | None = Field(
        description="Offset for the next page, or None when complete."
    )
    truncated: bool = Field(
        description="True when more matching runs exist beyond this page."
    )


class BackupRunResult(BaseModel):
    """Lookup result for one backup-run metrics row."""

    database_status: MetricsDatabaseStatus = Field(
        description="Metrics database availability state."
    )
    found: bool = Field(description="True when the requested run was found.")
    ambiguous: bool = Field(
        description="True when run_id matches multiple rows and row_id was omitted."
    )
    matching_rows: int = Field(
        description="Number of rows resolved by the supplied identifiers."
    )
    run: BackupRunDetail | None = Field(
        description="Detailed run metrics, or None when not found."
    )


class RestoreTestSampleSummary(BaseModel):
    """One restore-test sample without filesystem paths or free-form paths."""

    id: int = Field(description="Database row identifier.")
    run_id: str = Field(description="Run identifier shared with the backup run.")
    backup_definition: str = Field(description="Backup definition name.")
    archive_name: str = Field(description="Archive base name.")
    file_size_bytes: int | None = Field(
        description="Size of the sampled file in bytes."
    )
    result: RestoreTestResult = Field(description="Restore-test result.")
    fail_reason_code: str | None = Field(
        description="Stable failure reason code, if the sample failed."
    )
    tested_at: str = Field(description="Timestamp when the sample was tested.")


class RestoreTestSamplesListing(BaseModel):
    """A bounded, paginated list of restore-test samples."""

    database_status: MetricsDatabaseStatus = Field(
        description="Metrics database availability state."
    )
    samples: list[RestoreTestSampleSummary] = Field(
        description="Restore-test samples in this page."
    )
    total_count: int = Field(description="Total number of matching samples.")
    returned_count: int = Field(description="Number of samples in this page.")
    limit: int = Field(description="Maximum page size requested.")
    offset: int = Field(description="Number of samples skipped before this page.")
    next_offset: int | None = Field(
        description="Offset for the next page, or None when complete."
    )
    truncated: bool = Field(
        description="True when more matching samples exist beyond this page."
    )


class VerificationRunSummary(BaseModel):
    """Bounded summary of one verification-run metrics row."""

    id: int = Field(description="Database row identifier.")
    run_id: str = Field(description="Verification run identifier.")
    backup_definition: str = Field(description="Backup definition name.")
    archive_name: str = Field(description="Archive base name.")
    archive_type: BackupType | None = Field(
        description="Archive type: FULL, DIFF, or INCR."
    )
    started_at: str = Field(description="Verification start timestamp.")
    finished_at: str | None = Field(description="Verification finish timestamp.")
    duration_secs: float | None = Field(description="Verification duration in seconds.")
    status: VerificationRunStatus = Field(description="Verification status.")
    integrity_passed: bool | None = Field(
        description="Archive integrity verification outcome."
    )
    restore_test_passed: bool | None = Field(description="Restore-test outcome.")


class VerificationRunDetail(VerificationRunSummary):
    """Detailed verification metrics, excluding filesystem paths and summaries."""

    prereq_status: Literal["SUCCESS", "FAILURE"] | None = Field(
        description="Prerequisite phase outcome."
    )
    postreq_status: Literal["SUCCESS", "FAILURE"] | None = Field(
        description="Postrequisite phase outcome."
    )
    restore_test_files_eligible: int | None = Field(
        description="Number of restore-test files eligible for selection."
    )
    restore_test_files_selected: int | None = Field(
        description="Number of restore-test files selected."
    )
    restore_test_files_passed: int | None = Field(
        description="Number of restore-test files that passed."
    )
    restore_test_files_failed: int | None = Field(
        description="Number of restore-test files that failed."
    )
    restore_test_files_skipped: int | None = Field(
        description="Number of restore-test files skipped."
    )
    restore_test_slices_total: int | None = Field(
        description="Total number of restore-test slices."
    )
    restore_test_slices_predicted: int | None = Field(
        description="Number of predicted restore-test slices."
    )
    restore_test_slices_extracted: int | None = Field(
        description="Number of extracted restore-test slices."
    )
    restore_test_slices_verified: int | None = Field(
        description="Number of verified restore-test slices."
    )
    restore_test_slices_unavailable: int | None = Field(
        description="Number of unavailable restore-test slices."
    )
    restore_test_unavailable_slice_numbers: str | None = Field(
        description="Persisted JSON-encoded list of unavailable slice numbers."
    )
    restore_test_reason_code: str | None = Field(
        description="Restore-test reason code."
    )
    hostname: str | None = Field(description="Hostname that produced the run.")
    dar_backup_version: str | None = Field(
        description="dar-backup version that produced the metrics."
    )
    dar_version: str | None = Field(description="dar tool version.")


class VerificationRunsListing(BaseModel):
    """A bounded, paginated list of verification-run metrics."""

    database_status: MetricsDatabaseStatus = Field(
        description="Metrics database availability state."
    )
    runs: list[VerificationRunSummary] = Field(
        description="Verification runs in this page."
    )
    total_count: int = Field(description="Total number of matching runs.")
    returned_count: int = Field(description="Number of runs in this page.")
    limit: int = Field(description="Maximum page size requested.")
    offset: int = Field(description="Number of runs skipped before this page.")
    next_offset: int | None = Field(
        description="Offset for the next page, or None when complete."
    )
    truncated: bool = Field(
        description="True when more matching runs exist beyond this page."
    )


class VerificationRunResult(BaseModel):
    """Lookup result for one verification-run metrics row."""

    database_status: MetricsDatabaseStatus = Field(
        description="Metrics database availability state."
    )
    found: bool = Field(description="True when the requested run was found.")
    run: VerificationRunDetail | None = Field(
        description="Detailed verification metrics, or None when not found."
    )


class CleanupRunSummary(BaseModel):
    """One cleanup-run audit row, excluding free-form error summaries."""

    id: int = Field(description="Database row identifier.")
    run_id: str = Field(description="Cleanup invocation identifier.")
    started_at: str = Field(description="Cleanup start timestamp.")
    finished_at: str | None = Field(description="Cleanup finish timestamp.")
    duration_secs: float | None = Field(description="Cleanup duration in seconds.")
    mode: CleanupMode = Field(description="Cleanup selection mode.")
    dry_run: bool = Field(description="Whether the cleanup was a dry run.")
    backup_definition: str | None = Field(description="Backup definition name.")
    archive_name: str | None = Field(description="Archive base name.")
    archive_type: BackupType | None = Field(
        description="Archive type: FULL, DIFF, or INCR."
    )
    threshold_days: int | None = Field(description="Retention threshold in days.")
    status: CleanupRunStatus = Field(description="Cleanup status.")
    slices_matched: int | None = Field(description="Number of archive slices matched.")
    slices_deleted: int | None = Field(description="Number of archive slices deleted.")
    slices_failed: int | None = Field(
        description="Number of archive slices that failed."
    )
    par2_files_matched: int | None = Field(description="Number of PAR2 files matched.")
    par2_files_deleted: int | None = Field(description="Number of PAR2 files deleted.")
    par2_files_failed: int | None = Field(
        description="Number of PAR2 files that failed."
    )
    catalog_removed: bool | None = Field(
        description="Whether a catalog entry was removed."
    )
    metrics_marked: bool | None = Field(
        description="Whether metrics rows were marked deleted."
    )
    bytes_deleted: int | None = Field(description="Bytes reclaimed by cleanup.")
    backup_dir_free_bytes_before: int | None = Field(
        description="Free bytes before cleanup."
    )
    backup_dir_free_bytes_after: int | None = Field(
        description="Free bytes after cleanup."
    )
    hostname: str | None = Field(description="Hostname that produced the run.")
    dar_backup_version: str | None = Field(
        description="dar-backup version that produced the metrics."
    )


class CleanupRunsListing(BaseModel):
    """A bounded, paginated list of cleanup-run audit rows."""

    database_status: MetricsDatabaseStatus = Field(
        description="Metrics database availability state."
    )
    runs: list[CleanupRunSummary] = Field(description="Cleanup runs in this page.")
    total_count: int = Field(description="Total number of matching runs.")
    returned_count: int = Field(description="Number of runs in this page.")
    limit: int = Field(description="Maximum page size requested.")
    offset: int = Field(description="Number of runs skipped before this page.")
    next_offset: int | None = Field(
        description="Offset for the next page, or None when complete."
    )
    truncated: bool = Field(
        description="True when more matching runs exist beyond this page."
    )


class RestoreTestFailReason(BaseModel):
    """One stable restore-test failure reason code."""

    code: str = Field(description="Stable restore-test failure reason code.")


class RestoreTestFailReasonsListing(BaseModel):
    """A bounded, paginated list of restore-test failure reason codes."""

    database_status: MetricsDatabaseStatus = Field(
        description="Metrics database availability state."
    )
    reasons: list[RestoreTestFailReason] = Field(
        description="Failure reason codes in this page."
    )
    total_count: int = Field(description="Total number of matching reason codes.")
    returned_count: int = Field(description="Number of reason codes in this page.")
    limit: int = Field(description="Maximum page size requested.")
    offset: int = Field(description="Number of reason codes skipped before this page.")
    next_offset: int | None = Field(
        description="Offset for the next page, or None when complete."
    )
    truncated: bool = Field(
        description="True when more reason codes exist beyond this page."
    )


class DefinitionMetricsSummary(BaseModel):
    """Cross-table aggregate metrics for one backup definition."""

    backup_definition: str | None = Field(
        description="Backup definition name, or None for rows without one."
    )
    backup_runs_count: int = Field(description="Number of backup runs.")
    backup_success_count: int = Field(description="Number of successful backup runs.")
    backup_failure_count: int = Field(description="Number of failed backup runs.")
    archive_bytes_added_total: int = Field(
        description="Bytes in SUCCESS or WARNING backup archives."
    )
    verification_runs_count: int = Field(description="Number of verification runs.")
    verification_failure_count: int = Field(
        description="Number of failed verification runs."
    )
    restore_samples_passed: int = Field(
        description="Number of passed restore-test samples."
    )
    restore_samples_failed: int = Field(
        description="Number of failed restore-test samples."
    )
    cleanup_runs_count: int = Field(description="Number of cleanup rows.")
    cleanup_bytes_reclaimed_total: int = Field(
        description="Bytes reclaimed by real SUCCESS or PARTIAL cleanups."
    )


class MetricsSummary(BaseModel):
    """Cross-table aggregate metrics for the selected date range."""

    backup_runs_count: int = Field(description="Number of backup runs.")
    backup_success_count: int = Field(description="Number of successful backup runs.")
    backup_warning_count: int = Field(description="Number of warning backup runs.")
    backup_failure_count: int = Field(description="Number of failed backup runs.")
    backup_skipped_count: int = Field(description="Number of skipped backup runs.")
    backup_duration_secs_avg: float | None = Field(
        description="Average backup duration in seconds."
    )
    backup_duration_secs_min: float | None = Field(
        description="Minimum backup duration in seconds."
    )
    backup_duration_secs_max: float | None = Field(
        description="Maximum backup duration in seconds."
    )
    archive_bytes_added_total: int = Field(
        description="Bytes in SUCCESS or WARNING backup archives."
    )
    verification_runs_count: int = Field(description="Number of verification runs.")
    verification_success_count: int = Field(
        description="Number of successful verification runs."
    )
    verification_warning_count: int = Field(
        description="Number of warning verification runs."
    )
    verification_failure_count: int = Field(
        description="Number of failed verification runs."
    )
    verification_failure_rate: float | None = Field(
        description="Failed verification runs divided by all verification runs."
    )
    verification_duration_secs_avg: float | None = Field(
        description="Average verification duration in seconds."
    )
    restore_samples_count: int = Field(description="Number of restore-test samples.")
    restore_samples_passed: int = Field(
        description="Number of passed restore-test samples."
    )
    restore_samples_failed: int = Field(
        description="Number of failed restore-test samples."
    )
    restore_samples_skipped: int = Field(
        description="Number of skipped restore-test samples."
    )
    restore_failure_rate: float | None = Field(
        description="Failed samples divided by passed plus failed samples."
    )
    cleanup_runs_count: int = Field(description="Number of cleanup rows.")
    cleanup_success_count: int = Field(description="Number of successful cleanups.")
    cleanup_partial_count: int = Field(description="Number of partial cleanups.")
    cleanup_failure_count: int = Field(description="Number of failed cleanups.")
    cleanup_dry_run_count: int = Field(description="Number of dry-run cleanups.")
    cleanup_skipped_count: int = Field(description="Number of skipped cleanups.")
    cleanup_bytes_reclaimed_total: int = Field(
        description="Bytes reclaimed by real SUCCESS or PARTIAL cleanups."
    )
    cleanup_slices_deleted_total: int = Field(
        description="Archive slices deleted by real SUCCESS or PARTIAL cleanups."
    )
    cleanup_par2_files_deleted_total: int = Field(
        description="PAR2 files deleted by real SUCCESS or PARTIAL cleanups."
    )
    cleanup_duration_secs_avg: float | None = Field(
        description="Average cleanup duration in seconds."
    )
    by_definition: list[DefinitionMetricsSummary] = Field(
        description="Cross-table metrics for backup definitions in this page."
    )
    total_definitions: int = Field(description="Total number of definitions.")
    returned_definitions: int = Field(description="Number of definitions in this page.")
    limit: int = Field(description="Maximum definition page size requested.")
    offset: int = Field(description="Number of definitions skipped before this page.")
    next_offset: int | None = Field(
        description="Offset for the next definition page, or None when complete."
    )
    truncated: bool = Field(
        description="True when more definitions exist beyond this page."
    )


class MetricsSummaryResult(BaseModel):
    """Database state and optional aggregate summary."""

    database_status: MetricsDatabaseStatus = Field(
        description="Metrics database availability state."
    )
    summary: MetricsSummary | None = Field(
        description="Aggregate summary when available."
    )


class MetricsTimelineBucket(BaseModel):
    """Cross-table aggregate metrics for one UTC time bucket."""

    period_start: str = Field(description="UTC bucket start date in ISO format.")
    backup_runs_count: int = Field(description="Number of backup runs.")
    backup_success_count: int = Field(description="Number of successful backup runs.")
    backup_failure_count: int = Field(description="Number of failed backup runs.")
    archive_bytes_added_total: int = Field(
        description="Bytes in SUCCESS or WARNING backup archives."
    )
    backup_duration_secs_avg: float | None = Field(
        description="Average backup duration in seconds."
    )
    verification_runs_count: int = Field(description="Number of verification runs.")
    verification_failure_count: int = Field(
        description="Number of failed verification runs."
    )
    restore_samples_passed: int = Field(
        description="Number of passed restore-test samples."
    )
    restore_samples_failed: int = Field(
        description="Number of failed restore-test samples."
    )
    restore_samples_skipped: int = Field(
        description="Number of skipped restore-test samples."
    )
    cleanup_runs_count: int = Field(description="Number of cleanup rows.")
    cleanup_failure_count: int = Field(description="Number of failed cleanups.")
    cleanup_bytes_reclaimed_total: int = Field(
        description="Bytes reclaimed by real SUCCESS or PARTIAL cleanups."
    )


class MetricsTimeline(BaseModel):
    """A bounded, paginated cross-table metrics timeline."""

    database_status: MetricsDatabaseStatus = Field(
        description="Metrics database availability state."
    )
    bucket: MetricsTimeBucket = Field(description="Applied UTC time bucket size.")
    started_from: str | None = Field(description="Echoed inclusive start date.")
    started_to: str | None = Field(description="Echoed inclusive end date.")
    buckets: list[MetricsTimelineBucket] = Field(
        description="Timeline buckets in this page."
    )
    total_count: int = Field(description="Total number of matching buckets.")
    returned_count: int = Field(description="Number of buckets in this page.")
    limit: int = Field(description="Maximum page size requested.")
    offset: int = Field(description="Number of buckets skipped before this page.")
    next_offset: int | None = Field(
        description="Offset for the next page, or None when complete."
    )
    truncated: bool = Field(
        description="True when more matching buckets exist beyond this page."
    )


def validate_run_id(run_id: str) -> str:
    """Validate a metrics run identifier before any database access.

    Args:
        run_id: Run identifier requested by a client.

    Returns:
        The validated run identifier unchanged.

    Raises:
        TypeError: If run_id is not a string.
        ValueError: If run_id is empty, too long, or contains control characters.
    """
    if not isinstance(run_id, str):
        raise TypeError("run_id must be a string")
    if not run_id or not run_id.strip():
        raise ValueError("run_id must not be empty")
    if len(run_id) > MAX_RUN_ID_LENGTH:
        raise ValueError(f"run_id must be at most {MAX_RUN_ID_LENGTH} characters")
    if "\x00" in run_id or any(ord(character) < 32 for character in run_id):
        raise ValueError("run_id contains invalid characters")
    return run_id


def validate_row_id(row_id: int | None) -> int | None:
    """Validate an optional backup-run database row identifier.

    Args:
        row_id: Optional database primary key.

    Returns:
        The validated row identifier, or None when no selector was supplied.

    Raises:
        TypeError: If row_id is not an integer or None.
        ValueError: If row_id is less than one.
    """
    if row_id is None:
        return None
    if isinstance(row_id, bool) or not isinstance(row_id, int):
        raise TypeError("row_id must be an integer or None")
    if row_id < 1:
        raise ValueError("row_id must be >= 1")
    return row_id


def validate_backup_run_status(status: str | None) -> BackupRunStatus | None:
    """Validate and normalize an optional backup-run status filter.

    Args:
        status: Optional backup-run status.

    Returns:
        The normalized status, or None when no filter was supplied.

    Raises:
        TypeError: If status is not a string or None.
        ValueError: If status is not SUCCESS, WARNING, SKIPPED, or FAILURE.
    """
    if status is None:
        return None
    if not isinstance(status, str):
        raise TypeError("status must be a string")
    normalized = status.upper()
    if normalized not in _BACKUP_RUN_STATUSES:
        raise ValueError("status must be SUCCESS, WARNING, SKIPPED, or FAILURE")
    if normalized == "SUCCESS":
        return "SUCCESS"
    if normalized == "WARNING":
        return "WARNING"
    if normalized == "SKIPPED":
        return "SKIPPED"
    return "FAILURE"


def validate_verification_run_status(
    status: str | None,
) -> VerificationRunStatus | None:
    """Validate and normalize an optional verification-run status filter.

    Args:
        status: Optional verification-run status.

    Returns:
        The normalized status, or None when no filter was supplied.

    Raises:
        TypeError: If status is not a string or None.
        ValueError: If status is not SUCCESS, WARNING, or FAILURE.
    """
    if status is None:
        return None
    if not isinstance(status, str):
        raise TypeError("status must be a string")
    normalized = status.upper()
    if normalized not in _VERIFICATION_RUN_STATUSES:
        raise ValueError("status must be SUCCESS, WARNING, or FAILURE")
    if normalized == "SUCCESS":
        return "SUCCESS"
    if normalized == "WARNING":
        return "WARNING"
    return "FAILURE"


def validate_cleanup_mode(mode: str | None) -> CleanupMode | None:
    """Validate and normalize an optional cleanup-mode filter.

    Args:
        mode: Optional cleanup mode.

    Returns:
        The normalized mode, or None when no filter was supplied.

    Raises:
        TypeError: If mode is not a string or None.
        ValueError: If mode is not AGE_DIFF, AGE_INCR, or SPECIFIC.
    """
    if mode is None:
        return None
    if not isinstance(mode, str):
        raise TypeError("mode must be a string")
    normalized = mode.upper()
    if normalized not in _CLEANUP_MODES:
        raise ValueError("mode must be AGE_DIFF, AGE_INCR, or SPECIFIC")
    if normalized == "AGE_DIFF":
        return "AGE_DIFF"
    if normalized == "AGE_INCR":
        return "AGE_INCR"
    return "SPECIFIC"


def validate_cleanup_run_status(
    status: str | None,
) -> CleanupRunStatus | None:
    """Validate and normalize an optional cleanup-run status filter.

    Args:
        status: Optional cleanup-run status.

    Returns:
        The normalized status, or None when no filter was supplied.

    Raises:
        TypeError: If status is not a string or None.
        ValueError: If status is not SUCCESS, PARTIAL, FAILURE, DRY_RUN, or
            SKIPPED.
    """
    if status is None:
        return None
    if not isinstance(status, str):
        raise TypeError("status must be a string")
    normalized = status.upper()
    if normalized not in _CLEANUP_RUN_STATUSES:
        raise ValueError(
            "status must be SUCCESS, PARTIAL, FAILURE, DRY_RUN, or SKIPPED"
        )
    if normalized == "SUCCESS":
        return "SUCCESS"
    if normalized == "PARTIAL":
        return "PARTIAL"
    if normalized == "FAILURE":
        return "FAILURE"
    if normalized == "DRY_RUN":
        return "DRY_RUN"
    return "SKIPPED"


def validate_cleanup_dry_run(dry_run: bool | None) -> bool | None:
    """Validate an optional cleanup dry-run filter.

    Args:
        dry_run: Optional boolean dry-run value.

    Returns:
        The validated boolean, or None when no filter was supplied.

    Raises:
        TypeError: If dry_run is neither boolean nor None.
    """
    if dry_run is None:
        return None
    if not isinstance(dry_run, bool):
        raise TypeError("dry_run must be a boolean or None")
    return dry_run


def validate_archive_name_filter(archive_name: str | None) -> str | None:
    """Validate an optional exact archive-name filter.

    Args:
        archive_name: Optional archive base name.

    Returns:
        The validated archive name, or None when no filter was supplied.

    Raises:
        TypeError: If archive_name is not a string or None.
        ValueError: If archive_name is not a valid base archive name.
    """
    if archive_name is None:
        return None
    if not isinstance(archive_name, str):
        raise TypeError("archive_name must be a string")
    try:
        return validate_archive_name(archive_name)
    except ValueError as exc:
        raise ValueError(f"archive_name is invalid: {exc}") from exc


def validate_hostname_filter(hostname: str | None) -> str | None:
    """Validate an optional exact hostname filter.

    Args:
        hostname: Optional hostname value.

    Returns:
        The validated hostname, or None when no filter was supplied.

    Raises:
        TypeError: If hostname is not a string or None.
        ValueError: If hostname is empty, too long, or contains control
            characters.
    """
    if hostname is None:
        return None
    if not isinstance(hostname, str):
        raise TypeError("hostname must be a string")
    if not hostname.strip():
        raise ValueError("hostname must not be empty")
    if len(hostname) > MAX_HOSTNAME_LENGTH:
        raise ValueError(f"hostname must be at most {MAX_HOSTNAME_LENGTH} characters")
    if "\x00" in hostname or any(ord(character) < 32 for character in hostname):
        raise ValueError("hostname contains invalid characters")
    return hostname


def validate_date_range(
    date_from: str | None,
    date_to: str | None,
    *,
    from_name: str = "started_from",
    to_name: str = "started_to",
) -> tuple[str | None, str | None]:
    """Validate an optional inclusive UTC date range.

    Args:
        date_from: Optional inclusive start date in YYYY-MM-DD format.
        date_to: Optional inclusive end date in YYYY-MM-DD format.
        from_name: Parameter name used in validation messages.
        to_name: Parameter name used in validation messages.

    Returns:
        The validated start and end date strings.

    Raises:
        TypeError: If either bound is not a string or None.
        ValueError: If either bound is not a valid YYYY-MM-DD date or the
            start is later than the end.
    """
    validated: list[str | None] = []
    for value, name in ((date_from, from_name), (date_to, to_name)):
        if value is None:
            validated.append(None)
            continue
        if not isinstance(value, str):
            raise TypeError(f"{name} must be a string or None")
        if len(value) != 10 or value[4] != "-" or value[7] != "-":
            raise ValueError(f"{name} must use YYYY-MM-DD format")
        try:
            date.fromisoformat(value)
        except ValueError as exc:
            raise ValueError(f"{name} must be a valid calendar date") from exc
        validated.append(value)

    validated_from, validated_to = validated
    if (
        validated_from is not None
        and validated_to is not None
        and validated_from > validated_to
    ):
        raise ValueError(f"{from_name} must be <= {to_name}")
    return validated_from, validated_to


def validate_backup_failed_phase(
    failed_phase: str | None,
) -> BackupFailedPhase | None:
    """Validate and normalize an optional backup failed-phase filter.

    Args:
        failed_phase: Optional failed phase.

    Returns:
        The normalized phase, or None when no filter was supplied.

    Raises:
        TypeError: If failed_phase is not a string or None.
        ValueError: If failed_phase is not a known failed phase.
    """
    if failed_phase is None:
        return None
    if not isinstance(failed_phase, str):
        raise TypeError("failed_phase must be a string")
    normalized = failed_phase.upper()
    if normalized not in _BACKUP_FAILED_PHASES:
        raise ValueError(
            "failed_phase must be PREFLIGHT, PREREQ, DAR, CATALOG, VERIFY, or PAR2"
        )
    if normalized == "PREFLIGHT":
        return "PREFLIGHT"
    if normalized == "PREREQ":
        return "PREREQ"
    if normalized == "DAR":
        return "DAR"
    if normalized == "CATALOG":
        return "CATALOG"
    if normalized == "VERIFY":
        return "VERIFY"
    return "PAR2"


def validate_archive_deleted_filter(
    archive_deleted: bool | None,
) -> bool | None:
    """Validate an optional backup archive deletion-state filter.

    Args:
        archive_deleted: True for deleted archives, False for active archives,
            or None for no filter.

    Returns:
        The validated boolean, or None when no filter was supplied.

    Raises:
        TypeError: If archive_deleted is not boolean or None.
    """
    if archive_deleted is None:
        return None
    if not isinstance(archive_deleted, bool):
        raise TypeError("archive_deleted must be a boolean or None")
    return archive_deleted


def validate_metrics_time_bucket(bucket: str) -> MetricsTimeBucket:
    """Validate and normalize a metrics timeline bucket.

    Args:
        bucket: Requested bucket size.

    Returns:
        The normalized bucket size.

    Raises:
        TypeError: If bucket is not a string.
        ValueError: If bucket is not DAY, WEEK, or MONTH.
    """
    if not isinstance(bucket, str):
        raise TypeError("bucket must be a string")
    normalized = bucket.upper()
    if normalized not in _TIME_BUCKETS:
        raise ValueError("bucket must be DAY, WEEK, or MONTH")
    if normalized == "DAY":
        return "DAY"
    if normalized == "WEEK":
        return "WEEK"
    return "MONTH"


def validate_restore_test_result(
    result: str | None,
) -> RestoreTestResult | None:
    """Validate and normalize an optional restore-test result filter.

    Args:
        result: Optional restore-test result.

    Returns:
        The normalized result, or None when no filter was supplied.

    Raises:
        TypeError: If result is not a string or None.
        ValueError: If result is not PASS, FAIL, or SKIP.
    """
    if result is None:
        return None
    if not isinstance(result, str):
        raise TypeError("result must be a string")
    normalized = result.upper()
    if normalized not in _RESTORE_TEST_RESULTS:
        raise ValueError("result must be PASS, FAIL, or SKIP")
    if normalized == "PASS":
        return "PASS"
    if normalized == "FAIL":
        return "FAIL"
    return "SKIP"


def _normalize_database_path(db_path: Path | None) -> Path | None:
    """Validate and normalize the configured metrics database path.

    Args:
        db_path: Configured metrics database path, or None when disabled.

    Returns:
        A resolved path, or None when metrics are disabled.

    Raises:
        TypeError: If db_path is not a pathlib.Path or None.
    """
    if db_path is None:
        return None
    if not isinstance(db_path, Path):
        raise TypeError("db_path must be a pathlib.Path or None")
    return db_path.resolve(strict=False)


def _connect_readonly(db_path: Path) -> sqlite3.Connection:
    """Open a metrics database connection with read-only URI mode.

    Args:
        db_path: Existing metrics database path.

    Returns:
        A read-only SQLite connection.

    Raises:
        sqlite3.Error: If the database cannot be opened or configured.
    """
    normalized = _normalize_database_path(db_path)
    if normalized is None:
        raise ValueError("db_path must not be None")
    connection = sqlite3.connect(
        f"{normalized.as_uri()}?mode=ro",
        uri=True,
        timeout=5.0,
    )
    try:
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA query_only=ON")
    except sqlite3.Error:
        connection.close()
        raise
    return connection


def _table_names(connection: sqlite3.Connection) -> set[str]:
    """Return table names present in a metrics database.

    Args:
        connection: Open metrics database connection.

    Returns:
        All non-internal table names in the database.
    """
    rows = connection.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table'"
    ).fetchall()
    return {str(row["name"]) for row in rows}


def _open_metrics_database(
    db_path: Path | None,
    *,
    required_tables: frozenset[str] = _CORE_TABLES,
) -> tuple[MetricsDatabaseStatus, sqlite3.Connection | None]:
    """Classify and open the optional metrics database for reading.

    Args:
        db_path: Configured metrics database path, or None when disabled.
        required_tables: Tables that must exist for the requested operation.

    Returns:
        A database status and an open connection when the database is usable.
    """
    normalized = _normalize_database_path(db_path)
    if normalized is None:
        return "NOT_CONFIGURED", None

    connection: sqlite3.Connection | None = None
    try:
        if not normalized.exists():
            return "NOT_CREATED", None
        if not normalized.is_file():
            return "UNAVAILABLE", None
        connection = _connect_readonly(normalized)
        tables = _table_names(connection)
        if not required_tables.issubset(tables):
            connection.close()
            return "INCOMPATIBLE", None
        return "AVAILABLE", connection
    except (OSError, sqlite3.Error) as exc:
        logger.warning(
            "Unable to read metrics database %s: %s",
            normalized,
            exc,
        )
        if connection is not None:
            connection.close()
        return "UNAVAILABLE", None


def _count_rows(connection: sqlite3.Connection, table_name: str) -> int:
    """Count rows in a known metrics table.

    Args:
        connection: Open metrics database connection.
        table_name: One of the known metrics table names.

    Returns:
        The number of rows in the table.

    Raises:
        sqlite3.Error: If the count query fails or produces an invalid value.
    """
    row = connection.execute(_COUNT_SQL[table_name]).fetchone()
    if row is None or isinstance(row[0], bool) or not isinstance(row[0], int):
        raise sqlite3.DatabaseError(f"Unexpected row count result for {table_name}")
    return row[0]


def _apply_optional_string_filter(
    clauses: list[str],
    parameters: list[object],
    column_expression: str,
    value: str | None,
) -> None:
    """Append a fixed parameterized equality predicate when a value is present.

    Args:
        clauses: Mutable SQL predicate list.
        parameters: Mutable parameter list matching the predicates.
        column_expression: Fixed internal column expression.
        value: Optional filter value.
    """
    if value is None:
        return
    clauses.append(f"{column_expression} = ?")
    parameters.append(value)


def _restore_sample_archive_type_clause(table_alias: str) -> str:
    """Return the fixed predicate resolving sample archive type through backup_runs.

    Args:
        table_alias: Fixed internal alias for restore_test_samples.

    Returns:
        SQL `EXISTS` predicate containing one `?` placeholder.
    """
    return (
        "EXISTS ("
        "SELECT 1 FROM backup_runs AS archive_type_run "
        f"WHERE archive_type_run.run_id = {table_alias}.run_id "
        f"AND archive_type_run.backup_definition = {table_alias}.backup_definition "
        f"AND archive_type_run.archive_name = {table_alias}.archive_name "
        "AND archive_type_run.backup_type = ?"
        ")"
    )


def _metric_filter_clause(
    *,
    table_alias: str,
    timestamp_column: str,
    backup_definition: str | None,
    archive_type: str | None,
    started_from: str | None,
    started_to: str | None,
    archive_type_source: Literal[
        "backup_type",
        "archive_type",
        "restore_sample",
    ]
    | None = None,
) -> tuple[str, list[object]]:
    """Build common parameterized metrics filters for one table.

    Args:
        table_alias: Fixed internal SQL table alias.
        timestamp_column: Fixed internal timestamp column name.
        backup_definition: Optional exact definition filter.
        archive_type: Optional FULL, DIFF, or INCR filter.
        started_from: Optional inclusive UTC date filter.
        started_to: Optional inclusive UTC date filter.
        archive_type_source: Internal mapping of archive type for the table.

    Returns:
        A SQL WHERE clause, including a leading space, and its parameters.

    Raises:
        ValueError: If archive_type is supplied without a source mapping.
    """
    clauses: list[str] = []
    parameters: list[object] = []
    _apply_optional_string_filter(
        clauses,
        parameters,
        f"{table_alias}.backup_definition",
        backup_definition,
    )
    if archive_type is not None:
        if archive_type_source == "backup_type":
            _apply_optional_string_filter(
                clauses,
                parameters,
                f"{table_alias}.backup_type",
                archive_type,
            )
        elif archive_type_source == "archive_type":
            _apply_optional_string_filter(
                clauses,
                parameters,
                f"{table_alias}.archive_type",
                archive_type,
            )
        elif archive_type_source == "restore_sample":
            clauses.append(_restore_sample_archive_type_clause(table_alias))
            parameters.append(archive_type)
        else:
            raise ValueError("archive_type filter is missing a source mapping")
    if started_from is not None:
        clauses.append(f"date(datetime({table_alias}.{timestamp_column})) >= ?")
        parameters.append(started_from)
    if started_to is not None:
        clauses.append(f"date(datetime({table_alias}.{timestamp_column})) <= ?")
        parameters.append(started_to)
    where_clause = ""
    if clauses:
        where_clause = " WHERE " + " AND ".join(clauses)
    return where_clause, parameters


def _timeline_bucket_expression(
    table_alias: str,
    timestamp_column: str,
    bucket: MetricsTimeBucket,
) -> str:
    """Return the fixed SQLite expression for a timeline bucket.

    Args:
        table_alias: Fixed internal SQL table alias.
        timestamp_column: Fixed internal timestamp column name.
        bucket: Validated bucket size.

    Returns:
        SQLite expression yielding an ISO date bucket start.
    """
    timestamp_expression = f"datetime({table_alias}.{timestamp_column})"
    if bucket == "DAY":
        return f"strftime('%Y-%m-%d', {timestamp_expression})"
    if bucket == "WEEK":
        return f"date({timestamp_expression}, 'weekday 0', '-6 days')"
    return f"strftime('%Y-%m-01', {timestamp_expression})"


def _rate(numerator: int, denominator: int) -> float | None:
    """Return a rate as a fraction, or None for a zero denominator.

    Args:
        numerator: Count of matching events.
        denominator: Count of eligible events.

    Returns:
        The fraction in the range zero through one, or None.
    """
    if denominator == 0:
        return None
    return numerator / denominator


def get_metrics_status(db_path: Path | None) -> MetricsStatus:
    """Return availability and summary counts for the optional metrics database.

    Args:
        db_path: Configured metrics database path, or None when disabled.

    Returns:
        Structured database status, counts, and latest backup-run metadata.
    """
    normalized = _normalize_database_path(db_path)
    database_status, connection = _open_metrics_database(normalized)
    if connection is None:
        return MetricsStatus(
            database_status=database_status,
            backup_runs_count=None,
            restore_test_samples_count=None,
            verification_runs_count=None,
            cleanup_runs_count=None,
            latest_verification_started_at=None,
            latest_cleanup_started_at=None,
            latest_backup_run_id=None,
            latest_backup_run_started_at=None,
            latest_backup_run_status=None,
        )

    try:
        tables = _table_names(connection)
        counts = {
            table_name: (
                _count_rows(connection, table_name) if table_name in tables else None
            )
            for table_name in _KNOWN_TABLES
        }
        latest_verification = (
            connection.execute(
                """
                SELECT started_at
                FROM verification_runs
                ORDER BY started_at DESC, id DESC
                LIMIT 1
                """
            ).fetchone()
            if "verification_runs" in tables
            else None
        )
        latest_cleanup = (
            connection.execute(
                """
                SELECT started_at
                FROM cleanup_runs
                ORDER BY started_at DESC, id DESC
                LIMIT 1
                """
            ).fetchone()
            if "cleanup_runs" in tables
            else None
        )
        latest = connection.execute(
            """
            SELECT run_id, run_started_at, status
            FROM backup_runs
            ORDER BY run_started_at DESC, id DESC
            LIMIT 1
            """
        ).fetchone()
        return MetricsStatus(
            database_status="AVAILABLE",
            backup_runs_count=counts["backup_runs"],
            restore_test_samples_count=counts["restore_test_samples"],
            verification_runs_count=counts["verification_runs"],
            cleanup_runs_count=counts["cleanup_runs"],
            latest_verification_started_at=(
                latest_verification["started_at"]
                if latest_verification is not None
                else None
            ),
            latest_cleanup_started_at=(
                latest_cleanup["started_at"] if latest_cleanup is not None else None
            ),
            latest_backup_run_id=(latest["run_id"] if latest is not None else None),
            latest_backup_run_started_at=(
                latest["run_started_at"] if latest is not None else None
            ),
            latest_backup_run_status=(latest["status"] if latest is not None else None),
        )
    except sqlite3.Error as exc:
        logger.warning(
            "Unable to query metrics database %s: %s",
            normalized,
            exc,
        )
        return MetricsStatus(
            database_status="UNAVAILABLE",
            backup_runs_count=None,
            restore_test_samples_count=None,
            verification_runs_count=None,
            cleanup_runs_count=None,
            latest_verification_started_at=None,
            latest_cleanup_started_at=None,
            latest_backup_run_id=None,
            latest_backup_run_started_at=None,
            latest_backup_run_status=None,
        )
    finally:
        connection.close()


def _backup_run_summary_from_row(row: sqlite3.Row) -> BackupRunSummary:
    """Build a bounded backup-run summary from one SQLite row.

    Args:
        row: Row containing the summary columns.

    Returns:
        The backup-run summary model.
    """
    return BackupRunSummary(
        id=row["id"],
        run_id=row["run_id"],
        backup_definition=row["backup_definition"],
        backup_type=row["backup_type"],
        archive_name=row["archive_name"],
        archive_deleted_at=row["archive_deleted_at"],
        run_started_at=row["run_started_at"],
        run_finished_at=row["run_finished_at"],
        duration_secs=row["duration_secs"],
        status=row["status"],
        dar_exit_code=row["dar_exit_code"],
        failed_phase=row["failed_phase"],
        archive_size_bytes=row["archive_size_bytes"],
        num_slices=row["num_slices"],
        verify_passed=row["verify_passed"],
        restore_test_passed=row["restore_test_passed"],
        par2_passed=row["par2_passed"],
        prereq_status=row["prereq_status"],
        postreq_status=row["postreq_status"],
    )


def _backup_run_detail_from_row(row: sqlite3.Row) -> BackupRunDetail:
    """Build detailed backup-run metrics from one SQLite row.

    Args:
        row: Row containing the detail columns.

    Returns:
        The detailed backup-run model.
    """
    summary = _backup_run_summary_from_row(row)
    return BackupRunDetail(
        **summary.model_dump(),
        reference_archive_name=row["reference_archive_name"],
        dar_backup_version=row["dar_backup_version"],
        dar_version=row["dar_version"],
        dar_duration_secs=row["dar_duration_secs"],
        verify_duration_secs=row["verify_duration_secs"],
        par2_duration_secs=row["par2_duration_secs"],
        catalog_updated=row["catalog_updated"],
        par2_size_bytes=row["par2_size_bytes"],
        files_verified=row["files_verified"],
        restore_test_files_eligible=row["restore_test_files_eligible"],
        restore_test_files_selected=row["restore_test_files_selected"],
        restore_test_files_passed=row["restore_test_files_passed"],
        restore_test_files_failed=row["restore_test_files_failed"],
        restore_test_files_skipped=row["restore_test_files_skipped"],
        restore_test_slices_total=row["restore_test_slices_total"],
        restore_test_slices_predicted=row["restore_test_slices_predicted"],
        restore_test_slices_extracted=row["restore_test_slices_extracted"],
        restore_test_slices_verified=row["restore_test_slices_verified"],
        restore_test_slices_unavailable=row["restore_test_slices_unavailable"],
        restore_test_unavailable_slice_numbers=row[
            "restore_test_unavailable_slice_numbers"
        ],
        restore_test_reason_code=row["restore_test_reason_code"],
        backup_dir_free_bytes=row["backup_dir_free_bytes"],
        hostname=row["hostname"],
        inodes_saved=row["inodes_saved"],
        hard_links_treated=row["hard_links_treated"],
        inodes_changed_during_backup=row["inodes_changed_during_backup"],
        bytes_wasted=row["bytes_wasted"],
        inodes_metadata_only=row["inodes_metadata_only"],
        inodes_not_saved=row["inodes_not_saved"],
        inodes_failed=row["inodes_failed"],
        inodes_excluded=row["inodes_excluded"],
        inodes_deleted=row["inodes_deleted"],
        inodes_total=row["inodes_total"],
        ea_saved=row["ea_saved"],
        fsa_saved=row["fsa_saved"],
    )


def _verification_run_summary_from_row(
    row: sqlite3.Row,
) -> VerificationRunSummary:
    """Build a bounded verification-run summary from one SQLite row.

    Args:
        row: Row containing the verification summary columns.

    Returns:
        The verification-run summary model.
    """
    return VerificationRunSummary(
        id=row["id"],
        run_id=row["run_id"],
        backup_definition=row["backup_definition"],
        archive_name=row["archive_name"],
        archive_type=row["archive_type"],
        started_at=row["started_at"],
        finished_at=row["finished_at"],
        duration_secs=row["duration_secs"],
        status=row["status"],
        integrity_passed=row["integrity_passed"],
        restore_test_passed=row["restore_test_passed"],
    )


def _verification_run_detail_from_row(
    row: sqlite3.Row,
) -> VerificationRunDetail:
    """Build detailed verification metrics from one SQLite row.

    Args:
        row: Row containing the verification detail columns.

    Returns:
        The detailed verification-run model.
    """
    summary = _verification_run_summary_from_row(row)
    return VerificationRunDetail(
        **summary.model_dump(),
        prereq_status=row["prereq_status"],
        postreq_status=row["postreq_status"],
        restore_test_files_eligible=row["restore_test_files_eligible"],
        restore_test_files_selected=row["restore_test_files_selected"],
        restore_test_files_passed=row["restore_test_files_passed"],
        restore_test_files_failed=row["restore_test_files_failed"],
        restore_test_files_skipped=row["restore_test_files_skipped"],
        restore_test_slices_total=row["restore_test_slices_total"],
        restore_test_slices_predicted=row["restore_test_slices_predicted"],
        restore_test_slices_extracted=row["restore_test_slices_extracted"],
        restore_test_slices_verified=row["restore_test_slices_verified"],
        restore_test_slices_unavailable=row["restore_test_slices_unavailable"],
        restore_test_unavailable_slice_numbers=row[
            "restore_test_unavailable_slice_numbers"
        ],
        restore_test_reason_code=row["restore_test_reason_code"],
        hostname=row["hostname"],
        dar_backup_version=row["dar_backup_version"],
        dar_version=row["dar_version"],
    )


def _cleanup_run_from_row(row: sqlite3.Row) -> CleanupRunSummary:
    """Build one cleanup-run audit model from one SQLite row.

    Args:
        row: Row containing the cleanup columns.

    Returns:
        The cleanup-run model.
    """
    return CleanupRunSummary(
        id=row["id"],
        run_id=row["run_id"],
        started_at=row["started_at"],
        finished_at=row["finished_at"],
        duration_secs=row["duration_secs"],
        mode=row["mode"],
        dry_run=row["dry_run"],
        backup_definition=row["backup_definition"],
        archive_name=row["archive_name"],
        archive_type=row["archive_type"],
        threshold_days=row["threshold_days"],
        status=row["status"],
        slices_matched=row["slices_matched"],
        slices_deleted=row["slices_deleted"],
        slices_failed=row["slices_failed"],
        par2_files_matched=row["par2_files_matched"],
        par2_files_deleted=row["par2_files_deleted"],
        par2_files_failed=row["par2_files_failed"],
        catalog_removed=row["catalog_removed"],
        metrics_marked=row["metrics_marked"],
        bytes_deleted=row["bytes_deleted"],
        backup_dir_free_bytes_before=row["backup_dir_free_bytes_before"],
        backup_dir_free_bytes_after=row["backup_dir_free_bytes_after"],
        hostname=row["hostname"],
        dar_backup_version=row["dar_backup_version"],
    )


def list_backup_runs(
    db_path: Path | None,
    *,
    backup_definition: str | None = None,
    backup_type: str | None = None,
    status: str | None = None,
    archive_name: str | None = None,
    hostname: str | None = None,
    failed_phase: str | None = None,
    archive_deleted: bool | None = None,
    started_from: str | None = None,
    started_to: str | None = None,
    limit: int = DEFAULT_LIST_LIMIT,
    offset: int = 0,
) -> BackupRunsListing:
    """List backup-run metrics from the optional SQLite database.

    Args:
        db_path: Configured metrics database path, or None when disabled.
        backup_definition: Optional exact backup definition filter.
        backup_type: Optional FULL, DIFF, or INCR filter.
        status: Optional backup-run status filter.
        archive_name: Optional exact archive base-name filter.
        hostname: Optional exact hostname filter.
        failed_phase: Optional failed-phase filter.
        archive_deleted: Optional deletion-state filter.
        started_from: Optional inclusive UTC start date.
        started_to: Optional inclusive UTC end date.
        limit: Maximum number of rows to return; must be 1 through 100.
        offset: Number of rows to skip; must be >= 0.

    Returns:
        A bounded, paginated backup-run listing.

    Raises:
        TypeError: If a filter or pagination value has an invalid type.
        ValueError: If a filter or pagination value has an invalid value.
    """
    backup_definition, normalized_type = validate_archive_filters(
        backup_definition,
        backup_type,
    )
    normalized_status = validate_backup_run_status(status)
    normalized_archive_name = validate_archive_name_filter(archive_name)
    normalized_hostname = validate_hostname_filter(hostname)
    normalized_failed_phase = validate_backup_failed_phase(failed_phase)
    normalized_archive_deleted = validate_archive_deleted_filter(archive_deleted)
    started_from, started_to = validate_date_range(started_from, started_to)
    limit = validate_limit(limit)
    offset = validate_offset(offset)
    normalized_db = _normalize_database_path(db_path)
    database_status, connection = _open_metrics_database(normalized_db)
    if connection is None:
        return BackupRunsListing(
            database_status=database_status,
            runs=[],
            total_count=0,
            returned_count=0,
            limit=limit,
            offset=offset,
            next_offset=None,
            truncated=False,
        )

    base_where, parameters = _metric_filter_clause(
        table_alias="b",
        timestamp_column="run_started_at",
        backup_definition=backup_definition,
        archive_type=normalized_type,
        started_from=started_from,
        started_to=started_to,
        archive_type_source="backup_type",
    )
    conditions: list[str] = []
    if base_where:
        conditions.append(base_where.removeprefix(" WHERE "))
    _apply_optional_string_filter(conditions, parameters, "b.status", normalized_status)
    _apply_optional_string_filter(
        conditions,
        parameters,
        "b.archive_name",
        normalized_archive_name,
    )
    _apply_optional_string_filter(
        conditions,
        parameters,
        "b.hostname",
        normalized_hostname,
    )
    _apply_optional_string_filter(
        conditions,
        parameters,
        "b.failed_phase",
        normalized_failed_phase,
    )
    if normalized_archive_deleted is not None:
        if normalized_archive_deleted:
            conditions.append("b.archive_deleted_at IS NOT NULL")
        else:
            conditions.append("b.archive_deleted_at IS NULL")
    where_clause = ""
    if conditions:
        where_clause = " WHERE " + " AND ".join(conditions)

    try:
        count_row = connection.execute(
            "SELECT COUNT(*) FROM backup_runs AS b" + where_clause,
            parameters,
        ).fetchone()
        if count_row is None:
            raise sqlite3.DatabaseError("Backup-run count query returned no row")
        total_count = int(count_row[0])
        rows = connection.execute(
            "SELECT "
            + _BACKUP_RUN_SUMMARY_COLUMNS
            + " FROM backup_runs AS b"
            + where_clause
            + " ORDER BY b.run_started_at DESC, b.id DESC LIMIT ? OFFSET ?",
            [*parameters, limit, offset],
        ).fetchall()
        runs = [_backup_run_summary_from_row(row) for row in rows]
        returned_count = len(runs)
        has_more = offset + returned_count < total_count
        return BackupRunsListing(
            database_status="AVAILABLE",
            runs=runs,
            total_count=total_count,
            returned_count=returned_count,
            limit=limit,
            offset=offset,
            next_offset=offset + returned_count if has_more else None,
            truncated=has_more,
        )
    except sqlite3.Error as exc:
        logger.warning(
            "Unable to query backup-run metrics in %s: %s",
            normalized_db,
            exc,
        )
        return BackupRunsListing(
            database_status="UNAVAILABLE",
            runs=[],
            total_count=0,
            returned_count=0,
            limit=limit,
            offset=offset,
            next_offset=None,
            truncated=False,
        )
    finally:
        connection.close()


def get_backup_run(
    db_path: Path | None,
    run_id: str,
    *,
    row_id: int | None = None,
) -> BackupRunResult:
    """Return detailed metrics for one backup run.

    Args:
        db_path: Configured metrics database path, or None when disabled.
        run_id: Run identifier to look up.
        row_id: Optional database row identifier from list_backup_runs.

    Returns:
        A lookup result containing detailed metrics when one row is resolved.
        Multiple rows sharing run_id are reported as ambiguous when row_id is
        omitted.

    Raises:
        TypeError: If run_id, row_id, or db_path has an invalid type.
        ValueError: If run_id or row_id is invalid.
    """
    run_id = validate_run_id(run_id)
    row_id = validate_row_id(row_id)
    normalized_db = _normalize_database_path(db_path)
    database_status, connection = _open_metrics_database(normalized_db)
    if connection is None:
        return BackupRunResult(
            database_status=database_status,
            found=False,
            ambiguous=False,
            matching_rows=0,
            run=None,
        )

    try:
        if row_id is not None:
            row = connection.execute(
                "SELECT "
                + _BACKUP_RUN_DETAIL_COLUMNS
                + " FROM backup_runs WHERE run_id = ? AND id = ?",
                (run_id, row_id),
            ).fetchone()
            if row is None:
                return BackupRunResult(
                    database_status="AVAILABLE",
                    found=False,
                    ambiguous=False,
                    matching_rows=0,
                    run=None,
                )
            return BackupRunResult(
                database_status="AVAILABLE",
                found=True,
                ambiguous=False,
                matching_rows=1,
                run=_backup_run_detail_from_row(row),
            )

        count_row = connection.execute(
            "SELECT COUNT(*) FROM backup_runs WHERE run_id = ?",
            (run_id,),
        ).fetchone()
        if count_row is None:
            raise sqlite3.DatabaseError("Backup-run count query returned no row")
        matching_rows = int(count_row[0])
        if matching_rows == 0:
            return BackupRunResult(
                database_status="AVAILABLE",
                found=False,
                ambiguous=False,
                matching_rows=0,
                run=None,
            )
        if matching_rows > 1:
            return BackupRunResult(
                database_status="AVAILABLE",
                found=False,
                ambiguous=True,
                matching_rows=matching_rows,
                run=None,
            )

        row = connection.execute(
            "SELECT "
            + _BACKUP_RUN_DETAIL_COLUMNS
            + " FROM backup_runs WHERE run_id = ?",
            (run_id,),
        ).fetchone()
        if row is None:
            return BackupRunResult(
                database_status="AVAILABLE",
                found=False,
                ambiguous=False,
                matching_rows=0,
                run=None,
            )
        return BackupRunResult(
            database_status="AVAILABLE",
            found=True,
            ambiguous=False,
            matching_rows=1,
            run=_backup_run_detail_from_row(row),
        )
    except sqlite3.Error as exc:
        logger.warning(
            "Unable to query backup-run metrics in %s: %s",
            normalized_db,
            exc,
        )
        return BackupRunResult(
            database_status="UNAVAILABLE",
            found=False,
            ambiguous=False,
            matching_rows=0,
            run=None,
        )
    finally:
        connection.close()


def list_restore_test_samples(
    db_path: Path | None,
    run_id: str,
    *,
    result: str | None = None,
    archive_type: str | None = None,
    archive_name: str | None = None,
    tested_from: str | None = None,
    tested_to: str | None = None,
    limit: int = DEFAULT_LIST_LIMIT,
    offset: int = 0,
) -> RestoreTestSamplesListing:
    """List path-free restore-test samples for one run.

    Args:
        db_path: Configured metrics database path, or None when disabled.
        run_id: Run identifier whose samples should be listed.
        result: Optional PASS, FAIL, or SKIP filter.
        archive_type: Optional FULL, DIFF, or INCR filter.
        archive_name: Optional exact archive base-name filter.
        tested_from: Optional inclusive UTC start date.
        tested_to: Optional inclusive UTC end date.
        limit: Maximum number of samples to return; must be 1 through 100.
        offset: Number of samples to skip; must be >= 0.

    Returns:
        A bounded, paginated restore-test sample listing.

    Raises:
        TypeError: If run_id, result, or pagination values have invalid types.
        ValueError: If run_id, result, or pagination values are invalid.
    """
    run_id = validate_run_id(run_id)
    normalized_result = validate_restore_test_result(result)
    _, normalized_type = validate_archive_filters(None, archive_type)
    normalized_archive_name = validate_archive_name_filter(archive_name)
    tested_from, tested_to = validate_date_range(
        tested_from,
        tested_to,
        from_name="tested_from",
        to_name="tested_to",
    )
    limit = validate_limit(limit)
    offset = validate_offset(offset)
    normalized_db = _normalize_database_path(db_path)
    database_status, connection = _open_metrics_database(normalized_db)
    if connection is None:
        return RestoreTestSamplesListing(
            database_status=database_status,
            samples=[],
            total_count=0,
            returned_count=0,
            limit=limit,
            offset=offset,
            next_offset=None,
            truncated=False,
        )

    base_where, parameters = _metric_filter_clause(
        table_alias="s",
        timestamp_column="tested_at",
        backup_definition=None,
        archive_type=normalized_type,
        started_from=tested_from,
        started_to=tested_to,
        archive_type_source="restore_sample",
    )
    conditions: list[str] = []
    if base_where:
        conditions.append(base_where.removeprefix(" WHERE "))
    conditions.append("s.run_id = ?")
    parameters.append(run_id)
    _apply_optional_string_filter(
        conditions,
        parameters,
        "s.archive_name",
        normalized_archive_name,
    )
    if normalized_result is not None:
        conditions.append("s.result = ?")
        parameters.append(normalized_result)
    where_clause = " WHERE " + " AND ".join(conditions)

    try:
        count_row = connection.execute(
            "SELECT COUNT(*) FROM restore_test_samples AS s" + where_clause,
            parameters,
        ).fetchone()
        if count_row is None:
            raise sqlite3.DatabaseError("Restore-sample count query returned no row")
        total_count = int(count_row[0])
        rows = connection.execute(
            """
            SELECT
                s.id,
                s.run_id,
                s.backup_definition,
                s.archive_name,
                s.file_size_bytes,
                s.result,
                s.tested_at,
                reasons.code AS fail_reason_code
            FROM restore_test_samples AS s
            LEFT JOIN restore_test_fail_reasons AS reasons
                ON reasons.id = s.fail_reason_id
            """
            + where_clause
            + " ORDER BY s.id ASC LIMIT ? OFFSET ?",
            [*parameters, limit, offset],
        ).fetchall()
        samples = [
            RestoreTestSampleSummary(
                id=row["id"],
                run_id=row["run_id"],
                backup_definition=row["backup_definition"],
                archive_name=row["archive_name"],
                file_size_bytes=row["file_size_bytes"],
                result=row["result"],
                fail_reason_code=row["fail_reason_code"],
                tested_at=row["tested_at"],
            )
            for row in rows
        ]
        returned_count = len(samples)
        has_more = offset + returned_count < total_count
        return RestoreTestSamplesListing(
            database_status="AVAILABLE",
            samples=samples,
            total_count=total_count,
            returned_count=returned_count,
            limit=limit,
            offset=offset,
            next_offset=offset + returned_count if has_more else None,
            truncated=has_more,
        )
    except sqlite3.Error as exc:
        logger.warning(
            "Unable to query restore-test samples in %s: %s",
            normalized_db,
            exc,
        )
        return RestoreTestSamplesListing(
            database_status="UNAVAILABLE",
            samples=[],
            total_count=0,
            returned_count=0,
            limit=limit,
            offset=offset,
            next_offset=None,
            truncated=False,
        )
    finally:
        connection.close()


def list_verification_runs(
    db_path: Path | None,
    *,
    backup_definition: str | None = None,
    archive_type: str | None = None,
    status: str | None = None,
    archive_name: str | None = None,
    hostname: str | None = None,
    started_from: str | None = None,
    started_to: str | None = None,
    limit: int = DEFAULT_LIST_LIMIT,
    offset: int = 0,
) -> VerificationRunsListing:
    """List verification-run metrics from the optional SQLite database.

    Args:
        db_path: Configured metrics database path, or None when disabled.
        backup_definition: Optional exact backup definition filter.
        archive_type: Optional FULL, DIFF, or INCR filter.
        status: Optional verification-run status filter.
        archive_name: Optional exact archive base-name filter.
        hostname: Optional exact hostname filter.
        started_from: Optional inclusive UTC start date.
        started_to: Optional inclusive UTC end date.
        limit: Maximum number of rows to return; must be 1 through 100.
        offset: Number of rows to skip; must be >= 0.

    Returns:
        A bounded, paginated verification-run listing.

    Raises:
        TypeError: If a filter or pagination value has an invalid type.
        ValueError: If a filter or pagination value has an invalid value.
    """
    backup_definition, normalized_type = validate_archive_filters(
        backup_definition,
        archive_type,
    )
    normalized_status = validate_verification_run_status(status)
    normalized_archive_name = validate_archive_name_filter(archive_name)
    normalized_hostname = validate_hostname_filter(hostname)
    started_from, started_to = validate_date_range(started_from, started_to)
    limit = validate_limit(limit)
    offset = validate_offset(offset)
    normalized_db = _normalize_database_path(db_path)
    database_status, connection = _open_metrics_database(
        normalized_db,
        required_tables=_VERIFICATION_REQUIRED_TABLES,
    )
    if connection is None:
        return VerificationRunsListing(
            database_status=database_status,
            runs=[],
            total_count=0,
            returned_count=0,
            limit=limit,
            offset=offset,
            next_offset=None,
            truncated=False,
        )

    base_where, parameters = _metric_filter_clause(
        table_alias="v",
        timestamp_column="started_at",
        backup_definition=backup_definition,
        archive_type=normalized_type,
        started_from=started_from,
        started_to=started_to,
        archive_type_source="archive_type",
    )
    conditions: list[str] = []
    if base_where:
        conditions.append(base_where.removeprefix(" WHERE "))
    _apply_optional_string_filter(conditions, parameters, "v.status", normalized_status)
    _apply_optional_string_filter(
        conditions,
        parameters,
        "v.archive_name",
        normalized_archive_name,
    )
    _apply_optional_string_filter(
        conditions,
        parameters,
        "v.hostname",
        normalized_hostname,
    )
    where_clause = ""
    if conditions:
        where_clause = " WHERE " + " AND ".join(conditions)

    try:
        count_row = connection.execute(
            "SELECT COUNT(*) FROM verification_runs AS v" + where_clause,
            parameters,
        ).fetchone()
        if count_row is None:
            raise sqlite3.DatabaseError("Verification-run count query returned no row")
        total_count = int(count_row[0])
        rows = connection.execute(
            "SELECT "
            + _VERIFICATION_RUN_SUMMARY_COLUMNS
            + " FROM verification_runs AS v"
            + where_clause
            + " ORDER BY v.started_at DESC, v.id DESC LIMIT ? OFFSET ?",
            [*parameters, limit, offset],
        ).fetchall()
        runs = [_verification_run_summary_from_row(row) for row in rows]
        returned_count = len(runs)
        has_more = offset + returned_count < total_count
        return VerificationRunsListing(
            database_status="AVAILABLE",
            runs=runs,
            total_count=total_count,
            returned_count=returned_count,
            limit=limit,
            offset=offset,
            next_offset=offset + returned_count if has_more else None,
            truncated=has_more,
        )
    except sqlite3.Error as exc:
        logger.warning(
            "Unable to query verification-run metrics in %s: %s",
            normalized_db,
            exc,
        )
        return VerificationRunsListing(
            database_status="UNAVAILABLE",
            runs=[],
            total_count=0,
            returned_count=0,
            limit=limit,
            offset=offset,
            next_offset=None,
            truncated=False,
        )
    finally:
        connection.close()


def get_verification_run(
    db_path: Path | None,
    run_id: str,
) -> VerificationRunResult:
    """Return detailed metrics for one verification run.

    Args:
        db_path: Configured metrics database path, or None when disabled.
        run_id: Verification run identifier to look up.

    Returns:
        A lookup result containing detailed verification metrics when found.

    Raises:
        TypeError: If run_id or db_path has an invalid type.
        ValueError: If run_id is invalid.
    """
    run_id = validate_run_id(run_id)
    normalized_db = _normalize_database_path(db_path)
    database_status, connection = _open_metrics_database(
        normalized_db,
        required_tables=_VERIFICATION_REQUIRED_TABLES,
    )
    if connection is None:
        return VerificationRunResult(
            database_status=database_status,
            found=False,
            run=None,
        )

    try:
        row = connection.execute(
            "SELECT "
            + _VERIFICATION_RUN_DETAIL_COLUMNS
            + " FROM verification_runs WHERE run_id = ? "
            + "ORDER BY id DESC LIMIT 1",
            (run_id,),
        ).fetchone()
        if row is None:
            return VerificationRunResult(
                database_status="AVAILABLE",
                found=False,
                run=None,
            )
        return VerificationRunResult(
            database_status="AVAILABLE",
            found=True,
            run=_verification_run_detail_from_row(row),
        )
    except sqlite3.Error as exc:
        logger.warning(
            "Unable to query verification-run details in %s: %s",
            normalized_db,
            exc,
        )
        return VerificationRunResult(
            database_status="UNAVAILABLE",
            found=False,
            run=None,
        )
    finally:
        connection.close()


def list_cleanup_runs(
    db_path: Path | None,
    *,
    backup_definition: str | None = None,
    mode: str | None = None,
    status: str | None = None,
    dry_run: bool | None = None,
    run_id: str | None = None,
    archive_name: str | None = None,
    archive_type: str | None = None,
    hostname: str | None = None,
    started_from: str | None = None,
    started_to: str | None = None,
    limit: int = DEFAULT_LIST_LIMIT,
    offset: int = 0,
) -> CleanupRunsListing:
    """List cleanup-run audit rows from the optional SQLite database.

    Args:
        db_path: Configured metrics database path, or None when disabled.
        backup_definition: Optional exact backup definition filter.
        mode: Optional AGE_DIFF, AGE_INCR, or SPECIFIC filter.
        status: Optional cleanup-run status filter.
        dry_run: Optional dry-run boolean filter.
        run_id: Optional cleanup invocation identifier filter.
        archive_name: Optional exact archive base-name filter.
        archive_type: Optional FULL, DIFF, or INCR filter.
        hostname: Optional exact hostname filter.
        started_from: Optional inclusive UTC start date.
        started_to: Optional inclusive UTC end date.
        limit: Maximum number of rows to return; must be 1 through 100.
        offset: Number of rows to skip; must be >= 0.

    Returns:
        A bounded, paginated cleanup-run listing.

    Raises:
        TypeError: If a filter or pagination value has an invalid type.
        ValueError: If a filter or pagination value has an invalid value.
    """
    backup_definition, normalized_type = validate_archive_filters(
        backup_definition,
        archive_type,
    )
    normalized_mode = validate_cleanup_mode(mode)
    normalized_status = validate_cleanup_run_status(status)
    normalized_dry_run = validate_cleanup_dry_run(dry_run)
    normalized_run_id = validate_run_id(run_id) if run_id is not None else None
    normalized_archive_name = validate_archive_name_filter(archive_name)
    normalized_hostname = validate_hostname_filter(hostname)
    started_from, started_to = validate_date_range(started_from, started_to)
    limit = validate_limit(limit)
    offset = validate_offset(offset)
    normalized_db = _normalize_database_path(db_path)
    database_status, connection = _open_metrics_database(
        normalized_db,
        required_tables=_CLEANUP_REQUIRED_TABLES,
    )
    if connection is None:
        return CleanupRunsListing(
            database_status=database_status,
            runs=[],
            total_count=0,
            returned_count=0,
            limit=limit,
            offset=offset,
            next_offset=None,
            truncated=False,
        )

    base_where, parameters = _metric_filter_clause(
        table_alias="c",
        timestamp_column="started_at",
        backup_definition=backup_definition,
        archive_type=normalized_type,
        started_from=started_from,
        started_to=started_to,
        archive_type_source="archive_type",
    )
    conditions: list[str] = []
    if base_where:
        conditions.append(base_where.removeprefix(" WHERE "))
    _apply_optional_string_filter(conditions, parameters, "c.mode", normalized_mode)
    _apply_optional_string_filter(
        conditions,
        parameters,
        "c.status",
        normalized_status,
    )
    if normalized_dry_run is not None:
        conditions.append("c.dry_run = ?")
        parameters.append(1 if normalized_dry_run else 0)
    _apply_optional_string_filter(
        conditions,
        parameters,
        "c.run_id",
        normalized_run_id,
    )
    _apply_optional_string_filter(
        conditions,
        parameters,
        "c.archive_name",
        normalized_archive_name,
    )
    _apply_optional_string_filter(
        conditions,
        parameters,
        "c.hostname",
        normalized_hostname,
    )
    where_clause = ""
    if conditions:
        where_clause = " WHERE " + " AND ".join(conditions)

    try:
        count_row = connection.execute(
            "SELECT COUNT(*) FROM cleanup_runs AS c" + where_clause,
            parameters,
        ).fetchone()
        if count_row is None:
            raise sqlite3.DatabaseError("Cleanup-run count query returned no row")
        total_count = int(count_row[0])
        rows = connection.execute(
            "SELECT "
            + _CLEANUP_RUN_COLUMNS
            + " FROM cleanup_runs AS c"
            + where_clause
            + " ORDER BY c.started_at DESC, c.id DESC LIMIT ? OFFSET ?",
            [*parameters, limit, offset],
        ).fetchall()
        runs = [_cleanup_run_from_row(row) for row in rows]
        returned_count = len(runs)
        has_more = offset + returned_count < total_count
        return CleanupRunsListing(
            database_status="AVAILABLE",
            runs=runs,
            total_count=total_count,
            returned_count=returned_count,
            limit=limit,
            offset=offset,
            next_offset=offset + returned_count if has_more else None,
            truncated=has_more,
        )
    except sqlite3.Error as exc:
        logger.warning(
            "Unable to query cleanup-run metrics in %s: %s",
            normalized_db,
            exc,
        )
        return CleanupRunsListing(
            database_status="UNAVAILABLE",
            runs=[],
            total_count=0,
            returned_count=0,
            limit=limit,
            offset=offset,
            next_offset=None,
            truncated=False,
        )
    finally:
        connection.close()


def list_restore_test_fail_reasons(
    db_path: Path | None,
    *,
    limit: int = DEFAULT_LIST_LIMIT,
    offset: int = 0,
) -> RestoreTestFailReasonsListing:
    """List stable restore-test failure reason codes.

    Args:
        db_path: Configured metrics database path, or None when disabled.
        limit: Maximum number of reason codes to return; 1 through 100.
        offset: Number of reason codes to skip; must be >= 0.

    Returns:
        A bounded, paginated restore-test failure reason listing.

    Raises:
        TypeError: If limit or offset has an invalid type.
        ValueError: If limit or offset is outside the supported range.
    """
    limit = validate_limit(limit)
    offset = validate_offset(offset)
    normalized_db = _normalize_database_path(db_path)
    database_status, connection = _open_metrics_database(normalized_db)
    if connection is None:
        return RestoreTestFailReasonsListing(
            database_status=database_status,
            reasons=[],
            total_count=0,
            returned_count=0,
            limit=limit,
            offset=offset,
            next_offset=None,
            truncated=False,
        )

    try:
        count_row = connection.execute(
            "SELECT COUNT(*) FROM restore_test_fail_reasons"
        ).fetchone()
        if count_row is None:
            raise sqlite3.DatabaseError(
                "Restore-test failure reason count returned no row"
            )
        total_count = int(count_row[0])
        rows = connection.execute(
            """
            SELECT code
            FROM restore_test_fail_reasons
            ORDER BY code ASC
            LIMIT ? OFFSET ?
            """,
            (limit, offset),
        ).fetchall()
        reasons = [RestoreTestFailReason(code=row["code"]) for row in rows]
        returned_count = len(reasons)
        has_more = offset + returned_count < total_count
        return RestoreTestFailReasonsListing(
            database_status="AVAILABLE",
            reasons=reasons,
            total_count=total_count,
            returned_count=returned_count,
            limit=limit,
            offset=offset,
            next_offset=offset + returned_count if has_more else None,
            truncated=has_more,
        )
    except sqlite3.Error as exc:
        logger.warning(
            "Unable to query restore-test failure reasons in %s: %s",
            normalized_db,
            exc,
        )
        return RestoreTestFailReasonsListing(
            database_status="UNAVAILABLE",
            reasons=[],
            total_count=0,
            returned_count=0,
            limit=limit,
            offset=offset,
            next_offset=None,
            truncated=False,
        )
    finally:
        connection.close()


def get_metrics_summary(
    db_path: Path | None,
    *,
    backup_definition: str | None = None,
    archive_type: str | None = None,
    started_from: str | None = None,
    started_to: str | None = None,
    limit: int = DEFAULT_LIST_LIMIT,
    offset: int = 0,
) -> MetricsSummaryResult:
    """Return bounded cross-table aggregate metrics for a date range.

    Args:
        db_path: Configured metrics database path, or None when disabled.
        backup_definition: Optional exact backup definition filter.
        archive_type: Optional FULL, DIFF, or INCR filter.
        started_from: Optional inclusive UTC start date.
        started_to: Optional inclusive UTC end date.
        limit: Maximum definitions in the by-definition breakdown.
        offset: Number of definitions to skip; must be >= 0.

    Returns:
        Database state and an optional aggregate summary.

    Raises:
        TypeError: If a filter or pagination value has an invalid type.
        ValueError: If a filter or pagination value has an invalid value.
    """
    backup_definition, normalized_type = validate_archive_filters(
        backup_definition,
        archive_type,
    )
    started_from, started_to = validate_date_range(started_from, started_to)
    limit = validate_limit(limit)
    offset = validate_offset(offset)
    normalized_db = _normalize_database_path(db_path)
    database_status, connection = _open_metrics_database(
        normalized_db,
        required_tables=_ALL_METRICS_TABLES,
    )
    if connection is None:
        return MetricsSummaryResult(
            database_status=database_status,
            summary=None,
        )

    backup_where, backup_params = _metric_filter_clause(
        table_alias="b",
        timestamp_column="run_started_at",
        backup_definition=backup_definition,
        archive_type=normalized_type,
        started_from=started_from,
        started_to=started_to,
        archive_type_source="backup_type",
    )
    verification_where, verification_params = _metric_filter_clause(
        table_alias="v",
        timestamp_column="started_at",
        backup_definition=backup_definition,
        archive_type=normalized_type,
        started_from=started_from,
        started_to=started_to,
        archive_type_source="archive_type",
    )
    sample_where, sample_params = _metric_filter_clause(
        table_alias="s",
        timestamp_column="tested_at",
        backup_definition=backup_definition,
        archive_type=normalized_type,
        started_from=started_from,
        started_to=started_to,
        archive_type_source="restore_sample",
    )
    cleanup_where, cleanup_params = _metric_filter_clause(
        table_alias="c",
        timestamp_column="started_at",
        backup_definition=backup_definition,
        archive_type=normalized_type,
        started_from=started_from,
        started_to=started_to,
        archive_type_source="archive_type",
    )

    try:
        backup_row = connection.execute(
            """
            SELECT
                COUNT(*),
                COALESCE(SUM(CASE WHEN b.status = 'SUCCESS' THEN 1 ELSE 0 END), 0),
                COALESCE(SUM(CASE WHEN b.status = 'WARNING' THEN 1 ELSE 0 END), 0),
                COALESCE(SUM(CASE WHEN b.status = 'FAILURE' THEN 1 ELSE 0 END), 0),
                COALESCE(SUM(CASE WHEN b.status = 'SKIPPED' THEN 1 ELSE 0 END), 0),
                AVG(b.duration_secs),
                MIN(b.duration_secs),
                MAX(b.duration_secs),
                COALESCE(
                    SUM(
                        CASE
                            WHEN b.status IN ('SUCCESS', 'WARNING')
                                 AND b.archive_size_bytes IS NOT NULL
                            THEN b.archive_size_bytes
                            ELSE 0
                        END
                    ),
                    0
                )
            FROM backup_runs AS b
            """
            + backup_where,
            backup_params,
        ).fetchone()
        verification_row = connection.execute(
            """
            SELECT
                COUNT(*),
                COALESCE(SUM(CASE WHEN v.status = 'SUCCESS' THEN 1 ELSE 0 END), 0),
                COALESCE(SUM(CASE WHEN v.status = 'WARNING' THEN 1 ELSE 0 END), 0),
                COALESCE(SUM(CASE WHEN v.status = 'FAILURE' THEN 1 ELSE 0 END), 0),
                AVG(v.duration_secs)
            FROM verification_runs AS v
            """
            + verification_where,
            verification_params,
        ).fetchone()
        sample_row = connection.execute(
            """
            SELECT
                COUNT(*),
                COALESCE(SUM(CASE WHEN s.result = 'PASS' THEN 1 ELSE 0 END), 0),
                COALESCE(SUM(CASE WHEN s.result = 'FAIL' THEN 1 ELSE 0 END), 0),
                COALESCE(SUM(CASE WHEN s.result = 'SKIP' THEN 1 ELSE 0 END), 0)
            FROM restore_test_samples AS s
            """
            + sample_where,
            sample_params,
        ).fetchone()
        cleanup_row = connection.execute(
            """
            SELECT
                COUNT(*),
                COALESCE(SUM(CASE WHEN c.status = 'SUCCESS' THEN 1 ELSE 0 END), 0),
                COALESCE(SUM(CASE WHEN c.status = 'PARTIAL' THEN 1 ELSE 0 END), 0),
                COALESCE(SUM(CASE WHEN c.status = 'FAILURE' THEN 1 ELSE 0 END), 0),
                COALESCE(SUM(CASE WHEN c.dry_run = 1 THEN 1 ELSE 0 END), 0),
                COALESCE(SUM(CASE WHEN c.status = 'SKIPPED' THEN 1 ELSE 0 END), 0),
                COALESCE(
                    SUM(
                        CASE
                            WHEN c.dry_run = 0
                                 AND c.status IN ('SUCCESS', 'PARTIAL')
                                 AND c.bytes_deleted IS NOT NULL
                            THEN c.bytes_deleted
                            ELSE 0
                        END
                    ),
                    0
                ),
                COALESCE(
                    SUM(
                        CASE
                            WHEN c.dry_run = 0
                                 AND c.status IN ('SUCCESS', 'PARTIAL')
                                 AND c.slices_deleted IS NOT NULL
                            THEN c.slices_deleted
                            ELSE 0
                        END
                    ),
                    0
                ),
                COALESCE(
                    SUM(
                        CASE
                            WHEN c.dry_run = 0
                                 AND c.status IN ('SUCCESS', 'PARTIAL')
                                 AND c.par2_files_deleted IS NOT NULL
                            THEN c.par2_files_deleted
                            ELSE 0
                        END
                    ),
                    0
                ),
                AVG(c.duration_secs)
            FROM cleanup_runs AS c
            """
            + cleanup_where,
            cleanup_params,
        ).fetchone()
        if (
            backup_row is None
            or verification_row is None
            or sample_row is None
            or cleanup_row is None
        ):
            raise sqlite3.DatabaseError("Metrics summary aggregate returned no row")

        definition_cte = (
            "WITH "
            "filtered_b AS ("
            "SELECT b.backup_definition, b.status, b.archive_size_bytes "
            "FROM backup_runs AS b" + backup_where + "), "
            "filtered_v AS ("
            "SELECT v.backup_definition, v.status FROM verification_runs AS v"
            + verification_where
            + "), "
            "filtered_s AS ("
            "SELECT s.backup_definition, s.result FROM restore_test_samples AS s"
            + sample_where
            + "), "
            "filtered_c AS ("
            "SELECT c.backup_definition, c.status, c.bytes_deleted, c.dry_run "
            "FROM cleanup_runs AS c" + cleanup_where + "), "
            "backup_by_definition AS ("
            "SELECT backup_definition, "
            "COUNT(*) AS backup_runs_count, "
            "COALESCE(SUM(CASE WHEN status = 'SUCCESS' THEN 1 ELSE 0 END), 0) "
            "AS backup_success_count, "
            "COALESCE(SUM(CASE WHEN status = 'FAILURE' THEN 1 ELSE 0 END), 0) "
            "AS backup_failure_count, "
            "COALESCE(SUM(CASE WHEN status IN ('SUCCESS', 'WARNING') "
            "AND archive_size_bytes IS NOT NULL THEN archive_size_bytes "
            "ELSE 0 END), 0) AS archive_bytes_added_total "
            "FROM filtered_b GROUP BY backup_definition"
            "), "
            "verification_by_definition AS ("
            "SELECT backup_definition, COUNT(*) AS verification_runs_count, "
            "COALESCE(SUM(CASE WHEN status = 'FAILURE' THEN 1 ELSE 0 END), 0) "
            "AS verification_failure_count "
            "FROM filtered_v GROUP BY backup_definition"
            "), "
            "sample_by_definition AS ("
            "SELECT backup_definition, "
            "COALESCE(SUM(CASE WHEN result = 'PASS' THEN 1 ELSE 0 END), 0) "
            "AS restore_samples_passed, "
            "COALESCE(SUM(CASE WHEN result = 'FAIL' THEN 1 ELSE 0 END), 0) "
            "AS restore_samples_failed "
            "FROM filtered_s GROUP BY backup_definition"
            "), "
            "cleanup_by_definition AS ("
            "SELECT backup_definition, COUNT(*) AS cleanup_runs_count, "
            "COALESCE(SUM(CASE WHEN dry_run = 0 "
            "AND status IN ('SUCCESS', 'PARTIAL') "
            "AND bytes_deleted IS NOT NULL THEN bytes_deleted ELSE 0 END), 0) "
            "AS cleanup_bytes_reclaimed_total "
            "FROM filtered_c GROUP BY backup_definition"
            "), "
            "definitions AS ("
            "SELECT backup_definition FROM backup_by_definition "
            "UNION SELECT backup_definition FROM verification_by_definition "
            "UNION SELECT backup_definition FROM sample_by_definition "
            "UNION SELECT backup_definition FROM cleanup_by_definition"
            ")"
        )
        all_definition_params = [
            *backup_params,
            *verification_params,
            *sample_params,
            *cleanup_params,
        ]
        total_definitions_row = connection.execute(
            definition_cte + " SELECT COUNT(*) FROM definitions",
            all_definition_params,
        ).fetchone()
        if total_definitions_row is None:
            raise sqlite3.DatabaseError(
                "Metrics summary definition count returned no row"
            )
        total_definitions = int(total_definitions_row[0])
        definition_rows = connection.execute(
            definition_cte
            + ", paged_definitions AS ("
            + "SELECT backup_definition FROM definitions "
            + "ORDER BY backup_definition IS NULL, backup_definition ASC "
            + "LIMIT ? OFFSET ?"
            + ") "
            + "SELECT "
            + "d.backup_definition, "
            + "COALESCE(b.backup_runs_count, 0) AS backup_runs_count, "
            + "COALESCE(b.backup_success_count, 0) AS backup_success_count, "
            + "COALESCE(b.backup_failure_count, 0) AS backup_failure_count, "
            + "COALESCE(b.archive_bytes_added_total, 0) "
            + "AS archive_bytes_added_total, "
            + "COALESCE(v.verification_runs_count, 0) "
            + "AS verification_runs_count, "
            + "COALESCE(v.verification_failure_count, 0) "
            + "AS verification_failure_count, "
            + "COALESCE(s.restore_samples_passed, 0) "
            + "AS restore_samples_passed, "
            + "COALESCE(s.restore_samples_failed, 0) "
            + "AS restore_samples_failed, "
            + "COALESCE(c.cleanup_runs_count, 0) AS cleanup_runs_count, "
            + "COALESCE(c.cleanup_bytes_reclaimed_total, 0) "
            + "AS cleanup_bytes_reclaimed_total "
            + "FROM paged_definitions AS d "
            + "LEFT JOIN backup_by_definition AS b "
            + "ON b.backup_definition IS d.backup_definition "
            + "LEFT JOIN verification_by_definition AS v "
            + "ON v.backup_definition IS d.backup_definition "
            + "LEFT JOIN sample_by_definition AS s "
            + "ON s.backup_definition IS d.backup_definition "
            + "LEFT JOIN cleanup_by_definition AS c "
            + "ON c.backup_definition IS d.backup_definition "
            + "ORDER BY d.backup_definition IS NULL, d.backup_definition ASC",
            [*all_definition_params, limit, offset],
        ).fetchall()

        by_definition = [
            DefinitionMetricsSummary(
                backup_definition=row["backup_definition"],
                backup_runs_count=row["backup_runs_count"],
                backup_success_count=row["backup_success_count"],
                backup_failure_count=row["backup_failure_count"],
                archive_bytes_added_total=row["archive_bytes_added_total"],
                verification_runs_count=row["verification_runs_count"],
                verification_failure_count=row["verification_failure_count"],
                restore_samples_passed=row["restore_samples_passed"],
                restore_samples_failed=row["restore_samples_failed"],
                cleanup_runs_count=row["cleanup_runs_count"],
                cleanup_bytes_reclaimed_total=row["cleanup_bytes_reclaimed_total"],
            )
            for row in definition_rows
        ]

        backup_runs_count = int(backup_row[0])
        verification_runs_count = int(verification_row[0])
        restore_samples_count = int(sample_row[0])
        cleanup_runs_count = int(cleanup_row[0])
        returned_definitions = len(by_definition)
        definitions_truncated = offset + returned_definitions < total_definitions
        summary = MetricsSummary(
            backup_runs_count=backup_runs_count,
            backup_success_count=int(backup_row[1]),
            backup_warning_count=int(backup_row[2]),
            backup_failure_count=int(backup_row[3]),
            backup_skipped_count=int(backup_row[4]),
            backup_duration_secs_avg=backup_row[5],
            backup_duration_secs_min=backup_row[6],
            backup_duration_secs_max=backup_row[7],
            archive_bytes_added_total=int(backup_row[8]),
            verification_runs_count=verification_runs_count,
            verification_success_count=int(verification_row[1]),
            verification_warning_count=int(verification_row[2]),
            verification_failure_count=int(verification_row[3]),
            verification_failure_rate=_rate(
                int(verification_row[3]),
                verification_runs_count,
            ),
            verification_duration_secs_avg=verification_row[4],
            restore_samples_count=restore_samples_count,
            restore_samples_passed=int(sample_row[1]),
            restore_samples_failed=int(sample_row[2]),
            restore_samples_skipped=int(sample_row[3]),
            restore_failure_rate=_rate(
                int(sample_row[2]),
                int(sample_row[1]) + int(sample_row[2]),
            ),
            cleanup_runs_count=cleanup_runs_count,
            cleanup_success_count=int(cleanup_row[1]),
            cleanup_partial_count=int(cleanup_row[2]),
            cleanup_failure_count=int(cleanup_row[3]),
            cleanup_dry_run_count=int(cleanup_row[4]),
            cleanup_skipped_count=int(cleanup_row[5]),
            cleanup_bytes_reclaimed_total=int(cleanup_row[6]),
            cleanup_slices_deleted_total=int(cleanup_row[7]),
            cleanup_par2_files_deleted_total=int(cleanup_row[8]),
            cleanup_duration_secs_avg=cleanup_row[9],
            by_definition=by_definition,
            total_definitions=total_definitions,
            returned_definitions=returned_definitions,
            limit=limit,
            offset=offset,
            next_offset=(
                offset + returned_definitions if definitions_truncated else None
            ),
            truncated=definitions_truncated,
        )
        return MetricsSummaryResult(
            database_status="AVAILABLE",
            summary=summary,
        )
    except sqlite3.Error as exc:
        logger.warning(
            "Unable to query metrics summary in %s: %s",
            normalized_db,
            exc,
        )
        return MetricsSummaryResult(
            database_status="UNAVAILABLE",
            summary=None,
        )
    finally:
        connection.close()


def get_metrics_timeline(
    db_path: Path | None,
    *,
    backup_definition: str | None = None,
    archive_type: str | None = None,
    started_from: str | None = None,
    started_to: str | None = None,
    bucket: str = "DAY",
    limit: int = DEFAULT_LIST_LIMIT,
    offset: int = 0,
) -> MetricsTimeline:
    """Return bounded cross-table metrics grouped into UTC time buckets.

    Args:
        db_path: Configured metrics database path, or None when disabled.
        backup_definition: Optional exact backup definition filter.
        archive_type: Optional FULL, DIFF, or INCR filter.
        started_from: Optional inclusive UTC start date.
        started_to: Optional inclusive UTC end date.
        bucket: DAY, WEEK, or MONTH UTC bucket size.
        limit: Maximum number of buckets to return; 1 through 100.
        offset: Number of buckets to skip; must be >= 0.

    Returns:
        A bounded, paginated cross-table metrics timeline.

    Raises:
        TypeError: If a filter or pagination value has an invalid type.
        ValueError: If a filter or pagination value has an invalid value.
    """
    backup_definition, normalized_type = validate_archive_filters(
        backup_definition,
        archive_type,
    )
    started_from, started_to = validate_date_range(started_from, started_to)
    normalized_bucket = validate_metrics_time_bucket(bucket)
    limit = validate_limit(limit)
    offset = validate_offset(offset)
    normalized_db = _normalize_database_path(db_path)
    database_status, connection = _open_metrics_database(
        normalized_db,
        required_tables=_ALL_METRICS_TABLES,
    )
    if connection is None:
        return MetricsTimeline(
            database_status=database_status,
            bucket=normalized_bucket,
            started_from=started_from,
            started_to=started_to,
            buckets=[],
            total_count=0,
            returned_count=0,
            limit=limit,
            offset=offset,
            next_offset=None,
            truncated=False,
        )

    backup_where, backup_params = _metric_filter_clause(
        table_alias="b",
        timestamp_column="run_started_at",
        backup_definition=backup_definition,
        archive_type=normalized_type,
        started_from=started_from,
        started_to=started_to,
        archive_type_source="backup_type",
    )
    verification_where, verification_params = _metric_filter_clause(
        table_alias="v",
        timestamp_column="started_at",
        backup_definition=backup_definition,
        archive_type=normalized_type,
        started_from=started_from,
        started_to=started_to,
        archive_type_source="archive_type",
    )
    sample_where, sample_params = _metric_filter_clause(
        table_alias="s",
        timestamp_column="tested_at",
        backup_definition=backup_definition,
        archive_type=normalized_type,
        started_from=started_from,
        started_to=started_to,
        archive_type_source="restore_sample",
    )
    cleanup_where, cleanup_params = _metric_filter_clause(
        table_alias="c",
        timestamp_column="started_at",
        backup_definition=backup_definition,
        archive_type=normalized_type,
        started_from=started_from,
        started_to=started_to,
        archive_type_source="archive_type",
    )
    backup_bucket = _timeline_bucket_expression(
        "b",
        "run_started_at",
        normalized_bucket,
    )
    verification_bucket = _timeline_bucket_expression(
        "v",
        "started_at",
        normalized_bucket,
    )
    sample_bucket = _timeline_bucket_expression(
        "s",
        "tested_at",
        normalized_bucket,
    )
    cleanup_bucket = _timeline_bucket_expression(
        "c",
        "started_at",
        normalized_bucket,
    )

    def add_non_null_bucket_filter(
        where_clause: str,
        bucket_expression: str,
    ) -> str:
        """Require a valid UTC bucket key in a table filter clause."""
        if where_clause:
            return where_clause + f" AND {bucket_expression} IS NOT NULL"
        return f" WHERE {bucket_expression} IS NOT NULL"

    backup_where = add_non_null_bucket_filter(backup_where, backup_bucket)
    verification_where = add_non_null_bucket_filter(
        verification_where,
        verification_bucket,
    )
    sample_where = add_non_null_bucket_filter(sample_where, sample_bucket)
    cleanup_where = add_non_null_bucket_filter(cleanup_where, cleanup_bucket)

    timeline_cte = (
        "WITH "
        "backup_buckets AS ("
        f"SELECT {backup_bucket} AS period_start, "
        "COUNT(*) AS backup_runs_count, "
        "COALESCE(SUM(CASE WHEN b.status = 'SUCCESS' THEN 1 ELSE 0 END), 0) "
        "AS backup_success_count, "
        "COALESCE(SUM(CASE WHEN b.status = 'FAILURE' THEN 1 ELSE 0 END), 0) "
        "AS backup_failure_count, "
        "COALESCE(SUM(CASE WHEN b.status IN ('SUCCESS', 'WARNING') "
        "AND b.archive_size_bytes IS NOT NULL THEN b.archive_size_bytes "
        "ELSE 0 END), 0) AS archive_bytes_added_total, "
        "AVG(b.duration_secs) AS backup_duration_secs_avg "
        "FROM backup_runs AS b" + backup_where + " GROUP BY period_start), "
        "verification_buckets AS ("
        f"SELECT {verification_bucket} AS period_start, "
        "COUNT(*) AS verification_runs_count, "
        "COALESCE(SUM(CASE WHEN v.status = 'FAILURE' THEN 1 ELSE 0 END), 0) "
        "AS verification_failure_count "
        "FROM verification_runs AS v" + verification_where + " GROUP BY period_start), "
        "sample_buckets AS ("
        f"SELECT {sample_bucket} AS period_start, "
        "COALESCE(SUM(CASE WHEN s.result = 'PASS' THEN 1 ELSE 0 END), 0) "
        "AS restore_samples_passed, "
        "COALESCE(SUM(CASE WHEN s.result = 'FAIL' THEN 1 ELSE 0 END), 0) "
        "AS restore_samples_failed, "
        "COALESCE(SUM(CASE WHEN s.result = 'SKIP' THEN 1 ELSE 0 END), 0) "
        "AS restore_samples_skipped "
        "FROM restore_test_samples AS s" + sample_where + " GROUP BY period_start), "
        "cleanup_buckets AS ("
        f"SELECT {cleanup_bucket} AS period_start, "
        "COUNT(*) AS cleanup_runs_count, "
        "COALESCE(SUM(CASE WHEN c.status = 'FAILURE' THEN 1 ELSE 0 END), 0) "
        "AS cleanup_failure_count, "
        "COALESCE(SUM(CASE WHEN c.dry_run = 0 "
        "AND c.status IN ('SUCCESS', 'PARTIAL') "
        "AND c.bytes_deleted IS NOT NULL THEN c.bytes_deleted ELSE 0 END), 0) "
        "AS cleanup_bytes_reclaimed_total "
        "FROM cleanup_runs AS c" + cleanup_where + " GROUP BY period_start), "
        "all_buckets AS ("
        "SELECT period_start FROM backup_buckets "
        "UNION SELECT period_start FROM verification_buckets "
        "UNION SELECT period_start FROM sample_buckets "
        "UNION SELECT period_start FROM cleanup_buckets"
        ")"
    )
    timeline_params = [
        *backup_params,
        *verification_params,
        *sample_params,
        *cleanup_params,
    ]

    try:
        total_row = connection.execute(
            timeline_cte + " SELECT COUNT(*) FROM all_buckets",
            timeline_params,
        ).fetchone()
        if total_row is None:
            raise sqlite3.DatabaseError("Metrics timeline bucket count returned no row")
        total_count = int(total_row[0])
        rows = connection.execute(
            timeline_cte
            + ", paged_buckets AS ("
            + "SELECT period_start FROM all_buckets "
            + "ORDER BY period_start DESC LIMIT ? OFFSET ?"
            + ") "
            + "SELECT "
            + "p.period_start, "
            + "COALESCE(b.backup_runs_count, 0) AS backup_runs_count, "
            + "COALESCE(b.backup_success_count, 0) AS backup_success_count, "
            + "COALESCE(b.backup_failure_count, 0) AS backup_failure_count, "
            + "COALESCE(b.archive_bytes_added_total, 0) "
            + "AS archive_bytes_added_total, "
            + "b.backup_duration_secs_avg AS backup_duration_secs_avg, "
            + "COALESCE(v.verification_runs_count, 0) "
            + "AS verification_runs_count, "
            + "COALESCE(v.verification_failure_count, 0) "
            + "AS verification_failure_count, "
            + "COALESCE(s.restore_samples_passed, 0) "
            + "AS restore_samples_passed, "
            + "COALESCE(s.restore_samples_failed, 0) "
            + "AS restore_samples_failed, "
            + "COALESCE(s.restore_samples_skipped, 0) "
            + "AS restore_samples_skipped, "
            + "COALESCE(c.cleanup_runs_count, 0) AS cleanup_runs_count, "
            + "COALESCE(c.cleanup_failure_count, 0) AS cleanup_failure_count, "
            + "COALESCE(c.cleanup_bytes_reclaimed_total, 0) "
            + "AS cleanup_bytes_reclaimed_total "
            + "FROM paged_buckets AS p "
            + "LEFT JOIN backup_buckets AS b "
            + "ON b.period_start = p.period_start "
            + "LEFT JOIN verification_buckets AS v "
            + "ON v.period_start = p.period_start "
            + "LEFT JOIN sample_buckets AS s "
            + "ON s.period_start = p.period_start "
            + "LEFT JOIN cleanup_buckets AS c "
            + "ON c.period_start = p.period_start "
            + "ORDER BY p.period_start DESC",
            [*timeline_params, limit, offset],
        ).fetchall()
        buckets = [
            MetricsTimelineBucket(
                period_start=row["period_start"],
                backup_runs_count=row["backup_runs_count"],
                backup_success_count=row["backup_success_count"],
                backup_failure_count=row["backup_failure_count"],
                archive_bytes_added_total=row["archive_bytes_added_total"],
                backup_duration_secs_avg=row["backup_duration_secs_avg"],
                verification_runs_count=row["verification_runs_count"],
                verification_failure_count=row["verification_failure_count"],
                restore_samples_passed=row["restore_samples_passed"],
                restore_samples_failed=row["restore_samples_failed"],
                restore_samples_skipped=row["restore_samples_skipped"],
                cleanup_runs_count=row["cleanup_runs_count"],
                cleanup_failure_count=row["cleanup_failure_count"],
                cleanup_bytes_reclaimed_total=row["cleanup_bytes_reclaimed_total"],
            )
            for row in rows
        ]
        returned_count = len(buckets)
        has_more = offset + returned_count < total_count
        return MetricsTimeline(
            database_status="AVAILABLE",
            bucket=normalized_bucket,
            started_from=started_from,
            started_to=started_to,
            buckets=buckets,
            total_count=total_count,
            returned_count=returned_count,
            limit=limit,
            offset=offset,
            next_offset=offset + returned_count if has_more else None,
            truncated=has_more,
        )
    except sqlite3.Error as exc:
        logger.warning(
            "Unable to query metrics timeline in %s: %s",
            normalized_db,
            exc,
        )
        return MetricsTimeline(
            database_status="UNAVAILABLE",
            bucket=normalized_bucket,
            started_from=started_from,
            started_to=started_to,
            buckets=[],
            total_count=0,
            returned_count=0,
            limit=limit,
            offset=offset,
            next_offset=None,
            truncated=False,
        )
    finally:
        connection.close()
