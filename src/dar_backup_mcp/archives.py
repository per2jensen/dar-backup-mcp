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

logger = logging.getLogger(__name__)

BackupType = Literal["FULL", "DIFF", "INCR"]

_SLICE_RE = re.compile(r"^(?P<base>.+)\.(?P<slice>\d+)\.dar$")
_ARCHIVE_RE = re.compile(
    r"^(?P<definition>.+)_(?P<backup_type>FULL|DIFF|INCR)_(?P<date>\d{4}-\d{2}-\d{2})$"
)
_BACKUP_TYPE_ORDER: dict[str, int] = {"FULL": 0, "DIFF": 1, "INCR": 2}


class ArchiveListingError(RuntimeError):
    """Raised when archives cannot be listed due to an invalid backup directory."""


class ArchiveSummary(BaseModel):
    """Metadata for one logical dar archive and its slice files."""

    name: str = Field(description="Archive base name without the slice suffix.")
    definition: str = Field(
        description="Backup definition parsed from the archive name."
    )
    backup_type: BackupType = Field(description="Archive type: FULL, DIFF, or INCR.")
    date: dt.date = Field(description="Backup date parsed from the archive name.")
    slice_count: int = Field(description="Number of .N.dar slice files found.")
    complete: bool = Field(
        description="True when slice numbers are contiguous starting from 1."
    )
    total_size_bytes: int = Field(description="Sum of the found slice file sizes.")


class ArchiveListing(BaseModel):
    """A bounded, paginated list of discovered archives."""

    backup_dir: str = Field(description="Directory that was scanned for archives.")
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
    definition: str
    backup_type: str
    date: dt.date
    slice_numbers: set[int] = field(default_factory=set)
    total_size_bytes: int = 0


def _validate_limit(limit: int) -> int:
    """Validate the page-size limit and return it unchanged."""
    if isinstance(limit, bool) or not isinstance(limit, int):
        raise TypeError("limit must be an integer")
    if not 1 <= limit <= 100:
        raise ValueError("limit must be between 1 and 100")
    return limit


def _validate_offset(offset: int) -> int:
    """Validate the page offset and return it unchanged."""
    if isinstance(offset, bool) or not isinstance(offset, int):
        raise TypeError("offset must be an integer")
    if offset < 0:
        raise ValueError("offset must be >= 0")
    return offset


def _validate_definition(definition: str | None) -> str | None:
    """Validate the optional definition filter as a plain, non-path value."""
    if definition is None:
        return None
    if not isinstance(definition, str):
        raise TypeError("definition must be a string")
    if not definition.strip():
        raise ValueError("definition must not be empty")
    if "\x00" in definition:
        raise ValueError("definition contains invalid characters")
    if "/" in definition or "\\" in definition:
        raise ValueError("definition must not contain path separators")
    if definition in (".", ".."):
        raise ValueError("definition must not be a path component")
    return definition


def _normalize_backup_type(backup_type: str | None) -> str | None:
    """Validate and normalize the optional backup type filter."""
    if backup_type is None:
        return None
    if not isinstance(backup_type, str):
        raise TypeError("backup_type must be a string")
    normalized = backup_type.upper()
    if normalized not in _BACKUP_TYPE_ORDER:
        raise ValueError("backup_type must be FULL, DIFF, or INCR")
    return normalized


def _coerce_backup_dir(backup_dir: str | os.PathLike[str]) -> Path:
    """Coerce a backup directory argument to an expanded Path."""
    if not isinstance(backup_dir, (str, os.PathLike)):
        raise TypeError("backup_dir must be a path")
    raw = os.fspath(backup_dir)
    if not str(raw).strip():
        raise ValueError("backup_dir must not be empty")
    return Path(os.path.expanduser(os.path.expandvars(str(raw))))


def _is_complete(slice_numbers: set[int]) -> bool:
    """Return True when slice numbers are contiguous starting from 1."""
    if not slice_numbers:
        return False
    return slice_numbers == set(range(1, max(slice_numbers) + 1))


def discover_archives(
    backup_dir: str | os.PathLike[str],
    *,
    definition: str | None = None,
    backup_type: str | None = None,
    limit: int = 20,
    offset: int = 0,
) -> ArchiveListing:
    """Discover dar archives in backup_dir, grouped by base archive name.

    Args:
        backup_dir: Directory containing dar archive slices.
        definition: Optional backup definition filter matched exactly.
        backup_type: Optional archive type filter (FULL, DIFF, or INCR).
        limit: Maximum number of archives to return; must be 1 through 100.
        offset: Number of sorted archives to skip; must be >= 0.

    Returns:
        A paginated ArchiveListing sorted by newest archive date first.

    Raises:
        ValueError: If limit, offset, definition, or backup_type is invalid.
        ArchiveListingError: If backup_dir is not an existing directory.
    """
    limit = _validate_limit(limit)
    offset = _validate_offset(offset)
    definition = _validate_definition(definition)
    backup_type = _normalize_backup_type(backup_type)
    directory = _coerce_backup_dir(backup_dir)

    if not directory.is_dir():
        raise ArchiveListingError("BACKUP_DIR does not exist or is not a directory")

    groups: dict[str, _ArchiveGroup] = {}
    try:
        scandir_entries = os.scandir(directory)
    except OSError as exc:
        logger.error("Unable to scan BACKUP_DIR %s: %s", directory, exc)
        raise ArchiveListingError("BACKUP_DIR could not be read") from exc

    with scandir_entries as entries:
        for entry in entries:
            if not entry.is_file(follow_symlinks=True):
                continue

            slice_match = _SLICE_RE.match(entry.name)
            if slice_match is None:
                continue

            base_name = slice_match.group("base")
            archive_match = _ARCHIVE_RE.match(base_name)
            if archive_match is None:
                continue

            parsed_definition = archive_match.group("definition")
            parsed_type = archive_match.group("backup_type")
            if definition is not None and parsed_definition != definition:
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
                size = entry.stat(follow_symlinks=True).st_size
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
                    definition=parsed_definition,
                    backup_type=parsed_type,
                    date=archive_date,
                )
                groups[base_name] = group
            group.slice_numbers.add(slice_number)
            group.total_size_bytes += size

    summaries = [
        ArchiveSummary(
            name=group.name,
            definition=group.definition,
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
            summary.definition,
            _BACKUP_TYPE_ORDER[summary.backup_type],
        )
    )

    total_count = len(summaries)
    page = summaries[offset : offset + limit]
    returned_count = len(page)
    has_more = offset + returned_count < total_count

    return ArchiveListing(
        backup_dir=str(directory),
        archives=page,
        total_count=total_count,
        returned_count=returned_count,
        limit=limit,
        offset=offset,
        next_offset=offset + returned_count if has_more else None,
        truncated=has_more,
    )
