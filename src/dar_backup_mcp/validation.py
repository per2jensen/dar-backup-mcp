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

DEFAULT_LIST_LIMIT = 20
MAX_LIST_LIMIT = 100
DEFAULT_MAX_DIR_ENTRIES = 100_000
MAX_DIR_ENTRIES_UPPER_BOUND = 10_000_000
DEFAULT_MAX_DEFINITION_CONTENT_BYTES = 2_048
MAX_DEFINITION_CONTENT_BYTES_UPPER_BOUND = 65_536
DEFAULT_MAX_ARCHIVE_LISTING_CHARS = 32_768
MAX_ARCHIVE_LISTING_CHARS_UPPER_BOUND = 65_536
MAX_ARCHIVE_FILTER_LENGTH = 200


def validate_limit(limit: int) -> int:
    """Validate a list-page size limit and return it unchanged.

    Args:
        limit: Requested maximum number of entries.

    Returns:
        The validated limit.

    Raises:
        TypeError: If limit is not an integer.
        ValueError: If limit is outside the supported range.
    """
    if isinstance(limit, bool) or not isinstance(limit, int):
        raise TypeError("limit must be an integer")
    if not 1 <= limit <= MAX_LIST_LIMIT:
        raise ValueError(f"limit must be between 1 and {MAX_LIST_LIMIT}")
    return limit


def validate_offset(offset: int) -> int:
    """Validate a list-page offset and return it unchanged.

    Args:
        offset: Number of entries to skip.

    Returns:
        The validated offset.

    Raises:
        TypeError: If offset is not an integer.
        ValueError: If offset is negative.
    """
    if isinstance(offset, bool) or not isinstance(offset, int):
        raise TypeError("offset must be an integer")
    if offset < 0:
        raise ValueError("offset must be >= 0")
    return offset


def validate_max_entries(max_entries: int) -> int:
    """Validate a directory-entry scan cap and return it unchanged.

    Args:
        max_entries: Maximum number of directory entries to inspect.

    Returns:
        The validated entry limit.

    Raises:
        TypeError: If max_entries is not an integer.
        ValueError: If max_entries is outside the supported range.
    """
    if isinstance(max_entries, bool) or not isinstance(max_entries, int):
        raise TypeError("max_entries must be an integer")
    if not 1 <= max_entries <= MAX_DIR_ENTRIES_UPPER_BOUND:
        raise ValueError(
            f"max_entries must be between 1 and {MAX_DIR_ENTRIES_UPPER_BOUND}"
        )
    return max_entries
