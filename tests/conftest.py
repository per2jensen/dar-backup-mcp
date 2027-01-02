# SPDX-FileCopyrightText: 2027-2027 Per Jensen
# SPDX-License-Identifier: GPL-3.0-or-later

import os
import sqlite3
from collections.abc import Callable
from pathlib import Path

import pytest

# Enable the optional debug tools for tests so the stream_test e2e coverage
# still exercises the registered HTTP/2 streaming tool.
os.environ["DAR_BACKUP_MCP_ENABLE_DEBUG_TOOLS"] = "1"

_METRICS_TEST_DDL = """
CREATE TABLE backup_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT,
    backup_definition TEXT NOT NULL,
    backup_type TEXT NOT NULL,
    archive_name TEXT,
    archive_deleted_at TEXT,
    run_started_at TEXT NOT NULL,
    run_finished_at TEXT,
    duration_secs REAL,
    status TEXT NOT NULL,
    dar_exit_code INTEGER,
    failed_phase TEXT,
    archive_size_bytes INTEGER,
    num_slices INTEGER,
    verify_passed INTEGER,
    restore_test_passed INTEGER,
    par2_passed INTEGER,
    prereq_status TEXT,
    postreq_status TEXT,
    reference_archive_name TEXT,
    dar_backup_version TEXT,
    dar_version TEXT,
    dar_duration_secs REAL,
    verify_duration_secs REAL,
    par2_duration_secs REAL,
    error_summary TEXT,
    catalog_updated INTEGER,
    par2_size_bytes INTEGER,
    files_verified INTEGER,
    restore_test_files_eligible INTEGER,
    restore_test_files_selected INTEGER,
    restore_test_files_passed INTEGER,
    restore_test_files_failed INTEGER,
    restore_test_files_skipped INTEGER,
    restore_test_slices_total INTEGER,
    restore_test_slices_predicted INTEGER,
    restore_test_slices_extracted INTEGER,
    restore_test_slices_verified INTEGER,
    restore_test_slices_unavailable INTEGER,
    restore_test_unavailable_slice_numbers TEXT,
    restore_test_reason_code TEXT,
    backup_dir_free_bytes INTEGER,
    hostname TEXT,
    inodes_saved INTEGER,
    hard_links_treated INTEGER,
    inodes_changed_during_backup INTEGER,
    bytes_wasted INTEGER,
    inodes_metadata_only INTEGER,
    inodes_not_saved INTEGER,
    inodes_failed INTEGER,
    inodes_excluded INTEGER,
    inodes_deleted INTEGER,
    inodes_total INTEGER,
    ea_saved INTEGER,
    fsa_saved INTEGER
);

CREATE TABLE restore_test_fail_reasons (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE
);
INSERT INTO restore_test_fail_reasons (id, code) VALUES
    (1, 'CONTENT_MISMATCH'),
    (2, 'METADATA_MISMATCH'),
    (3, 'SOURCE_MISSING'),
    (4, 'RESTORED_MISSING'),
    (5, 'PERMISSION_ERROR'),
    (6, 'UNKNOWN_ERROR');

CREATE TABLE restore_test_samples (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL,
    backup_definition TEXT NOT NULL,
    archive_name TEXT NOT NULL,
    file_path TEXT NOT NULL,
    file_size_bytes INTEGER,
    result TEXT NOT NULL,
    fail_reason_id INTEGER,
    fail_detail TEXT,
    tested_at TEXT NOT NULL
);

CREATE TABLE verification_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL,
    backup_definition TEXT NOT NULL,
    archive_name TEXT NOT NULL,
    archive_type TEXT,
    archive_path TEXT,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    duration_secs REAL,
    status TEXT NOT NULL,
    prereq_status TEXT,
    postreq_status TEXT,
    integrity_passed INTEGER,
    restore_test_passed INTEGER,
    restore_test_files_eligible INTEGER,
    restore_test_files_selected INTEGER,
    restore_test_files_passed INTEGER,
    restore_test_files_failed INTEGER,
    restore_test_files_skipped INTEGER,
    restore_test_slices_total INTEGER,
    restore_test_slices_predicted INTEGER,
    restore_test_slices_extracted INTEGER,
    restore_test_slices_verified INTEGER,
    restore_test_slices_unavailable INTEGER,
    restore_test_unavailable_slice_numbers TEXT,
    restore_test_reason_code TEXT,
    error_summary TEXT,
    hostname TEXT,
    dar_backup_version TEXT,
    dar_version TEXT
);

CREATE TABLE cleanup_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    duration_secs REAL,
    mode TEXT NOT NULL,
    dry_run INTEGER NOT NULL,
    backup_definition TEXT,
    archive_name TEXT,
    archive_type TEXT,
    threshold_days INTEGER,
    status TEXT NOT NULL,
    slices_matched INTEGER,
    slices_deleted INTEGER,
    slices_failed INTEGER,
    par2_files_matched INTEGER,
    par2_files_deleted INTEGER,
    par2_files_failed INTEGER,
    catalog_removed INTEGER,
    metrics_marked INTEGER,
    bytes_deleted INTEGER,
    backup_dir_free_bytes_before INTEGER,
    backup_dir_free_bytes_after INTEGER,
    error_summary TEXT,
    hostname TEXT,
    dar_backup_version TEXT
);
"""


@pytest.fixture
def metrics_db_factory() -> Callable[[Path], None]:
    """Return a helper that creates a schema-compatible metrics database."""

    def create_metrics_db(path: Path) -> None:
        """Create the metrics tables used by dar-backup metrics tests."""
        with sqlite3.connect(path) as connection:
            connection.executescript(_METRICS_TEST_DDL)
            connection.commit()

    return create_metrics_db
