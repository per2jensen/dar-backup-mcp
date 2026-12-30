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

import logging
import os
from pathlib import Path

from pydantic import BaseModel, Field

from dar_backup_mcp.validation import (
    DEFAULT_LIST_LIMIT,
    DEFAULT_MAX_DIR_ENTRIES,
    validate_limit,
    validate_max_entries,
    validate_offset,
)

logger = logging.getLogger(__name__)


class BackupDefinitionsListingError(RuntimeError):
    """Raised when backup definitions cannot be listed safely."""


class BackupDefinitionsListing(BaseModel):
    """A bounded, paginated list of configured backup definitions."""

    backup_definitions: list[str] = Field(
        description="Configured backup definition names in the current page."
    )
    total_count: int = Field(description="Total number of matching definitions.")
    returned_count: int = Field(description="Number of definitions in this page.")
    limit: int = Field(description="Maximum page size requested.")
    offset: int = Field(description="Number of definitions skipped before this page.")
    next_offset: int | None = Field(
        description="Offset to request for the next page, or None when complete."
    )
    truncated: bool = Field(
        description="True when more definitions exist beyond this page."
    )


def _is_ignored_definition_name(name: str) -> bool:
    """Return True for hidden or common editor backup/swap filenames.

    Args:
        name: Directory entry basename.

    Returns:
        True when the entry should not be exposed as a backup definition.
    """
    return name.startswith(".") or name.endswith("~") or name.lower().endswith(".swp")


def validate_backup_definitions_page(limit: int, offset: int) -> tuple[int, int]:
    """Validate pagination inputs before performing filesystem I/O.

    Args:
        limit: Requested maximum number of backup definitions.
        offset: Number of backup definitions to skip.

    Returns:
        The validated limit and offset.

    Raises:
        TypeError: If limit or offset is not an integer.
        ValueError: If limit or offset is outside its supported range.
    """
    return validate_limit(limit), validate_offset(offset)


def list_backup_definition_names(
    backup_d_dir: str | os.PathLike[str] | None,
    *,
    max_entries: int = DEFAULT_MAX_DIR_ENTRIES,
) -> list[str]:
    """Return sorted backup definition filenames from BACKUP.D_DIR.

    Args:
        backup_d_dir: The configured backup definition directory, or None when
            no BACKUP.D_DIR was present in the config.
        max_entries: Maximum number of directory entries to inspect.

    Returns:
        Sorted filenames of regular, non-hidden, non-swap files in
        backup_d_dir. Returns an empty list when the directory is unset,
        missing, or unreadable.

    Raises:
        TypeError: If max_entries is not an integer.
        ValueError: If max_entries is outside the supported range.
        BackupDefinitionsListingError: If backup_d_dir contains more entries
            than max_entries.
    """
    max_entries = validate_max_entries(max_entries)
    if backup_d_dir is None:
        return []

    directory = Path(os.path.expanduser(os.path.expandvars(os.fspath(backup_d_dir))))
    if not directory.is_dir():
        logger.warning(
            "BACKUP.D_DIR does not exist or is not a directory: %s", directory
        )
        return []

    names: list[str] = []
    try:
        with os.scandir(directory) as entries:
            scanned_entries = 0
            for entry in entries:
                scanned_entries += 1
                if scanned_entries > max_entries:
                    raise BackupDefinitionsListingError(
                        "BACKUP.D_DIR contains too many entries to list safely"
                    )

                if _is_ignored_definition_name(entry.name):
                    continue

                try:
                    is_regular_file = entry.is_file(follow_symlinks=False)
                except OSError as exc:
                    logger.warning(
                        "Skipping BACKUP.D_DIR entry %s: could not inspect file type: %s",
                        entry.name,
                        exc,
                    )
                    continue

                if is_regular_file:
                    names.append(entry.name)
    except OSError as exc:
        logger.warning("BACKUP.D_DIR could not be read: %s: %s", directory, exc)
        return []

    return sorted(names)


def build_backup_definitions_listing(
    backup_definitions: list[str],
    *,
    limit: int = DEFAULT_LIST_LIMIT,
    offset: int = 0,
) -> BackupDefinitionsListing:
    """Build a bounded page from sorted backup definition names.

    Args:
        backup_definitions: Sorted backup definition names to paginate.
        limit: Maximum number of names to return; must be 1 through 100.
        offset: Number of names to skip; must be >= 0.

    Returns:
        A paginated BackupDefinitionsListing with truncation metadata.

    Raises:
        TypeError: If limit or offset is not an integer.
        ValueError: If limit or offset is outside its supported range.
    """
    limit, offset = validate_backup_definitions_page(limit, offset)
    total_count = len(backup_definitions)
    page = backup_definitions[offset : offset + limit]
    returned_count = len(page)
    has_more = offset + returned_count < total_count

    return BackupDefinitionsListing(
        backup_definitions=page,
        total_count=total_count,
        returned_count=returned_count,
        limit=limit,
        offset=offset,
        next_offset=offset + returned_count if has_more else None,
        truncated=has_more,
    )
