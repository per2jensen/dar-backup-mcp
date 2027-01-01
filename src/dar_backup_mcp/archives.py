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

from __future__ import annotations

import datetime as dt
import logging
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

from dar_backup_mcp.validation import (
    DEFAULT_LIST_LIMIT,
    DEFAULT_MAX_DIR_ENTRIES,
    validate_limit,
    validate_max_entries,
    validate_offset,
)

logger = logging.getLogger(__name__)

BackupType = Literal["FULL", "DIFF", "INCR"]

_SLICE_RE = re.compile(r"^(?P<base>.+)\.(?P<slice>\d+)\.dar$")
_ARCHIVE_RE = re.compile(
    r"^(?P<backup_definition>.+)_(?P<backup_type>FULL|DIFF|INCR)_(?P<date>\d{4}-\d{2}-\d{2})$"
)
_BACKUP_TYPE_ORDER: dict[BackupType, int] = {"FULL": 0, "DIFF": 1, "INCR": 2}
MAX_BACKUP_DEFINITION_LENGTH = 30
MAX_ARCHIVE_NAME_LENGTH = 255


class ArchiveListingError(RuntimeError):
    """Raised when archives cannot be listed due to an invalid backup directory."""


class ArchiveSummary(BaseModel):
    """Metadata for one logical dar archive and its slice files."""

    name: str = Field(description="Archive base name without the slice suffix.")
    backup_definition: str = Field(
        description="Backup definition parsed from the archive name."
    )
    backup_type: BackupType = Field(description="Archive type: FULL, DIFF, or INCR.")
    date: dt.date = Field(description="Backup date parsed from the archive name.")
    slice_count: int = Field(description="Number of .N.dar slice files found.")
    complete: bool = Field(
        description=(
            "True when observed slice numbers are contiguous from 1 to the "
            "highest observed slice; a missing final slice cannot be detected "
            "without catalog data."
        )
    )
    total_size_bytes: int = Field(description="Sum of the found slice file sizes.")


class ArchiveListing(BaseModel):
    """A bounded, paginated list of discovered archives."""

    archives: list[ArchiveSummary] = Field(description="Archives in the current page.")
    total_count: int = Field(description="Total number of matching archives.")
    returned_count: int = Field(description="Number of archives in this page.")
    limit: int = Field(description="Maximum page size requested.")
    offset: int = Field(description="Number of archives skipped before this page.")
    next_offset: int | None = Field(
        description="Offset to request for the next page, or None when complete."
    )
    truncated: bool = Field(
        description="True when more matching archives exist beyond this page."
    )


@dataclass
class _ArchiveGroup:
    """Accumulator for slice metadata while scanning a backup directory."""

    name: str
    backup_definition: str
    backup_type: BackupType
    date: dt.date
    slice_numbers: set[int] = field(default_factory=set)
    total_size_bytes: int = 0


def _validate_backup_definition(backup_definition: str | None) -> str | None:
    """Validate the optional backup definition filter as a plain, non-path value."""
    if backup_definition is None:
        return None
    if not isinstance(backup_definition, str):
        raise TypeError("backup_definition must be a string")
    if not backup_definition.strip():
        raise ValueError("backup_definition must not be empty")
    if len(backup_definition) > MAX_BACKUP_DEFINITION_LENGTH:
        raise ValueError(
            f"backup_definition must be at most {MAX_BACKUP_DEFINITION_LENGTH} characters"
        )
    if "\x00" in backup_definition:
        raise ValueError("backup_definition contains invalid characters")
    if "/" in backup_definition or "\\" in backup_definition:
        raise ValueError("backup_definition must not contain path separators")
    if backup_definition in (".", ".."):
        raise ValueError("backup_definition must not be a path component")
    return backup_definition


def _parse_backup_type(backup_type: str) -> BackupType:
    """Validate and convert a backup type to its normalized literal value.

    Args:
        backup_type: Backup type text to validate.

    Returns:
        The normalized backup type literal.

    Raises:
        TypeError: If backup_type is not a string.
        ValueError: If backup_type is not FULL, DIFF, or INCR.
    """
    if not isinstance(backup_type, str):
        raise TypeError("backup_type must be a string")
    normalized = backup_type.upper()
    if normalized == "FULL":
        return "FULL"
    if normalized == "DIFF":
        return "DIFF"
    if normalized == "INCR":
        return "INCR"
    raise ValueError("backup_type must be FULL, DIFF, or INCR")


def _normalize_backup_type(backup_type: str | None) -> BackupType | None:
    """Validate and normalize the optional backup type filter."""
    if backup_type is None:
        return None
    return _parse_backup_type(backup_type)


def validate_archive_filters(
    backup_definition: str | None,
    backup_type: str | None,
) -> tuple[str | None, BackupType | None]:
    """Validate and normalize archive list filters before filesystem I/O.

    Args:
        backup_definition: Optional backup definition filter.
        backup_type: Optional FULL, DIFF, or INCR filter.

    Returns:
        The validated backup definition and normalized backup type.

    Raises:
        TypeError: If either filter has an invalid runtime type.
        ValueError: If either filter has an invalid value.
    """
    return (
        _validate_backup_definition(backup_definition),
        _normalize_backup_type(backup_type),
    )


def validate_archive_name(name: str) -> str:
    """Validate an archive base name against the discovery naming rules.

    Args:
        name: Archive base name without the slice suffix.

    Returns:
        The validated name unchanged.

    Raises:
        TypeError: If name is not a string.
        ValueError: If name is empty, too long, malformed, or contains an
            impossible calendar date.
    """
    if not isinstance(name, str):
        raise TypeError("name must be a string")
    if not name:
        raise ValueError("name must not be empty")
    if len(name) > MAX_ARCHIVE_NAME_LENGTH:
        raise ValueError(f"name must be at most {MAX_ARCHIVE_NAME_LENGTH} characters")
    match = _ARCHIVE_RE.match(name)
    if match is None:
        raise ValueError("name must match <definition>_<FULL|DIFF|INCR>_<YYYY-MM-DD>")
    try:
        dt.datetime.strptime(match.group("date"), "%Y-%m-%d")
    except ValueError as exc:
        raise ValueError("name contains an invalid date") from exc
    return name


def archive_slice_index(filename: str, base_name: str) -> int | None:
    """Return the 1-based slice index when filename is a slice of base_name.

    Args:
        filename: Filesystem entry name to inspect.
        base_name: Archive base name the slice must belong to.

    Returns:
        The positive slice index, or None when filename is not a valid slice
        of base_name.
    """
    match = _SLICE_RE.match(filename)
    if match is None:
        return None
    if match.group("base") != base_name:
        return None
    index = int(match.group("slice"))
    return index if index >= 1 else None


def _coerce_backup_dir(backup_dir: str | os.PathLike[str]) -> Path:
    """Coerce a backup directory argument to an expanded Path."""
    if not isinstance(backup_dir, (str, os.PathLike)):
        raise TypeError("backup_dir must be a path")
    raw = os.fspath(backup_dir)
    if not str(raw).strip():
        raise ValueError("backup_dir must not be empty")
    return Path(os.path.expanduser(os.path.expandvars(str(raw))))


def _is_complete(slice_numbers: set[int]) -> bool:
    """Return True when observed slices are contiguous from 1 to the maximum."""
    if not slice_numbers:
        return False
    return slice_numbers == set(range(1, max(slice_numbers) + 1))


def discover_archives(
    backup_dir: str | os.PathLike[str],
    *,
    backup_definition: str | None = None,
    backup_type: str | None = None,
    limit: int = DEFAULT_LIST_LIMIT,
    offset: int = 0,
    max_entries: int = DEFAULT_MAX_DIR_ENTRIES,
) -> ArchiveListing:
    """Discover dar archives in backup_dir, grouped by base archive name.

    Args:
        backup_dir: Directory containing dar archive slices.
        backup_definition: Optional backup definition filter matched exactly.
        backup_type: Optional archive type filter (FULL, DIFF, or INCR).
        limit: Maximum number of archives to return; must be 1 through 100.
        offset: Number of sorted archives to skip; must be >= 0.
        max_entries: Maximum number of filesystem entries to scan; must be
            1 through 10000000.

    Returns:
        A paginated ArchiveListing sorted by newest archive date first.

    Raises:
        ValueError: If limit, offset, backup_definition, backup_type, or max_entries
            is invalid.
        ArchiveListingError: If backup_dir is not an existing directory or the
            directory entry limit is exceeded.
    """
    limit = validate_limit(limit)
    offset = validate_offset(offset)
    backup_definition, backup_type = validate_archive_filters(
        backup_definition,
        backup_type,
    )
    max_entries = validate_max_entries(max_entries)
    directory = _coerce_backup_dir(backup_dir)

    if not directory.is_dir():
        logger.warning("BACKUP_DIR is not a directory: %s", directory)
        raise ArchiveListingError("BACKUP_DIR does not exist or is not a directory")

    groups: dict[str, _ArchiveGroup] = {}
    try:
        scandir_entries = os.scandir(directory)
    except OSError as exc:
        logger.error("Unable to scan BACKUP_DIR %s: %s", directory, exc)
        raise ArchiveListingError("BACKUP_DIR could not be read") from exc

    scanned_entries = 0
    with scandir_entries as entries:
        for entry in entries:
            scanned_entries += 1
            if scanned_entries > max_entries:
                logger.warning(
                    "BACKUP_DIR %s exceeded the %d entry scan cap",
                    directory,
                    max_entries,
                )
                raise ArchiveListingError(
                    "BACKUP_DIR contains too many entries to list safely"
                )

            if not entry.is_file(follow_symlinks=False):
                continue

            slice_match = _SLICE_RE.match(entry.name)
            if slice_match is None:
                continue

            base_name = slice_match.group("base")
            archive_match = _ARCHIVE_RE.match(base_name)
            if archive_match is None:
                continue

            parsed_backup_definition = archive_match.group("backup_definition")
            parsed_type = _parse_backup_type(archive_match.group("backup_type"))
            if (
                backup_definition is not None
                and parsed_backup_definition != backup_definition
            ):
                continue
            if backup_type is not None and parsed_type != backup_type:
                continue

            try:
                archive_date = dt.datetime.strptime(
                    archive_match.group("date"), "%Y-%m-%d"
                ).date()
            except ValueError:
                logger.warning(
                    "Skipping archive slice with invalid date in name: %s", entry.name
                )
                continue

            slice_number = int(slice_match.group("slice"))
            if slice_number < 1:
                logger.warning(
                    "Skipping archive slice with invalid number: %s", entry.name
                )
                continue

            try:
                size = entry.stat(follow_symlinks=False).st_size
            except OSError as exc:
                logger.warning(
                    "Skipping archive slice %s: could not read size: %s",
                    entry.name,
                    exc,
                )
                continue

            group = groups.get(base_name)
            if group is None:
                group = _ArchiveGroup(
                    name=base_name,
                    backup_definition=parsed_backup_definition,
                    backup_type=parsed_type,
                    date=archive_date,
                )
                groups[base_name] = group
            if slice_number in group.slice_numbers:
                logger.warning(
                    "Ignoring duplicate slice number %s for archive %s: %s",
                    slice_number,
                    base_name,
                    entry.name,
                )
                continue
            group.slice_numbers.add(slice_number)
            group.total_size_bytes += size

    summaries = [
        ArchiveSummary(
            name=group.name,
            backup_definition=group.backup_definition,
            backup_type=group.backup_type,
            date=group.date,
            slice_count=len(group.slice_numbers),
            complete=_is_complete(group.slice_numbers),
            total_size_bytes=group.total_size_bytes,
        )
        for group in groups.values()
    ]
    summaries.sort(
        key=lambda summary: (
            -summary.date.toordinal(),
            summary.backup_definition,
            _BACKUP_TYPE_ORDER[summary.backup_type],
        )
    )

    total_count = len(summaries)
    page = summaries[offset : offset + limit]
    returned_count = len(page)
    has_more = offset + returned_count < total_count

    return ArchiveListing(
        archives=page,
        total_count=total_count,
        returned_count=returned_count,
        limit=limit,
        offset=offset,
        next_offset=offset + returned_count if has_more else None,
        truncated=has_more,
    )
