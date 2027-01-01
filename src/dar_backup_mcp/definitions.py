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
import stat
from pathlib import Path

from pydantic import BaseModel, Field

from dar_backup_mcp.archives import MAX_BACKUP_DEFINITION_LENGTH
from dar_backup_mcp.validation import (
    DEFAULT_LIST_LIMIT,
    DEFAULT_MAX_DIR_ENTRIES,
    MAX_DEFINITION_CONTENT_BYTES_UPPER_BOUND,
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


class BackupDefinitionNotFoundError(RuntimeError):
    """Raised when a backup definition cannot be served to a client."""


class BackupDefinitionTooLargeError(RuntimeError):
    """Raised when a backup definition exceeds the configured content cap."""


class BackupDefinitionReadError(RuntimeError):
    """Raised when a backup definition cannot be decoded or read safely."""


class BackupDefinitionContents(BaseModel):
    """The readable contents of one backup definition."""

    name: str = Field(description="Backup definition name.")
    size_bytes: int = Field(description="File size in bytes.")
    content: str = Field(description="UTF-8 decoded file contents.")
    truncated: bool = Field(
        description="Always False; oversized files are rejected rather than truncated."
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
                    logger.warning(
                        "BACKUP.D_DIR %s exceeded the %d entry scan cap",
                        directory,
                        max_entries,
                    )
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
                    if len(entry.name) > MAX_BACKUP_DEFINITION_LENGTH:
                        logger.debug(
                            "Skipping BACKUP.D_DIR entry %s longer than %d characters",
                            entry.name,
                            MAX_BACKUP_DEFINITION_LENGTH,
                        )
                        continue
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


def validate_backup_definition_name(name: str) -> str:
    """Validate a backup definition name before any filesystem access.

    Args:
        name: Requested backup definition name.

    Returns:
        The validated name unchanged.

    Raises:
        TypeError: If name is not a string.
        ValueError: If name is empty, too long, contains NUL or path
            separators, or is a path component.
    """
    if not isinstance(name, str):
        raise TypeError("backup_definition must be a string")
    if not name:
        raise ValueError("backup_definition must not be empty")
    if len(name) > MAX_BACKUP_DEFINITION_LENGTH:
        raise ValueError(
            f"backup_definition must be at most {MAX_BACKUP_DEFINITION_LENGTH} characters"
        )
    if "\x00" in name:
        raise ValueError("backup_definition contains invalid characters")
    if "/" in name or "\\" in name:
        raise ValueError("backup_definition must not contain path separators")
    if name in (".", ".."):
        raise ValueError("backup_definition must not be a path component")
    return name


def read_backup_definition_contents(
    backup_d_dir: str | os.PathLike[str] | None,
    name: str,
    *,
    max_content_bytes: int,
) -> BackupDefinitionContents:
    """Return the contents of one listed backup definition.

    Only names returned by :func:`list_backup_definition_names` for the
    configured directory are eligible. The candidate is resolved strictly
    inside the directory and must be a regular, non-symlink file.

    Args:
        backup_d_dir: The configured backup definition directory, or None when
            no BACKUP.D_DIR was present in the config.
        name: Backup definition name to read.
        max_content_bytes: Maximum file size in bytes to serve.

    Returns:
        The validated name, byte size, and UTF-8 decoded contents.

    Raises:
        TypeError: If name is not a string or max_content_bytes is not an
            integer.
        ValueError: If name is invalid or max_content_bytes is out of range.
        BackupDefinitionNotFoundError: If the name is not listable or is not a
            regular file inside the configured directory.
        BackupDefinitionTooLargeError: If the file exceeds max_content_bytes.
        BackupDefinitionReadError: If the file cannot be decoded as UTF-8.
    """
    name = validate_backup_definition_name(name)
    if isinstance(max_content_bytes, bool) or not isinstance(max_content_bytes, int):
        raise TypeError("max_content_bytes must be an integer")
    if not 1 <= max_content_bytes <= MAX_DEFINITION_CONTENT_BYTES_UPPER_BOUND:
        raise ValueError(
            f"max_content_bytes must be between 1 and "
            f"{MAX_DEFINITION_CONTENT_BYTES_UPPER_BOUND}"
        )

    if backup_d_dir is None:
        logger.warning(
            "Backup definition %r requested but BACKUP.D_DIR is not configured",
            name,
        )
        raise BackupDefinitionNotFoundError("backup definition not found")
    if name not in set(list_backup_definition_names(backup_d_dir)):
        logger.warning(
            "Backup definition %r was not returned by list_backup_definition_names",
            name,
        )
        raise BackupDefinitionNotFoundError("backup definition not found")

    base = Path(
        os.path.expanduser(os.path.expandvars(os.fspath(backup_d_dir)))
    ).resolve()
    candidate = base / name
    if candidate.is_symlink():
        logger.warning("Rejecting symlink backup definition %s", candidate)
        raise BackupDefinitionNotFoundError("backup definition not found")
    resolved = candidate.resolve()
    if base not in resolved.parents:
        logger.warning(
            "Backup definition %s resolved to %s outside %s",
            name,
            resolved,
            base,
        )
        raise BackupDefinitionNotFoundError("backup definition not found")
    if not resolved.is_file():
        logger.warning("Rejecting non-regular backup definition %s", resolved)
        raise BackupDefinitionNotFoundError("backup definition not found")

    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(resolved, flags)
    except OSError as exc:
        logger.warning("Unable to open backup definition %s: %s", name, exc)
        raise BackupDefinitionNotFoundError("backup definition not found") from exc
    try:
        file_stat = os.fstat(fd)
        if not stat.S_ISREG(file_stat.st_mode):
            logger.warning(
                "Rejecting non-regular file descriptor for backup definition %s",
                name,
            )
            raise BackupDefinitionNotFoundError("backup definition not found")
        if file_stat.st_size > max_content_bytes:
            logger.warning(
                "Backup definition %s is %d bytes, exceeding cap of %d bytes",
                name,
                file_stat.st_size,
                max_content_bytes,
            )
            raise BackupDefinitionTooLargeError(
                "backup definition exceeds the content size limit"
            )
        data = os.read(fd, max_content_bytes + 1)
    finally:
        os.close(fd)

    if len(data) > max_content_bytes:
        logger.warning(
            "Backup definition %s grew beyond the %d byte cap while reading",
            name,
            max_content_bytes,
        )
        raise BackupDefinitionTooLargeError(
            "backup definition exceeds the content size limit"
        )
    try:
        content = data.decode("utf-8")
    except UnicodeDecodeError as exc:
        logger.warning("Backup definition %s is not valid UTF-8: %s", name, exc)
        raise BackupDefinitionReadError(
            "backup definition content is not valid UTF-8"
        ) from exc

    return BackupDefinitionContents(
        name=name,
        size_bytes=len(data),
        content=content,
        truncated=False,
    )
