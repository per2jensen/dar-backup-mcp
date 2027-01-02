# SPDX-FileCopyrightText: 2027-2027 Per Jensen
# SPDX-License-Identifier: GPL-3.0-or-later

import sqlite3
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from dar_backup_mcp.metrics import (
    _connect_readonly,
    get_backup_run,
    get_metrics_status,
    get_metrics_summary,
    get_metrics_timeline,
    get_verification_run,
    list_backup_runs,
    list_cleanup_runs,
    list_restore_test_fail_reasons,
    list_restore_test_samples,
    list_verification_runs,
    validate_archive_deleted_filter,
    validate_archive_name_filter,
    validate_backup_failed_phase,
    validate_cleanup_dry_run,
    validate_cleanup_mode,
    validate_cleanup_run_status,
    validate_date_range,
    validate_hostname_filter,
    validate_metrics_time_bucket,
    validate_verification_run_status,
)


def _insert_backup_run(
    db_path: Path,
    *,
    run_id: str,
    started_at: str,
    status: str = "SUCCESS",
    backup_definition: str = "media",
    backup_type: str = "FULL",
    archive_name: str = "media_FULL_2026-01-01",
    duration_secs: float | None = None,
    archive_size_bytes: int | None = None,
    failed_phase: str | None = None,
    hostname: str | None = "backup-host",
    archive_deleted_at: str | None = None,
) -> None:
    """Insert one backup-run row into a temporary metrics database."""
    with sqlite3.connect(db_path) as connection:
        connection.execute(
            """
            INSERT INTO backup_runs (
                run_id,
                backup_definition,
                backup_type,
                archive_name,
                archive_deleted_at,
                run_started_at,
                duration_secs,
                status,
                failed_phase,
                archive_size_bytes,
                hostname
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                run_id,
                backup_definition,
                backup_type,
                archive_name,
                archive_deleted_at,
                started_at,
                duration_secs,
                status,
                failed_phase,
                archive_size_bytes,
                hostname,
            ),
        )


def _insert_restore_sample(
    db_path: Path,
    *,
    run_id: str,
    result: str,
    file_path: str,
    fail_reason_id: int | None = None,
    fail_detail: str | None = None,
    tested_at: str = "2026-01-01T11:00:00+00:00",
    backup_definition: str = "media",
    archive_name: str = "media_FULL_2026-01-01",
) -> None:
    """Insert one restore-test sample into a temporary metrics database."""
    with sqlite3.connect(db_path) as connection:
        connection.execute(
            """
            INSERT INTO restore_test_samples (
                run_id,
                backup_definition,
                archive_name,
                file_path,
                file_size_bytes,
                result,
                fail_reason_id,
                fail_detail,
                tested_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                run_id,
                backup_definition,
                archive_name,
                file_path,
                42,
                result,
                fail_reason_id,
                fail_detail,
                tested_at,
            ),
        )


def _insert_verification_run(
    db_path: Path,
    *,
    run_id: str,
    started_at: str,
    status: str = "SUCCESS",
    backup_definition: str = "media",
    archive_name: str = "media_FULL_2026-01-01",
    archive_type: str | None = "FULL",
    archive_path: str | None = None,
    error_summary: str | None = None,
    hostname: str = "backup-host",
    duration_secs: float = 30.5,
) -> None:
    """Insert one verification-run row into a temporary metrics database."""
    with sqlite3.connect(db_path) as connection:
        connection.execute(
            """
            INSERT INTO verification_runs (
                run_id,
                backup_definition,
                archive_name,
                archive_type,
                archive_path,
                started_at,
                finished_at,
                duration_secs,
                status,
                prereq_status,
                postreq_status,
                integrity_passed,
                restore_test_passed,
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
                error_summary,
                hostname,
                dar_backup_version,
                dar_version
            ) VALUES (
                ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,
                ?, ?, ?, ?, ?, ?, ?, ?
            )
            """,
            (
                run_id,
                backup_definition,
                archive_name,
                archive_type,
                archive_path,
                started_at,
                "2026-01-01T11:00:00+00:00",
                duration_secs,
                status,
                "SUCCESS",
                "SUCCESS",
                1,
                1,
                10,
                2,
                2,
                0,
                0,
                2,
                2,
                2,
                2,
                0,
                "[]",
                "COMPLETED",
                error_summary,
                hostname,
                "1.1.14",
                "2.7.21",
            ),
        )


def _insert_cleanup_run(
    db_path: Path,
    *,
    run_id: str,
    started_at: str,
    mode: str = "AGE_DIFF",
    dry_run: int = 0,
    status: str = "SUCCESS",
    backup_definition: str | None = "media",
    archive_name: str | None = "media_DIFF_2026-01-01",
    archive_type: str | None = "DIFF",
    error_summary: str | None = None,
    hostname: str = "backup-host",
    duration_secs: float = 5.5,
    slices_deleted: int = 1,
    par2_files_deleted: int = 1,
    bytes_deleted: int | None = 1024,
) -> None:
    """Insert one cleanup-run row into a temporary metrics database."""
    with sqlite3.connect(db_path) as connection:
        connection.execute(
            """
            INSERT INTO cleanup_runs (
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
                error_summary,
                hostname,
                dar_backup_version
            ) VALUES (
                ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,
                ?, ?, ?, ?
            )
            """,
            (
                run_id,
                started_at,
                "2026-01-01T12:00:00+00:00",
                duration_secs,
                mode,
                dry_run,
                backup_definition,
                archive_name,
                archive_type,
                30,
                status,
                2,
                slices_deleted,
                0,
                1,
                par2_files_deleted,
                0,
                1,
                1,
                bytes_deleted,
                2048,
                3072,
                error_summary,
                hostname,
                "1.1.14",
            ),
        )


def _seed_reporting_metrics(db_path: Path) -> None:
    """Insert a known cross-table dataset for summary and timeline tests."""
    _insert_backup_run(
        db_path,
        run_id="backup-media-success",
        started_at="2026-01-01T10:00:00+00:00",
        status="SUCCESS",
        backup_definition="media",
        backup_type="FULL",
        archive_name="media_FULL_2026-01-01",
        duration_secs=10.0,
        archive_size_bytes=1000,
        hostname="host-a",
    )
    _insert_backup_run(
        db_path,
        run_id="backup-media-failure",
        started_at="2026-01-02T10:00:00+00:00",
        status="FAILURE",
        backup_definition="media",
        backup_type="FULL",
        archive_name="media_FULL_2026-01-02",
        duration_secs=20.0,
        archive_size_bytes=500,
        failed_phase="CATALOG",
        hostname="host-a",
    )
    _insert_backup_run(
        db_path,
        run_id="backup-home-warning",
        started_at="2026-02-01T10:00:00+00:00",
        status="WARNING",
        backup_definition="home",
        backup_type="INCR",
        archive_name="home_INCR_2026-02-01",
        duration_secs=30.0,
        archive_size_bytes=2000,
        hostname="host-b",
    )
    _insert_backup_run(
        db_path,
        run_id="backup-home-success",
        started_at="2026-02-02T10:00:00+00:00",
        status="SUCCESS",
        backup_definition="home",
        backup_type="INCR",
        archive_name="home_INCR_2026-02-02",
        duration_secs=40.0,
        archive_size_bytes=3000,
        hostname="host-b",
    )
    _insert_verification_run(
        db_path,
        run_id="verify-media-failure",
        started_at="2026-01-01T10:00:00+00:00",
        status="FAILURE",
        duration_secs=5.0,
        hostname="host-a",
    )
    _insert_verification_run(
        db_path,
        run_id="verify-media-success",
        started_at="2026-01-02T10:00:00+00:00",
        status="SUCCESS",
        duration_secs=15.0,
        hostname="host-a",
    )
    _insert_verification_run(
        db_path,
        run_id="verify-home-failure",
        started_at="2026-02-01T10:00:00+00:00",
        status="FAILURE",
        backup_definition="home",
        archive_name="home_INCR_2026-02-01",
        archive_type="INCR",
        duration_secs=25.0,
        hostname="host-b",
    )
    _insert_restore_sample(
        db_path,
        run_id="backup-media-success",
        result="PASS",
        file_path="/private/sample-1.txt",
        tested_at="2026-01-01T11:00:00+00:00",
    )
    _insert_restore_sample(
        db_path,
        run_id="backup-media-success",
        result="PASS",
        file_path="/private/sample-2.txt",
        tested_at="2026-01-01T11:00:00+00:00",
    )
    _insert_restore_sample(
        db_path,
        run_id="backup-media-success",
        result="FAIL",
        file_path="/private/sample-3.txt",
        tested_at="2026-01-01T11:00:00+00:00",
        fail_reason_id=1,
    )
    _insert_restore_sample(
        db_path,
        run_id="backup-home-warning",
        result="SKIP",
        file_path="/private/sample-4.txt",
        tested_at="2026-02-01T11:00:00+00:00",
        backup_definition="home",
        archive_name="home_INCR_2026-02-01",
    )
    _insert_cleanup_run(
        db_path,
        run_id="cleanup-media-success",
        started_at="2026-01-01T12:00:00+00:00",
        mode="SPECIFIC",
        dry_run=0,
        status="SUCCESS",
        backup_definition="media",
        archive_name="media_DIFF_2026-01-01",
        archive_type="DIFF",
        duration_secs=2.0,
        slices_deleted=2,
        par2_files_deleted=3,
        bytes_deleted=100,
        hostname="host-a",
    )
    _insert_cleanup_run(
        db_path,
        run_id="cleanup-media-failure",
        started_at="2026-01-02T12:00:00+00:00",
        mode="SPECIFIC",
        dry_run=0,
        status="FAILURE",
        backup_definition="media",
        archive_name="media_DIFF_2026-01-02",
        archive_type="DIFF",
        duration_secs=4.0,
        slices_deleted=5,
        par2_files_deleted=5,
        bytes_deleted=999,
        hostname="host-a",
    )
    _insert_cleanup_run(
        db_path,
        run_id="cleanup-unassigned-dry-run",
        started_at="2026-01-03T12:00:00+00:00",
        mode="AGE_DIFF",
        dry_run=1,
        status="DRY_RUN",
        backup_definition=None,
        archive_name=None,
        archive_type=None,
        duration_secs=6.0,
        slices_deleted=1,
        par2_files_deleted=1,
        bytes_deleted=500,
    )
    _insert_cleanup_run(
        db_path,
        run_id="cleanup-home-partial",
        started_at="2026-02-01T12:00:00+00:00",
        mode="AGE_INCR",
        dry_run=0,
        status="PARTIAL",
        backup_definition="home",
        archive_name="home_INCR_2026-02-01",
        archive_type="INCR",
        duration_secs=8.0,
        slices_deleted=1,
        par2_files_deleted=4,
        bytes_deleted=300,
        hostname="host-b",
    )


def test_metrics_status_reports_not_configured_without_database() -> None:
    """Unset metrics configuration must report a clear disabled state."""
    status = get_metrics_status(None)

    assert status.database_status == "NOT_CONFIGURED"
    assert status.backup_runs_count is None
    assert status.restore_test_samples_count is None
    assert status.latest_backup_run_id is None


def test_metrics_status_reports_not_created_for_missing_database(
    tmp_path: Path,
) -> None:
    """A configured but absent metrics file must not be created by a read."""
    db_path = tmp_path / "missing-metrics.db"

    status = get_metrics_status(db_path)

    assert status.database_status == "NOT_CREATED"
    assert not db_path.exists()


def test_metrics_status_reports_unavailable_for_directory_path(
    tmp_path: Path,
) -> None:
    """A configured metrics path that is not a file must report unavailable."""
    status = get_metrics_status(tmp_path)

    assert status.database_status == "UNAVAILABLE"
    assert status.backup_runs_count is None


def test_metrics_status_reports_incompatible_database_without_core_tables(
    tmp_path: Path,
) -> None:
    """A SQLite file lacking metrics tables must report an incompatible state."""
    db_path = tmp_path / "wrong-schema.db"
    with sqlite3.connect(db_path) as connection:
        connection.execute("CREATE TABLE unrelated (id INTEGER PRIMARY KEY)")

    status = get_metrics_status(db_path)

    assert status.database_status == "INCOMPATIBLE"
    assert status.backup_runs_count is None


def test_metrics_status_reports_incompatible_when_fail_reason_table_missing(
    tmp_path: Path,
    metrics_db_factory: Callable[[Path], None],
) -> None:
    """A database missing the core failure-reason lookup is incompatible."""
    db_path = tmp_path / "metrics.db"
    metrics_db_factory(db_path)
    with sqlite3.connect(db_path) as connection:
        connection.execute("DROP TABLE restore_test_fail_reasons")

    status = get_metrics_status(db_path)

    assert status.database_status == "INCOMPATIBLE"
    assert status.backup_runs_count is None
    assert status.restore_test_samples_count is None
    assert status.verification_runs_count is None
    assert status.cleanup_runs_count is None
    assert status.latest_backup_run_started_at is None
    assert status.latest_verification_started_at is None
    assert status.latest_cleanup_started_at is None


def test_metrics_status_reports_counts_and_latest_run(
    tmp_path: Path,
    metrics_db_factory: Callable[[Path], None],
) -> None:
    """Available metrics must report table counts and the newest run."""
    db_path = tmp_path / "metrics.db"
    metrics_db_factory(db_path)
    _insert_backup_run(
        db_path,
        run_id="older-run",
        started_at="2026-01-01T10:00:00+00:00",
    )
    _insert_backup_run(
        db_path,
        run_id="newer-run",
        started_at="2026-01-03T10:00:00+00:00",
        status="WARNING",
    )
    _insert_restore_sample(
        db_path,
        run_id="newer-run",
        result="PASS",
        file_path="/private/source/file.txt",
    )
    _insert_verification_run(
        db_path,
        run_id="verification-1",
        started_at="2026-01-01T11:00:00+00:00",
    )
    _insert_cleanup_run(
        db_path,
        run_id="cleanup-1",
        started_at="2026-01-01T12:00:00+00:00",
    )

    status = get_metrics_status(db_path)

    assert status.database_status == "AVAILABLE"
    assert status.backup_runs_count == 2
    assert status.restore_test_samples_count == 1
    assert status.verification_runs_count == 1
    assert status.cleanup_runs_count == 1
    assert status.latest_backup_run_id == "newer-run"
    assert status.latest_backup_run_started_at == "2026-01-03T10:00:00+00:00"
    assert status.latest_backup_run_status == "WARNING"


def test_list_backup_runs_filters_and_orders_newest_first(
    tmp_path: Path,
    metrics_db_factory: Callable[[Path], None],
) -> None:
    """Backup-run listing must filter exactly and order by newest start time."""
    db_path = tmp_path / "metrics.db"
    metrics_db_factory(db_path)
    _insert_backup_run(
        db_path,
        run_id="media-old",
        started_at="2026-01-01T10:00:00+00:00",
    )
    _insert_backup_run(
        db_path,
        run_id="home-new",
        started_at="2026-01-02T10:00:00+00:00",
        backup_definition="home",
        backup_type="INCR",
        archive_name="home_INCR_2026-01-02",
    )
    _insert_backup_run(
        db_path,
        run_id="media-failed",
        started_at="2026-01-03T10:00:00+00:00",
        status="FAILURE",
    )

    listing = list_backup_runs(db_path, limit=10)
    filtered = list_backup_runs(
        db_path,
        backup_definition="media",
        backup_type="FULL",
        status="SUCCESS",
    )
    failed = list_backup_runs(db_path, status="FAILURE")

    assert [run.run_id for run in listing.runs] == [
        "media-failed",
        "home-new",
        "media-old",
    ]
    assert [run.run_id for run in filtered.runs] == ["media-old"]
    assert [run.run_id for run in failed.runs] == ["media-failed"]


def test_list_backup_runs_paginates_and_marks_truncation(
    tmp_path: Path,
    metrics_db_factory: Callable[[Path], None],
) -> None:
    """Pagination must return only one page and expose next-page metadata."""
    db_path = tmp_path / "metrics.db"
    metrics_db_factory(db_path)
    for day in (1, 2, 3):
        _insert_backup_run(
            db_path,
            run_id=f"run-{day}",
            started_at=f"2026-01-0{day}T10:00:00+00:00",
        )

    first_page = list_backup_runs(db_path, limit=2, offset=0)
    second_page = list_backup_runs(db_path, limit=2, offset=2)

    assert first_page.total_count == 3
    assert first_page.returned_count == 2
    assert first_page.truncated is True
    assert first_page.next_offset == 2
    assert [run.run_id for run in first_page.runs] == ["run-3", "run-2"]
    assert second_page.total_count == 3
    assert second_page.returned_count == 1
    assert second_page.truncated is False
    assert second_page.next_offset is None
    assert [run.run_id for run in second_page.runs] == ["run-1"]


@pytest.mark.parametrize(
    ("db_path_is_none", "expected_status"),
    [
        (True, "NOT_CONFIGURED"),
        (False, "NOT_CREATED"),
    ],
)
def test_list_backup_runs_reports_optional_database_state(
    tmp_path: Path,
    db_path_is_none: bool,
    expected_status: str,
) -> None:
    """Listings must represent disabled and missing metrics clearly."""
    db_path = None if db_path_is_none else tmp_path / "missing.db"

    listing = list_backup_runs(db_path)

    assert listing.database_status == expected_status
    assert listing.runs == []
    assert listing.total_count == 0
    assert listing.truncated is False


@pytest.mark.parametrize(
    ("kwargs", "expected_message"),
    [
        ({"limit": 0}, "limit"),
        ({"offset": -1}, "offset"),
        ({"status": "BROKEN"}, "status"),
        ({"backup_definition": "../media"}, "backup_definition"),
        ({"backup_type": "HOURLY"}, "backup_type"),
    ],
)
def test_list_backup_runs_rejects_invalid_inputs_before_database_access(
    kwargs: dict[str, Any],
    expected_message: str,
) -> None:
    """Invalid filters and pagination must fail before SQLite is opened."""
    with pytest.raises(ValueError, match=expected_message):
        list_backup_runs(Path("/missing-metrics.db"), **kwargs)


def test_list_backup_runs_parameterizes_injection_like_filter(
    tmp_path: Path,
    metrics_db_factory: Callable[[Path], None],
) -> None:
    """A SQL-like definition filter must be treated as data, not SQL."""
    db_path = tmp_path / "metrics.db"
    metrics_db_factory(db_path)
    _insert_backup_run(
        db_path,
        run_id="safe-run",
        started_at="2026-01-01T10:00:00+00:00",
    )

    listing = list_backup_runs(
        db_path,
        backup_definition="media' OR 1=1 --",
    )
    remaining = list_backup_runs(db_path)

    assert listing.total_count == 0
    assert listing.runs == []
    assert remaining.total_count == 1


def test_get_backup_run_returns_detail_without_filesystem_paths(
    tmp_path: Path,
    metrics_db_factory: Callable[[Path], None],
) -> None:
    """Run detail must omit path fields and path-bearing error summaries."""
    db_path = tmp_path / "metrics.db"
    metrics_db_factory(db_path)
    secret_archive_path = str(tmp_path / "private" / "archive.1.dar")
    _insert_backup_run(
        db_path,
        run_id="detail-run",
        started_at="2026-01-01T10:00:00+00:00",
    )
    with sqlite3.connect(db_path) as connection:
        connection.execute(
            """
            UPDATE backup_runs
            SET
                run_finished_at = ?,
                duration_secs = 12.5,
                error_summary = ?,
                backup_dir_free_bytes = 1024,
                hostname = 'backup-host',
                verify_passed = 0
            WHERE run_id = ?
            """,
            (
                "2026-01-01T10:00:12+00:00",
                f"verification failed for {secret_archive_path}",
                "detail-run",
            ),
        )

    result = get_backup_run(db_path, "detail-run")

    assert result.database_status == "AVAILABLE"
    assert result.found is True
    assert result.ambiguous is False
    assert result.matching_rows == 1
    assert result.run is not None
    assert result.run.run_id == "detail-run"
    assert result.run.duration_secs == 12.5
    assert result.run.backup_dir_free_bytes == 1024
    assert result.run.verify_passed is False
    dumped = result.model_dump()
    assert "archive_path" not in dumped
    assert "error_summary" not in dumped
    assert "file_path" not in dumped
    assert secret_archive_path not in result.model_dump_json()
    assert str(tmp_path) not in result.model_dump_json()


def test_get_backup_run_reports_missing_run(
    tmp_path: Path,
    metrics_db_factory: Callable[[Path], None],
) -> None:
    """A missing run identifier must return found false without an error."""
    db_path = tmp_path / "metrics.db"
    metrics_db_factory(db_path)

    result = get_backup_run(db_path, "missing-run")

    assert result.database_status == "AVAILABLE"
    assert result.found is False
    assert result.ambiguous is False
    assert result.matching_rows == 0
    assert result.run is None


def test_get_backup_run_shared_run_id_reports_ambiguity_and_resolves_row_id(
    tmp_path: Path,
    metrics_db_factory: Callable[[Path], None],
) -> None:
    """Shared run IDs must be ambiguous until a row_id selects one row."""
    db_path = tmp_path / "metrics.db"
    metrics_db_factory(db_path)
    _insert_backup_run(
        db_path,
        run_id="shared-run",
        started_at="2026-01-01T10:00:00+00:00",
        backup_definition="def-a",
        backup_type="FULL",
        archive_name="def-a_FULL_2026-01-01",
    )
    _insert_backup_run(
        db_path,
        run_id="shared-run",
        started_at="2026-01-01T10:00:00+00:00",
        backup_definition="def-b",
        backup_type="INCR",
        archive_name="def-b_INCR_2026-01-01",
    )
    with sqlite3.connect(db_path) as connection:
        rows = dict(
            connection.execute(
                """
                SELECT backup_definition, id
                FROM backup_runs
                WHERE run_id = ?
                """,
                ("shared-run",),
            ).fetchall()
        )
    selected_id = int(rows["def-b"])

    ambiguous = get_backup_run(db_path, "shared-run")
    selected = get_backup_run(db_path, "shared-run", row_id=selected_id)
    mismatched = get_backup_run(db_path, "other-run", row_id=selected_id)

    assert ambiguous.database_status == "AVAILABLE"
    assert ambiguous.found is False
    assert ambiguous.ambiguous is True
    assert ambiguous.matching_rows == 2
    assert ambiguous.run is None

    assert selected.found is True
    assert selected.ambiguous is False
    assert selected.matching_rows == 1
    assert selected.run is not None
    assert selected.run.backup_definition == "def-b"

    assert mismatched.found is False
    assert mismatched.ambiguous is False
    assert mismatched.matching_rows == 0
    assert mismatched.run is None


@pytest.mark.parametrize(
    ("row_id", "expected_exception", "expected_message"),
    [
        (0, ValueError, "row_id"),
        (-1, ValueError, "row_id"),
        (True, TypeError, "row_id"),
        (1.5, TypeError, "row_id"),
    ],
)
def test_get_backup_run_rejects_invalid_row_id(
    row_id: Any,
    expected_exception: type[Exception],
    expected_message: str,
) -> None:
    """Malformed row selectors must fail before database access."""
    with pytest.raises(expected_exception, match=expected_message):
        get_backup_run(None, "valid-run", row_id=row_id)


@pytest.mark.parametrize(
    "run_id",
    [
        "",
        "   ",
        "x" * 129,
        "bad\nrun",
    ],
)
def test_get_backup_run_rejects_invalid_run_id(run_id: str) -> None:
    """Malformed run identifiers must fail before any database access."""
    with pytest.raises(ValueError, match="run_id"):
        get_backup_run(None, run_id)


def test_get_backup_run_parameterizes_injection_like_run_id(
    tmp_path: Path,
    metrics_db_factory: Callable[[Path], None],
) -> None:
    """A SQL-like run identifier must be treated as data."""
    db_path = tmp_path / "metrics.db"
    metrics_db_factory(db_path)
    _insert_backup_run(
        db_path,
        run_id="safe-run",
        started_at="2026-01-01T10:00:00+00:00",
    )

    result = get_backup_run(db_path, "x' OR '1'='1")

    assert result.database_status == "AVAILABLE"
    assert result.found is False
    assert result.ambiguous is False
    assert result.matching_rows == 0
    assert get_metrics_status(db_path).backup_runs_count == 1


def test_list_restore_test_samples_returns_path_free_results(
    tmp_path: Path,
    metrics_db_factory: Callable[[Path], None],
) -> None:
    """Restore-test samples must include outcomes and codes, never file paths."""
    db_path = tmp_path / "metrics.db"
    metrics_db_factory(db_path)
    secret_file = str(tmp_path / "private" / "source-file.txt")
    _insert_restore_sample(
        db_path,
        run_id="run-1",
        result="PASS",
        file_path=secret_file,
    )
    _insert_restore_sample(
        db_path,
        run_id="run-1",
        result="FAIL",
        file_path=secret_file,
        fail_reason_id=1,
        fail_detail=f"file not found: {secret_file}",
    )

    listing = list_restore_test_samples(db_path, "run-1")

    assert listing.database_status == "AVAILABLE"
    assert listing.total_count == 2
    assert [sample.result for sample in listing.samples] == ["PASS", "FAIL"]
    assert listing.samples[0].fail_reason_code is None
    assert listing.samples[1].fail_reason_code == "CONTENT_MISMATCH"
    assert "file_path" not in listing.samples[0].model_dump()
    assert "fail_detail" not in listing.samples[1].model_dump()
    assert str(tmp_path) not in listing.model_dump_json()


def test_list_restore_test_samples_filters_and_paginates(
    tmp_path: Path,
    metrics_db_factory: Callable[[Path], None],
) -> None:
    """Restore-test listings must filter by result and expose page metadata."""
    db_path = tmp_path / "metrics.db"
    metrics_db_factory(db_path)
    for index, result in enumerate(("PASS", "FAIL", "PASS"), start=1):
        _insert_restore_sample(
            db_path,
            run_id="run-1",
            result=result,
            file_path=f"/private/file-{index}.txt",
        )

    failed = list_restore_test_samples(db_path, "run-1", result="FAIL")
    first_page = list_restore_test_samples(db_path, "run-1", limit=1)
    second_page = list_restore_test_samples(db_path, "run-1", limit=1, offset=1)

    assert failed.total_count == 1
    assert [sample.result for sample in failed.samples] == ["FAIL"]
    assert first_page.total_count == 3
    assert first_page.returned_count == 1
    assert first_page.truncated is True
    assert first_page.next_offset == 1
    assert second_page.offset == 1
    assert second_page.returned_count == 1


def test_list_restore_test_samples_reports_optional_database_state(
    tmp_path: Path,
) -> None:
    """Missing or disabled metrics must return an empty structured listing."""
    disabled = list_restore_test_samples(None, "run-1")
    missing = list_restore_test_samples(tmp_path / "missing.db", "run-1")

    assert disabled.database_status == "NOT_CONFIGURED"
    assert disabled.samples == []
    assert missing.database_status == "NOT_CREATED"
    assert missing.samples == []


@pytest.mark.parametrize(
    ("kwargs", "expected_message"),
    [
        ({"run_id": ""}, "run_id"),
        ({"run_id": "run-1", "result": "UNKNOWN"}, "result"),
        ({"run_id": "run-1", "limit": 0}, "limit"),
        ({"run_id": "run-1", "offset": -1}, "offset"),
    ],
)
def test_list_restore_test_samples_rejects_invalid_inputs(
    kwargs: dict[str, Any],
    expected_message: str,
) -> None:
    """Invalid restore-sample filters must fail before database access."""
    run_id = str(kwargs.pop("run_id", "run-1"))
    with pytest.raises(ValueError, match=expected_message):
        list_restore_test_samples(None, run_id, **kwargs)


def test_metrics_connection_is_read_only(
    tmp_path: Path,
    metrics_db_factory: Callable[[Path], None],
) -> None:
    """The metrics SQLite connection must reject attempts to write."""
    db_path = tmp_path / "metrics.db"
    metrics_db_factory(db_path)
    connection = _connect_readonly(db_path)
    try:
        with pytest.raises(sqlite3.OperationalError, match="readonly"):
            connection.execute("INSERT INTO cleanup_runs DEFAULT VALUES")
    finally:
        connection.close()


def test_metrics_status_reports_phase2_counts_and_latest_timestamps(
    tmp_path: Path,
    metrics_db_factory: Callable[[Path], None],
) -> None:
    """Metrics status must report verification and cleanup counts and timestamps."""
    db_path = tmp_path / "metrics.db"
    metrics_db_factory(db_path)
    _insert_verification_run(
        db_path,
        run_id="verify-old",
        started_at="2026-01-01T10:00:00+00:00",
    )
    _insert_verification_run(
        db_path,
        run_id="verify-new",
        started_at="2026-01-03T10:00:00+00:00",
        status="FAILURE",
    )
    _insert_cleanup_run(
        db_path,
        run_id="cleanup-old",
        started_at="2026-01-02T10:00:00+00:00",
    )
    _insert_cleanup_run(
        db_path,
        run_id="cleanup-new",
        started_at="2026-01-04T10:00:00+00:00",
        status="PARTIAL",
    )

    status = get_metrics_status(db_path)

    assert status.database_status == "AVAILABLE"
    assert status.verification_runs_count == 2
    assert status.cleanup_runs_count == 2
    assert status.latest_verification_started_at == "2026-01-03T10:00:00+00:00"
    assert status.latest_cleanup_started_at == "2026-01-04T10:00:00+00:00"


def test_phase2_tools_are_incompatible_when_target_tables_are_absent(
    tmp_path: Path,
    metrics_db_factory: Callable[[Path], None],
) -> None:
    """Older databases must keep status available but fail phase 2 target queries."""
    db_path = tmp_path / "older-metrics.db"
    metrics_db_factory(db_path)
    with sqlite3.connect(db_path) as connection:
        connection.execute("DROP TABLE verification_runs")
        connection.execute("DROP TABLE cleanup_runs")

    status = get_metrics_status(db_path)
    verification_listing = list_verification_runs(db_path)
    verification_result = get_verification_run(db_path, "missing-run")
    cleanup_listing = list_cleanup_runs(db_path)

    assert status.database_status == "AVAILABLE"
    assert status.verification_runs_count is None
    assert status.cleanup_runs_count is None
    assert status.latest_verification_started_at is None
    assert status.latest_cleanup_started_at is None
    assert verification_listing.database_status == "INCOMPATIBLE"
    assert verification_listing.runs == []
    assert verification_result.database_status == "INCOMPATIBLE"
    assert verification_result.found is False
    assert cleanup_listing.database_status == "INCOMPATIBLE"
    assert cleanup_listing.runs == []


def test_list_verification_runs_filters_and_orders_newest_first(
    tmp_path: Path,
    metrics_db_factory: Callable[[Path], None],
) -> None:
    """Verification listing must filter exactly and order newest first."""
    db_path = tmp_path / "metrics.db"
    metrics_db_factory(db_path)
    _insert_verification_run(
        db_path,
        run_id="verify-old",
        started_at="2026-01-01T10:00:00+00:00",
    )
    _insert_verification_run(
        db_path,
        run_id="verify-home",
        started_at="2026-01-02T10:00:00+00:00",
        backup_definition="home",
        archive_name="home_INCR_2026-01-02",
        archive_type="INCR",
        status="FAILURE",
    )
    _insert_verification_run(
        db_path,
        run_id="verify-warning",
        started_at="2026-01-03T10:00:00+00:00",
        status="WARNING",
    )

    listing = list_verification_runs(db_path, limit=10)
    filtered = list_verification_runs(
        db_path,
        backup_definition="media",
        archive_type="FULL",
        status="SUCCESS",
    )
    failed = list_verification_runs(db_path, status="FAILURE")

    assert [run.run_id for run in listing.runs] == [
        "verify-warning",
        "verify-home",
        "verify-old",
    ]
    assert [run.run_id for run in filtered.runs] == ["verify-old"]
    assert [run.run_id for run in failed.runs] == ["verify-home"]


def test_list_verification_runs_paginates_and_marks_truncation(
    tmp_path: Path,
    metrics_db_factory: Callable[[Path], None],
) -> None:
    """Verification pagination must expose next-page metadata."""
    db_path = tmp_path / "metrics.db"
    metrics_db_factory(db_path)
    for day in (1, 2, 3):
        _insert_verification_run(
            db_path,
            run_id=f"verify-{day}",
            started_at=f"2026-01-0{day}T10:00:00+00:00",
        )

    first_page = list_verification_runs(db_path, limit=2)
    second_page = list_verification_runs(db_path, limit=2, offset=2)

    assert first_page.total_count == 3
    assert first_page.returned_count == 2
    assert first_page.truncated is True
    assert first_page.next_offset == 2
    assert [run.run_id for run in first_page.runs] == ["verify-3", "verify-2"]
    assert second_page.returned_count == 1
    assert second_page.truncated is False
    assert second_page.next_offset is None


@pytest.mark.parametrize(
    ("kwargs", "expected_message"),
    [
        ({"limit": 0}, "limit"),
        ({"offset": -1}, "offset"),
        ({"status": "BROKEN"}, "status"),
        ({"archive_type": "HOURLY"}, "backup_type"),
        ({"backup_definition": "../media"}, "backup_definition"),
    ],
)
def test_list_verification_runs_rejects_invalid_inputs(
    kwargs: dict[str, Any],
    expected_message: str,
) -> None:
    """Invalid verification filters must fail before database access."""
    with pytest.raises(ValueError, match=expected_message):
        list_verification_runs(Path("/missing-metrics.db"), **kwargs)


def test_get_verification_run_returns_detail_without_paths(
    tmp_path: Path,
    metrics_db_factory: Callable[[Path], None],
) -> None:
    """Verification detail must omit archive paths and free-form error summaries."""
    db_path = tmp_path / "metrics.db"
    metrics_db_factory(db_path)
    secret_path = str(tmp_path / "private" / "archive.1.dar")
    _insert_verification_run(
        db_path,
        run_id="verify-detail",
        started_at="2026-01-01T10:00:00+00:00",
        archive_path=secret_path,
        error_summary=f"verification failed for {secret_path}",
    )
    with sqlite3.connect(db_path) as connection:
        connection.execute(
            """
            UPDATE verification_runs
            SET restore_test_unavailable_slice_numbers = '[1,2]'
            WHERE run_id = ?
            """,
            ("verify-detail",),
        )

    result = get_verification_run(db_path, "verify-detail")

    assert result.database_status == "AVAILABLE"
    assert result.found is True
    assert result.run is not None
    assert result.run.run_id == "verify-detail"
    assert result.run.restore_test_unavailable_slice_numbers == "[1,2]"
    dumped = result.model_dump()
    assert "archive_path" not in dumped
    assert "error_summary" not in dumped
    assert secret_path not in result.model_dump_json()


def test_get_verification_run_reports_missing_run(
    tmp_path: Path,
    metrics_db_factory: Callable[[Path], None],
) -> None:
    """A missing verification run must return found false."""
    db_path = tmp_path / "metrics.db"
    metrics_db_factory(db_path)

    result = get_verification_run(db_path, "missing-run")

    assert result.database_status == "AVAILABLE"
    assert result.found is False
    assert result.run is None


def test_phase2_list_tools_report_optional_database_state(
    tmp_path: Path,
) -> None:
    """Disabled and missing metrics must produce structured empty listings."""
    verification_disabled = list_verification_runs(None)
    verification_missing = list_verification_runs(tmp_path / "missing.db")
    cleanup_disabled = list_cleanup_runs(None)
    cleanup_missing = list_cleanup_runs(tmp_path / "missing.db")

    assert verification_disabled.database_status == "NOT_CONFIGURED"
    assert verification_disabled.runs == []
    assert verification_missing.database_status == "NOT_CREATED"
    assert cleanup_disabled.database_status == "NOT_CONFIGURED"
    assert cleanup_disabled.runs == []
    assert cleanup_missing.database_status == "NOT_CREATED"


def test_list_cleanup_runs_filters_orders_and_preserves_nonunique_run_ids(
    tmp_path: Path,
    metrics_db_factory: Callable[[Path], None],
) -> None:
    """Cleanup listing must operate on rows even when a run_id repeats."""
    db_path = tmp_path / "metrics.db"
    metrics_db_factory(db_path)
    secret_path = str(tmp_path / "private" / "cleanup.log")
    _insert_cleanup_run(
        db_path,
        run_id="shared-cleanup",
        started_at="2026-01-01T10:00:00+00:00",
    )
    _insert_cleanup_run(
        db_path,
        run_id="shared-cleanup",
        started_at="2026-01-03T10:00:00+00:00",
        dry_run=1,
        status="PARTIAL",
        error_summary=f"cleanup failed for {secret_path}",
    )
    _insert_cleanup_run(
        db_path,
        run_id="specific-cleanup",
        started_at="2026-01-02T10:00:00+00:00",
        mode="SPECIFIC",
        status="FAILURE",
        backup_definition="home",
        archive_name="home_FULL_2026-01-02",
        archive_type="FULL",
    )

    listing = list_cleanup_runs(db_path, limit=10)
    dry_runs = list_cleanup_runs(db_path, dry_run=True)
    real_runs = list_cleanup_runs(db_path, dry_run=False)
    partial = list_cleanup_runs(db_path, status="PARTIAL")
    specific = list_cleanup_runs(db_path, mode="SPECIFIC")
    home = list_cleanup_runs(db_path, backup_definition="home")

    assert [run.started_at for run in listing.runs] == [
        "2026-01-03T10:00:00+00:00",
        "2026-01-02T10:00:00+00:00",
        "2026-01-01T10:00:00+00:00",
    ]
    assert sum(run.run_id == "shared-cleanup" for run in listing.runs) == 2
    assert [run.run_id for run in dry_runs.runs] == ["shared-cleanup"]
    assert len(real_runs.runs) == 2
    assert [run.run_id for run in partial.runs] == ["shared-cleanup"]
    assert [run.run_id for run in specific.runs] == ["specific-cleanup"]
    assert [run.run_id for run in home.runs] == ["specific-cleanup"]
    assert "error_summary" not in listing.runs[0].model_dump()
    assert secret_path not in listing.model_dump_json()


def test_list_cleanup_runs_paginates_and_marks_truncation(
    tmp_path: Path,
    metrics_db_factory: Callable[[Path], None],
) -> None:
    """Cleanup pagination must operate on rows in newest-first order."""
    db_path = tmp_path / "metrics.db"
    metrics_db_factory(db_path)
    for day in (1, 2, 3):
        _insert_cleanup_run(
            db_path,
            run_id=f"cleanup-{day}",
            started_at=f"2026-01-0{day}T10:00:00+00:00",
        )

    first_page = list_cleanup_runs(db_path, limit=2)
    second_page = list_cleanup_runs(db_path, limit=2, offset=2)

    assert first_page.total_count == 3
    assert first_page.returned_count == 2
    assert first_page.truncated is True
    assert first_page.next_offset == 2
    assert [run.run_id for run in first_page.runs] == ["cleanup-3", "cleanup-2"]
    assert second_page.returned_count == 1
    assert second_page.truncated is False
    assert second_page.next_offset is None


@pytest.mark.parametrize(
    ("kwargs", "expected_message"),
    [
        ({"limit": 0}, "limit"),
        ({"offset": -1}, "offset"),
        ({"mode": "UNKNOWN"}, "mode"),
        ({"status": "BROKEN"}, "status"),
        ({"backup_definition": "../media"}, "backup_definition"),
    ],
)
def test_list_cleanup_runs_rejects_invalid_inputs(
    kwargs: dict[str, Any],
    expected_message: str,
) -> None:
    """Invalid cleanup filters must fail before database access."""
    with pytest.raises(ValueError, match=expected_message):
        list_cleanup_runs(Path("/missing-metrics.db"), **kwargs)


def test_list_cleanup_runs_rejects_non_boolean_dry_run() -> None:
    """Direct calls must reject non-boolean dry_run values."""
    invalid_dry_run: Any = 1

    with pytest.raises(TypeError, match="dry_run"):
        list_cleanup_runs(None, dry_run=invalid_dry_run)


def test_phase2_filters_parameterize_injection_like_values(
    tmp_path: Path,
    metrics_db_factory: Callable[[Path], None],
) -> None:
    """SQL-like definition filters must remain data for both phase 2 lists."""
    db_path = tmp_path / "metrics.db"
    metrics_db_factory(db_path)
    _insert_verification_run(
        db_path,
        run_id="verify-safe",
        started_at="2026-01-01T10:00:00+00:00",
    )
    _insert_cleanup_run(
        db_path,
        run_id="cleanup-safe",
        started_at="2026-01-01T10:00:00+00:00",
    )
    injection = "x' OR 1=1 --"

    verification = list_verification_runs(db_path, backup_definition=injection)
    cleanup = list_cleanup_runs(db_path, backup_definition=injection)

    assert verification.total_count == 0
    assert cleanup.total_count == 0
    assert list_verification_runs(db_path).total_count == 1
    assert list_cleanup_runs(db_path).total_count == 1


def test_phase2_validators_normalize_and_reject_invalid_values() -> None:
    """Verification and cleanup validators must enforce their schema literals."""
    assert validate_verification_run_status("warning") == "WARNING"
    assert validate_cleanup_mode("age_diff") == "AGE_DIFF"
    assert validate_cleanup_run_status("dry_run") == "DRY_RUN"
    assert validate_cleanup_dry_run(True) is True
    assert validate_cleanup_dry_run(None) is None

    with pytest.raises(ValueError, match="status"):
        validate_verification_run_status("BROKEN")
    with pytest.raises(ValueError, match="mode"):
        validate_cleanup_mode("BROKEN")
    with pytest.raises(ValueError, match="status"):
        validate_cleanup_run_status("BROKEN")

    invalid_dry_run: Any = 1
    with pytest.raises(TypeError, match="dry_run"):
        validate_cleanup_dry_run(invalid_dry_run)


def test_query_filter_validators_accept_valid_values() -> None:
    """Phase 3 filter validators must accept and normalize valid inputs."""
    assert (
        validate_archive_name_filter("media_FULL_2026-01-01") == "media_FULL_2026-01-01"
    )
    assert validate_hostname_filter("backup-host") == "backup-host"
    assert validate_date_range("2026-01-01", "2026-01-31") == (
        "2026-01-01",
        "2026-01-31",
    )
    assert validate_backup_failed_phase("catalog") == "CATALOG"
    assert validate_archive_deleted_filter(False) is False
    assert validate_metrics_time_bucket("week") == "WEEK"


@pytest.mark.parametrize(
    ("validator", "value", "expected_message"),
    [
        (validate_archive_name_filter, "../media", "archive_name"),
        (validate_hostname_filter, "", "hostname"),
        (validate_hostname_filter, "x" * 256, "hostname"),
        (validate_backup_failed_phase, "UNKNOWN", "failed_phase"),
        (validate_metrics_time_bucket, "YEAR", "bucket"),
    ],
)
def test_query_filter_validators_reject_invalid_values(
    validator: Callable[[str], object],
    value: str,
    expected_message: str,
) -> None:
    """Phase 3 validators must reject invalid filter values clearly."""
    with pytest.raises(ValueError, match=expected_message):
        validator(value)


def test_validate_date_range_rejects_bad_format_and_reversed_range() -> None:
    """Date-range validation must reject malformed dates and reversed ranges."""
    with pytest.raises(ValueError, match="YYYY-MM-DD"):
        validate_date_range("2026-1-01", None)
    with pytest.raises(ValueError, match="valid calendar date"):
        validate_date_range("2026-02-30", None)
    with pytest.raises(ValueError, match="must be <="):
        validate_date_range("2026-02-01", "2026-01-01")


def test_validate_archive_deleted_filter_rejects_non_boolean() -> None:
    """Archive deletion-state validation must reject non-boolean values."""
    invalid_value: Any = 1
    with pytest.raises(TypeError, match="archive_deleted"):
        validate_archive_deleted_filter(invalid_value)


def test_backup_run_filters_support_host_phase_deletion_and_dates(
    tmp_path: Path,
    metrics_db_factory: Callable[[Path], None],
) -> None:
    """Backup listings must apply the expanded filters exactly."""
    db_path = tmp_path / "metrics.db"
    metrics_db_factory(db_path)
    _insert_backup_run(
        db_path,
        run_id="backup-old",
        started_at="2026-01-01T10:00:00+00:00",
        status="FAILURE",
        archive_name="media_FULL_2026-01-01",
        failed_phase="CATALOG",
        hostname="host-a",
    )
    _insert_backup_run(
        db_path,
        run_id="backup-deleted",
        started_at="2026-02-02T10:00:00+00:00",
        backup_definition="home",
        backup_type="INCR",
        archive_name="home_INCR_2026-02-02",
        hostname="host-b",
        archive_deleted_at="2026-02-03T10:00:00+00:00",
    )
    _insert_backup_run(
        db_path,
        run_id="backup-mid",
        started_at="2026-01-15T10:00:00+00:00",
        backup_type="DIFF",
        archive_name="media_DIFF_2026-01-15",
        hostname="host-a",
    )

    assert [
        run.run_id
        for run in list_backup_runs(
            db_path,
            archive_name="media_FULL_2026-01-01",
        ).runs
    ] == ["backup-old"]
    assert [
        run.run_id for run in list_backup_runs(db_path, hostname="host-a").runs
    ] == ["backup-mid", "backup-old"]
    assert [
        run.run_id for run in list_backup_runs(db_path, failed_phase="CATALOG").runs
    ] == ["backup-old"]
    assert [
        run.run_id for run in list_backup_runs(db_path, archive_deleted=True).runs
    ] == ["backup-deleted"]
    assert [
        run.run_id for run in list_backup_runs(db_path, archive_deleted=False).runs
    ] == ["backup-mid", "backup-old"]
    assert [
        run.run_id
        for run in list_backup_runs(
            db_path,
            started_from="2026-01-10",
            started_to="2026-01-31",
        ).runs
    ] == ["backup-mid"]


def test_verification_filters_support_archive_host_and_dates(
    tmp_path: Path,
    metrics_db_factory: Callable[[Path], None],
) -> None:
    """Verification listings must apply archive, host, and date filters."""
    db_path = tmp_path / "metrics.db"
    metrics_db_factory(db_path)
    _insert_verification_run(
        db_path,
        run_id="verify-old",
        started_at="2026-01-01T10:00:00+00:00",
        archive_name="media_FULL_2026-01-01",
        hostname="host-a",
    )
    _insert_verification_run(
        db_path,
        run_id="verify-home",
        started_at="2026-02-02T10:00:00+00:00",
        backup_definition="home",
        archive_name="home_INCR_2026-02-02",
        archive_type="INCR",
        hostname="host-b",
    )
    _insert_verification_run(
        db_path,
        run_id="verify-mid",
        started_at="2026-01-15T10:00:00+00:00",
        archive_name="media_DIFF_2026-01-15",
        archive_type="DIFF",
        hostname="host-a",
    )

    assert [
        run.run_id
        for run in list_verification_runs(
            db_path,
            archive_name="media_FULL_2026-01-01",
        ).runs
    ] == ["verify-old"]
    assert [
        run.run_id for run in list_verification_runs(db_path, hostname="host-a").runs
    ] == ["verify-mid", "verify-old"]
    assert [
        run.run_id
        for run in list_verification_runs(
            db_path,
            started_from="2026-01-10",
            started_to="2026-01-31",
        ).runs
    ] == ["verify-mid"]


def test_cleanup_filters_support_run_archive_type_host_and_dates(
    tmp_path: Path,
    metrics_db_factory: Callable[[Path], None],
) -> None:
    """Cleanup listings must apply invocation, archive, host, and date filters."""
    db_path = tmp_path / "metrics.db"
    metrics_db_factory(db_path)
    _insert_cleanup_run(
        db_path,
        run_id="shared-cleanup",
        started_at="2026-01-01T10:00:00+00:00",
        archive_name="media_DIFF_2026-01-01",
        archive_type="DIFF",
        hostname="host-a",
    )
    _insert_cleanup_run(
        db_path,
        run_id="shared-cleanup",
        started_at="2026-02-02T10:00:00+00:00",
        archive_name="media_INCR_2026-02-02",
        archive_type="INCR",
        hostname="host-b",
    )
    _insert_cleanup_run(
        db_path,
        run_id="other-cleanup",
        started_at="2026-01-15T10:00:00+00:00",
        backup_definition="home",
        archive_name="home_FULL_2026-01-15",
        archive_type="FULL",
        hostname="host-a",
    )

    assert [
        run.archive_type
        for run in list_cleanup_runs(db_path, run_id="shared-cleanup").runs
    ] == ["INCR", "DIFF"]
    assert [
        run.archive_name for run in list_cleanup_runs(db_path, archive_type="DIFF").runs
    ] == ["media_DIFF_2026-01-01"]
    assert [
        run.run_id for run in list_cleanup_runs(db_path, hostname="host-a").runs
    ] == ["other-cleanup", "shared-cleanup"]
    assert [
        run.archive_name
        for run in list_cleanup_runs(
            db_path,
            archive_name="media_INCR_2026-02-02",
        ).runs
    ] == ["media_INCR_2026-02-02"]
    assert [
        run.run_id
        for run in list_cleanup_runs(
            db_path,
            started_from="2026-01-10",
            started_to="2026-01-31",
        ).runs
    ] == ["other-cleanup"]


def test_restore_sample_filters_support_archive_type_name_and_dates(
    tmp_path: Path,
    metrics_db_factory: Callable[[Path], None],
) -> None:
    """Restore-sample listings must apply archive and date filters."""
    db_path = tmp_path / "metrics.db"
    metrics_db_factory(db_path)
    _insert_backup_run(
        db_path,
        run_id="sample-full-run",
        started_at="2026-01-01T10:00:00+00:00",
        backup_type="FULL",
        archive_name="media_FULL_2026-01-01",
    )
    _insert_restore_sample(
        db_path,
        run_id="sample-full-run",
        result="PASS",
        file_path="/private/sample.txt",
        archive_name="media_FULL_2026-01-01",
        tested_at="2026-01-01T11:00:00+00:00",
    )

    assert (
        list_restore_test_samples(
            db_path,
            "sample-full-run",
            archive_type="FULL",
        ).total_count
        == 1
    )
    assert (
        list_restore_test_samples(
            db_path,
            "sample-full-run",
            archive_type="DIFF",
        ).total_count
        == 0
    )
    assert (
        list_restore_test_samples(
            db_path,
            "sample-full-run",
            archive_name="media_FULL_2026-01-01",
        ).total_count
        == 1
    )
    assert (
        list_restore_test_samples(
            db_path,
            "sample-full-run",
            tested_from="2026-01-02",
            tested_to="2026-01-31",
        ).total_count
        == 0
    )


def test_restore_sample_archive_type_filter_requires_full_linkage(
    tmp_path: Path,
    metrics_db_factory: Callable[[Path], None],
) -> None:
    """Archive type must match run_id, definition, archive name, and type."""
    db_path = tmp_path / "metrics.db"
    metrics_db_factory(db_path)
    _insert_backup_run(
        db_path,
        run_id="shared-run",
        started_at="2026-01-01T10:00:00+00:00",
        backup_definition="def-a",
        backup_type="FULL",
        archive_name="def-a_FULL_2026-01-01",
        archive_size_bytes=100,
    )
    _insert_backup_run(
        db_path,
        run_id="shared-run",
        started_at="2026-01-01T10:00:00+00:00",
        backup_definition="def-b",
        backup_type="INCR",
        archive_name="def-b_INCR_2026-01-01",
        archive_size_bytes=200,
    )
    _insert_restore_sample(
        db_path,
        run_id="shared-run",
        result="PASS",
        file_path="/private/def-a.txt",
        backup_definition="def-a",
        archive_name="def-a_FULL_2026-01-01",
        tested_at="2026-01-01T11:00:00+00:00",
    )
    _insert_restore_sample(
        db_path,
        run_id="shared-run",
        result="PASS",
        file_path="/private/def-b.txt",
        backup_definition="def-b",
        archive_name="def-b_INCR_2026-01-01",
        tested_at="2026-01-01T11:00:00+00:00",
    )

    samples = list_restore_test_samples(
        db_path,
        "shared-run",
        archive_type="FULL",
    )
    summary = get_metrics_summary(db_path, archive_type="FULL")
    timeline = get_metrics_timeline(db_path, bucket="DAY", archive_type="FULL")

    assert samples.total_count == 1
    assert samples.samples[0].backup_definition == "def-a"
    assert summary.summary is not None
    assert summary.summary.restore_samples_count == 1
    assert summary.summary.restore_samples_passed == 1
    assert len(timeline.buckets) == 1
    assert timeline.buckets[0].restore_samples_passed == 1


def test_list_restore_test_fail_reasons_returns_sorted_bounded_codes(
    tmp_path: Path,
    metrics_db_factory: Callable[[Path], None],
) -> None:
    """Failure reason lookup must return sorted paginated stable codes."""
    db_path = tmp_path / "metrics.db"
    metrics_db_factory(db_path)

    first_page = list_restore_test_fail_reasons(db_path, limit=2)
    second_page = list_restore_test_fail_reasons(db_path, limit=2, offset=2)

    assert first_page.database_status == "AVAILABLE"
    assert first_page.total_count == 6
    assert [reason.code for reason in first_page.reasons] == [
        "CONTENT_MISMATCH",
        "METADATA_MISMATCH",
    ]
    assert first_page.truncated is True
    assert first_page.next_offset == 2
    assert [reason.code for reason in second_page.reasons] == [
        "PERMISSION_ERROR",
        "RESTORED_MISSING",
    ]


def test_list_restore_test_fail_reasons_reports_missing_table(
    tmp_path: Path,
    metrics_db_factory: Callable[[Path], None],
) -> None:
    """A missing lookup table must return an incompatible empty listing."""
    db_path = tmp_path / "metrics.db"
    metrics_db_factory(db_path)
    with sqlite3.connect(db_path) as connection:
        connection.execute("DROP TABLE restore_test_fail_reasons")

    listing = list_restore_test_fail_reasons(db_path)

    assert listing.database_status == "INCOMPATIBLE"
    assert listing.reasons == []


def test_get_metrics_summary_aggregates_cross_table_metrics(
    tmp_path: Path,
    metrics_db_factory: Callable[[Path], None],
) -> None:
    """Summary must compute totals, rates, averages, and definition breakdowns."""
    db_path = tmp_path / "metrics.db"
    metrics_db_factory(db_path)
    _seed_reporting_metrics(db_path)

    result = get_metrics_summary(db_path)

    assert result.database_status == "AVAILABLE"
    summary = result.summary
    assert summary is not None
    assert summary.backup_runs_count == 4
    assert summary.backup_success_count == 2
    assert summary.backup_warning_count == 1
    assert summary.backup_failure_count == 1
    assert summary.backup_skipped_count == 0
    assert summary.backup_duration_secs_avg == pytest.approx(25.0)
    assert summary.backup_duration_secs_min == pytest.approx(10.0)
    assert summary.backup_duration_secs_max == pytest.approx(40.0)
    assert summary.archive_bytes_added_total == 6000
    assert summary.verification_runs_count == 3
    assert summary.verification_success_count == 1
    assert summary.verification_warning_count == 0
    assert summary.verification_failure_count == 2
    assert summary.verification_failure_rate == pytest.approx(2.0 / 3.0)
    assert summary.verification_duration_secs_avg == pytest.approx(15.0)
    assert summary.restore_samples_count == 4
    assert summary.restore_samples_passed == 2
    assert summary.restore_samples_failed == 1
    assert summary.restore_samples_skipped == 1
    assert summary.restore_failure_rate == pytest.approx(1.0 / 3.0)
    assert summary.cleanup_runs_count == 4
    assert summary.cleanup_success_count == 1
    assert summary.cleanup_partial_count == 1
    assert summary.cleanup_failure_count == 1
    assert summary.cleanup_dry_run_count == 1
    assert summary.cleanup_skipped_count == 0
    assert summary.cleanup_bytes_reclaimed_total == 400
    assert summary.cleanup_slices_deleted_total == 3
    assert summary.cleanup_par2_files_deleted_total == 7
    assert summary.cleanup_duration_secs_avg == pytest.approx(5.0)
    assert summary.total_definitions == 3
    assert summary.returned_definitions == 3
    assert summary.truncated is False
    assert [item.backup_definition for item in summary.by_definition] == [
        "home",
        "media",
        None,
    ]

    home, media, unassigned = summary.by_definition
    assert home.backup_runs_count == 2
    assert home.backup_success_count == 1
    assert home.archive_bytes_added_total == 5000
    assert home.verification_runs_count == 1
    assert home.verification_failure_count == 1
    assert home.restore_samples_passed == 0
    assert home.restore_samples_failed == 0
    assert home.cleanup_runs_count == 1
    assert home.cleanup_bytes_reclaimed_total == 300

    assert media.backup_runs_count == 2
    assert media.backup_success_count == 1
    assert media.backup_failure_count == 1
    assert media.archive_bytes_added_total == 1000
    assert media.verification_runs_count == 2
    assert media.verification_failure_count == 1
    assert media.restore_samples_passed == 2
    assert media.restore_samples_failed == 1
    assert media.cleanup_runs_count == 2
    assert media.cleanup_bytes_reclaimed_total == 100

    assert unassigned.backup_definition is None
    assert unassigned.cleanup_runs_count == 1
    assert unassigned.cleanup_bytes_reclaimed_total == 0


def test_get_metrics_summary_supports_filters_and_pagination(
    tmp_path: Path,
    metrics_db_factory: Callable[[Path], None],
) -> None:
    """Summary must apply archive type, definition, and date filters."""
    db_path = tmp_path / "metrics.db"
    metrics_db_factory(db_path)
    _seed_reporting_metrics(db_path)

    first_page = get_metrics_summary(db_path, limit=1)
    incr = get_metrics_summary(db_path, archive_type="INCR")
    media = get_metrics_summary(db_path, backup_definition="media")
    one_day = get_metrics_summary(
        db_path,
        started_from="2026-02-01",
        started_to="2026-02-01",
    )
    empty = get_metrics_summary(
        db_path,
        started_from="2025-01-01",
        started_to="2025-01-02",
    )

    assert first_page.summary is not None
    assert first_page.summary.total_definitions == 3
    assert first_page.summary.returned_definitions == 1
    assert first_page.summary.truncated is True
    assert first_page.summary.next_offset == 1
    assert first_page.summary.by_definition[0].backup_definition == "home"

    assert incr.summary is not None
    assert incr.summary.backup_runs_count == 2
    assert incr.summary.backup_success_count == 1
    assert incr.summary.backup_warning_count == 1
    assert incr.summary.archive_bytes_added_total == 5000
    assert incr.summary.verification_runs_count == 1
    assert incr.summary.restore_samples_count == 1
    assert incr.summary.restore_samples_skipped == 1
    assert incr.summary.cleanup_runs_count == 1
    assert incr.summary.cleanup_bytes_reclaimed_total == 300
    assert [item.backup_definition for item in incr.summary.by_definition] == ["home"]

    assert media.summary is not None
    assert media.summary.backup_runs_count == 2
    assert media.summary.verification_runs_count == 2
    assert media.summary.restore_samples_count == 3
    assert media.summary.cleanup_runs_count == 2
    assert media.summary.cleanup_bytes_reclaimed_total == 100
    assert [item.backup_definition for item in media.summary.by_definition] == ["media"]

    assert one_day.summary is not None
    assert one_day.summary.backup_runs_count == 1
    assert one_day.summary.verification_runs_count == 1
    assert one_day.summary.restore_samples_count == 1
    assert one_day.summary.cleanup_runs_count == 1

    assert empty.summary is not None
    assert empty.summary.backup_runs_count == 0
    assert empty.summary.verification_failure_rate is None
    assert empty.summary.restore_failure_rate is None
    assert empty.summary.by_definition == []


def test_get_metrics_summary_reports_incompatible_when_table_is_missing(
    tmp_path: Path,
    metrics_db_factory: Callable[[Path], None],
) -> None:
    """Summary must be incompatible when a required cross-table source is absent."""
    db_path = tmp_path / "metrics.db"
    metrics_db_factory(db_path)
    with sqlite3.connect(db_path) as connection:
        connection.execute("DROP TABLE verification_runs")

    result = get_metrics_summary(db_path)

    assert result.database_status == "INCOMPATIBLE"
    assert result.summary is None


def test_get_metrics_timeline_groups_cross_table_metrics_by_day(
    tmp_path: Path,
    metrics_db_factory: Callable[[Path], None],
) -> None:
    """Day buckets must combine activity from all metric tables."""
    db_path = tmp_path / "metrics.db"
    metrics_db_factory(db_path)
    _seed_reporting_metrics(db_path)

    timeline = get_metrics_timeline(db_path, bucket="DAY", limit=10)

    assert timeline.database_status == "AVAILABLE"
    assert timeline.bucket == "DAY"
    assert timeline.total_count == 5
    assert timeline.returned_count == 5
    assert timeline.truncated is False
    assert [bucket.period_start for bucket in timeline.buckets] == [
        "2026-02-02",
        "2026-02-01",
        "2026-01-03",
        "2026-01-02",
        "2026-01-01",
    ]
    buckets = {bucket.period_start: bucket for bucket in timeline.buckets}

    feb_second = buckets["2026-02-02"]
    assert feb_second.backup_runs_count == 1
    assert feb_second.backup_success_count == 1
    assert feb_second.archive_bytes_added_total == 3000
    assert feb_second.backup_duration_secs_avg == pytest.approx(40.0)
    assert feb_second.verification_runs_count == 0

    feb_first = buckets["2026-02-01"]
    assert feb_first.backup_runs_count == 1
    assert feb_first.archive_bytes_added_total == 2000
    assert feb_first.verification_runs_count == 1
    assert feb_first.verification_failure_count == 1
    assert feb_first.restore_samples_skipped == 1
    assert feb_first.cleanup_runs_count == 1
    assert feb_first.cleanup_bytes_reclaimed_total == 300

    jan_third = buckets["2026-01-03"]
    assert jan_third.cleanup_runs_count == 1
    assert jan_third.cleanup_failure_count == 0
    assert jan_third.cleanup_bytes_reclaimed_total == 0

    jan_second = buckets["2026-01-02"]
    assert jan_second.backup_failure_count == 1
    assert jan_second.archive_bytes_added_total == 0
    assert jan_second.verification_runs_count == 1
    assert jan_second.verification_failure_count == 0
    assert jan_second.cleanup_failure_count == 1
    assert jan_second.cleanup_bytes_reclaimed_total == 0

    jan_first = buckets["2026-01-01"]
    assert jan_first.backup_success_count == 1
    assert jan_first.archive_bytes_added_total == 1000
    assert jan_first.restore_samples_passed == 2
    assert jan_first.restore_samples_failed == 1
    assert jan_first.cleanup_bytes_reclaimed_total == 100


def test_get_metrics_timeline_supports_week_month_filters_and_pagination(
    tmp_path: Path,
    metrics_db_factory: Callable[[Path], None],
) -> None:
    """Timeline must support week/month buckets, filters, and pagination."""
    db_path = tmp_path / "metrics.db"
    metrics_db_factory(db_path)
    _seed_reporting_metrics(db_path)

    week = get_metrics_timeline(db_path, bucket="WEEK", limit=10)
    month = get_metrics_timeline(db_path, bucket="MONTH", limit=10)
    page = get_metrics_timeline(db_path, bucket="DAY", limit=2)
    incr = get_metrics_timeline(db_path, archive_type="INCR", limit=10)
    one_day = get_metrics_timeline(
        db_path,
        started_from="2026-02-01",
        started_to="2026-02-01",
    )

    assert [bucket.period_start for bucket in week.buckets] == [
        "2026-02-02",
        "2026-01-26",
        "2025-12-29",
    ]
    assert [bucket.period_start for bucket in month.buckets] == [
        "2026-02-01",
        "2026-01-01",
    ]
    assert page.total_count == 5
    assert page.returned_count == 2
    assert page.truncated is True
    assert page.next_offset == 2
    assert [bucket.period_start for bucket in page.buckets] == [
        "2026-02-02",
        "2026-02-01",
    ]
    assert [bucket.period_start for bucket in incr.buckets] == [
        "2026-02-02",
        "2026-02-01",
    ]
    assert [bucket.period_start for bucket in one_day.buckets] == ["2026-02-01"]


def test_get_metrics_timeline_reports_incompatible_when_table_is_missing(
    tmp_path: Path,
    metrics_db_factory: Callable[[Path], None],
) -> None:
    """Timeline must return an incompatible empty page when a table is absent."""
    db_path = tmp_path / "metrics.db"
    metrics_db_factory(db_path)
    with sqlite3.connect(db_path) as connection:
        connection.execute("DROP TABLE cleanup_runs")

    timeline = get_metrics_timeline(db_path)

    assert timeline.database_status == "INCOMPATIBLE"
    assert timeline.buckets == []
    assert timeline.total_count == 0


def test_timeline_week_bucket_maps_sunday_and_monday_to_monday_start(
    tmp_path: Path,
    metrics_db_factory: Callable[[Path], None],
) -> None:
    """Sunday must map backward to Monday; Monday must map to that same Monday."""
    db_path = tmp_path / "metrics.db"
    metrics_db_factory(db_path)
    _insert_cleanup_run(
        db_path,
        run_id="cleanup-sunday",
        started_at="2026-02-01T23:59:59+00:00",
    )
    _insert_cleanup_run(
        db_path,
        run_id="cleanup-monday",
        started_at="2026-02-02T00:00:00+00:00",
    )

    timeline = get_metrics_timeline(db_path, bucket="WEEK", limit=10)

    assert timeline.database_status == "AVAILABLE"
    assert [bucket.period_start for bucket in timeline.buckets] == [
        "2026-02-02",
        "2026-01-26",
    ]
    assert [bucket.cleanup_runs_count for bucket in timeline.buckets] == [1, 1]
