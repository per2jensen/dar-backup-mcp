# SPDX-FileCopyrightText: 2027-2027 Per Jensen
# SPDX-License-Identifier: GPL-3.0-or-later

from pathlib import Path

import pytest

from dar_backup_mcp.archives import (
    ArchiveListingError,
    archive_slice_index,
    discover_archives,
    validate_archive_name,
)


def _write_slice(backup_dir: Path, name: str, slice_no: int, size: int = 100) -> None:
    """Create a real dar slice file with a deterministic size."""
    (backup_dir / f"{name}.{slice_no}.dar").write_bytes(b"x" * size)


def test_discover_archives_groups_slices_and_sorts_newest_first(tmp_path: Path) -> None:
    """Slices sharing a base name must be grouped and sorted by date descending."""
    backup_dir = tmp_path / "backups"
    backup_dir.mkdir()
    _write_slice(backup_dir, "media_FULL_2026-01-01", 1, 100)
    _write_slice(backup_dir, "media_FULL_2026-01-01", 2, 50)
    _write_slice(backup_dir, "media_DIFF_2026-01-02", 1, 200)
    _write_slice(backup_dir, "docs_INCR_2026-01-03", 1, 300)
    (backup_dir / "notes.txt").write_bytes(b"x" * 10)
    (backup_dir / "random.1.dar").write_bytes(b"x" * 10)

    listing = discover_archives(backup_dir)

    assert listing.total_count == 3
    assert [archive.name for archive in listing.archives] == [
        "docs_INCR_2026-01-03",
        "media_DIFF_2026-01-02",
        "media_FULL_2026-01-01",
    ]
    full = listing.archives[2]
    assert full.slice_count == 2
    assert full.total_size_bytes == 150
    assert full.complete is True


def test_discover_archives_skips_impossible_dates_and_slice_zero(
    tmp_path: Path,
) -> None:
    """Impossible calendar dates and zero-numbered slices must be ignored."""
    backup_dir = tmp_path / "backups"
    backup_dir.mkdir()
    _write_slice(backup_dir, "media_FULL_2026-01-02", 1)
    _write_slice(backup_dir, "media_FULL_2026-02-30", 1)
    _write_slice(backup_dir, "media_FULL_2026-01-01", 0)

    listing = discover_archives(backup_dir)

    assert listing.total_count == 1
    assert [archive.name for archive in listing.archives] == ["media_FULL_2026-01-02"]


def test_discover_archives_marks_gapped_slices_incomplete(tmp_path: Path) -> None:
    """An archive missing a middle slice must be reported as incomplete."""
    backup_dir = tmp_path / "backups"
    backup_dir.mkdir()
    _write_slice(backup_dir, "media_FULL_2026-01-01", 1, 100)
    _write_slice(backup_dir, "media_FULL_2026-01-01", 3, 100)

    listing = discover_archives(backup_dir)

    assert listing.total_count == 1
    assert listing.archives[0].slice_count == 2
    assert listing.archives[0].complete is False


def test_discover_archives_filters_by_backup_definition_and_type(
    tmp_path: Path,
) -> None:
    """Backup definition and backup type filters must restrict the returned archives."""
    backup_dir = tmp_path / "backups"
    backup_dir.mkdir()
    _write_slice(backup_dir, "media_FULL_2026-01-01", 1)
    _write_slice(backup_dir, "media_DIFF_2026-01-02", 1)
    _write_slice(backup_dir, "docs_FULL_2026-01-01", 1)

    media = discover_archives(backup_dir, backup_definition="media")
    docs_full = discover_archives(
        backup_dir, backup_definition="docs", backup_type="full"
    )

    assert media.total_count == 2
    assert {archive.backup_definition for archive in media.archives} == {"media"}
    assert docs_full.total_count == 1
    assert docs_full.archives[0].name == "docs_FULL_2026-01-01"


def test_discover_archives_paginates_and_reports_truncation(tmp_path: Path) -> None:
    """Pagination must return only the requested page and set truncation metadata."""
    backup_dir = tmp_path / "backups"
    backup_dir.mkdir()
    for day in range(1, 4):
        _write_slice(backup_dir, f"media_FULL_2026-01-0{day}", 1)

    first_page = discover_archives(backup_dir, limit=2)
    last_page = discover_archives(backup_dir, limit=2, offset=2)

    assert first_page.total_count == 3
    assert first_page.returned_count == 2
    assert first_page.truncated is True
    assert first_page.next_offset == 2
    assert last_page.returned_count == 1
    assert last_page.truncated is False
    assert last_page.next_offset is None


@pytest.mark.parametrize("limit", [0, 101, -1])
def test_discover_archives_rejects_invalid_limit(tmp_path: Path, limit: int) -> None:
    """An out-of-range limit must raise ValueError before any filesystem access."""
    backup_dir = tmp_path / "backups"
    backup_dir.mkdir()

    with pytest.raises(ValueError, match="limit"):
        discover_archives(backup_dir, limit=limit)


def test_discover_archives_rejects_negative_offset(tmp_path: Path) -> None:
    """A negative offset must raise ValueError before any filesystem access."""
    backup_dir = tmp_path / "backups"
    backup_dir.mkdir()

    with pytest.raises(ValueError, match="offset"):
        discover_archives(backup_dir, offset=-1)


@pytest.mark.parametrize(
    "backup_definition", ["", "   ", "/etc", "../media", "media/../x"]
)
def test_discover_archives_rejects_invalid_backup_definition(
    tmp_path: Path, backup_definition: str
) -> None:
    """Path-like or empty backup definition filters must be rejected."""
    backup_dir = tmp_path / "backups"
    backup_dir.mkdir()

    with pytest.raises(ValueError, match="backup_definition"):
        discover_archives(backup_dir, backup_definition=backup_definition)


def test_discover_archives_accepts_backup_definition_at_max_length(
    tmp_path: Path,
) -> None:
    """A backup definition of exactly 30 characters must be accepted."""
    backup_dir = tmp_path / "backups"
    backup_dir.mkdir()
    backup_definition = "d" * 30
    _write_slice(backup_dir, f"{backup_definition}_FULL_2026-01-01", 1)

    listing = discover_archives(backup_dir, backup_definition=backup_definition)

    assert listing.total_count == 1
    assert listing.archives[0].backup_definition == backup_definition


def test_discover_archives_rejects_backup_definition_over_max_length(
    tmp_path: Path,
) -> None:
    """A backup definition longer than 30 characters must be rejected."""
    backup_dir = tmp_path / "backups"
    backup_dir.mkdir()

    with pytest.raises(ValueError, match="backup_definition"):
        discover_archives(backup_dir, backup_definition="d" * 31)


def test_discover_archives_ignores_symlinked_slices(tmp_path: Path) -> None:
    """Symlinked archive slices must not be stat'd or included in results."""
    backup_dir = tmp_path / "backups"
    backup_dir.mkdir()
    outside = tmp_path / "outside.dar"
    outside.write_bytes(b"x" * 100)
    (backup_dir / "media_FULL_2026-01-01.1.dar").symlink_to(outside)

    listing = discover_archives(backup_dir)

    assert listing.total_count == 0


def test_discover_archives_does_not_double_count_duplicate_slices(
    tmp_path: Path,
) -> None:
    """Padded duplicate slice numbers must be counted once, not summed twice."""
    backup_dir = tmp_path / "backups"
    backup_dir.mkdir()
    _write_slice(backup_dir, "media_FULL_2026-01-01", 1, 100)
    (backup_dir / "media_FULL_2026-01-01.01.dar").write_bytes(b"x" * 100)

    listing = discover_archives(backup_dir)

    assert listing.total_count == 1
    assert listing.archives[0].slice_count == 1
    assert listing.archives[0].total_size_bytes == 100


def test_discover_archives_parses_backup_definition_containing_dot(
    tmp_path: Path,
) -> None:
    """A backup definition name containing a dot must still parse correctly."""
    backup_dir = tmp_path / "backups"
    backup_dir.mkdir()
    _write_slice(backup_dir, "home.2026_FULL_2026-01-01", 1)

    listing = discover_archives(backup_dir)

    assert listing.total_count == 1
    assert listing.archives[0].backup_definition == "home.2026"


def test_discover_archives_parses_definition_with_underscores_and_type_tokens(
    tmp_path: Path,
) -> None:
    """The final archive type/date suffix must be parsed after type-like name text."""
    backup_dir = tmp_path / "backups"
    backup_dir.mkdir()
    definition = "my_FULL_server_INCR_team"
    _write_slice(backup_dir, f"{definition}_FULL_2026-12-30", 1)

    listing = discover_archives(backup_dir, backup_definition=definition)

    assert listing.total_count == 1
    assert listing.archives[0].backup_definition == definition
    assert listing.archives[0].backup_type == "FULL"


def test_discover_archives_rejects_directory_entry_limit_exceeded(
    tmp_path: Path,
) -> None:
    """Exceeding the per-call directory entry limit must raise a clean error."""
    backup_dir = tmp_path / "backups"
    backup_dir.mkdir()
    _write_slice(backup_dir, "a_FULL_2026-01-01", 1)
    _write_slice(backup_dir, "b_FULL_2026-01-02", 1)

    with pytest.raises(ArchiveListingError, match="too many entries"):
        discover_archives(backup_dir, max_entries=1)


def test_discover_archives_does_not_expose_backup_dir(tmp_path: Path) -> None:
    """The listing result must not expose the absolute BACKUP_DIR path."""
    backup_dir = tmp_path / "backups"
    backup_dir.mkdir()
    _write_slice(backup_dir, "media_FULL_2026-01-01", 1)

    listing = discover_archives(backup_dir)

    assert "backup_dir" not in listing.model_dump()


def test_discover_archives_missing_backup_dir_raises_clean_error(
    tmp_path: Path,
) -> None:
    """A missing backup directory must raise a clean domain error."""
    with pytest.raises(ArchiveListingError, match="BACKUP_DIR does not exist"):
        discover_archives(tmp_path / "missing")


@pytest.mark.parametrize(
    "name",
    [
        "",
        "media-full-2026-01-01",
        "media_FULL_2026-02-30",
        "media_FULL_2026-01-01/evil",
        "a" * 256,
    ],
)
def test_validate_archive_name_rejects_invalid(name: str) -> None:
    """Malformed or impossible archive names must be rejected."""
    with pytest.raises(ValueError):
        validate_archive_name(name)


def test_validate_archive_name_accepts_valid() -> None:
    """A well-formed archive name with a real date must pass unchanged."""
    name = "media_FULL_2026-01-01"

    assert validate_archive_name(name) == name


def test_validate_archive_name_rejects_non_string() -> None:
    """A non-string archive name must be rejected with TypeError."""
    with pytest.raises(TypeError):
        validate_archive_name(123)  # type: ignore[arg-type]


def test_archive_slice_index_accepts_padded_slice() -> None:
    """Zero-padded slice numbers must be accepted and normalised."""
    assert (
        archive_slice_index(
            "media_FULL_2026-01-01.001.dar",
            "media_FULL_2026-01-01",
        )
        == 1
    )


def test_archive_slice_index_rejects_zero_wrong_base_and_non_slice() -> None:
    """Zero-numbered, wrong-base, and non-slice filenames must be rejected."""
    base = "media_FULL_2026-01-01"

    assert archive_slice_index(f"{base}.0.dar", base) is None
    assert archive_slice_index("other_FULL_2026-01-01.1.dar", base) is None
    assert archive_slice_index(f"{base}.txt", base) is None
