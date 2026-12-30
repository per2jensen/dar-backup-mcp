# SPDX-FileCopyrightText: 2027-2027 Per Jensen
# SPDX-License-Identifier: GPL-3.0-or-later

import pytest

from dar_backup_mcp.validation import (
    MAX_DIR_ENTRIES_UPPER_BOUND,
    MAX_LIST_LIMIT,
    validate_limit,
    validate_max_entries,
    validate_offset,
)


@pytest.mark.parametrize("limit", [1, MAX_LIST_LIMIT])
def test_validate_limit_accepts_supported_bounds(limit: int) -> None:
    """The shared list limit must accept both documented boundary values."""
    assert validate_limit(limit) == limit


@pytest.mark.parametrize("limit", [0, MAX_LIST_LIMIT + 1, -1])
def test_validate_limit_rejects_out_of_range_values(limit: int) -> None:
    """The shared list limit must reject values outside 1 through 100."""
    with pytest.raises(ValueError, match="limit"):
        validate_limit(limit)


@pytest.mark.parametrize("limit", [True, 1.5, "20"])
def test_validate_limit_rejects_non_integer_values(limit: object) -> None:
    """The shared list limit must reject booleans and non-integer values."""
    with pytest.raises(TypeError, match="limit"):
        validate_limit(limit)  # type: ignore[arg-type]


def test_validate_offset_accepts_zero_and_rejects_negative() -> None:
    """The shared offset validator must allow zero and reject negative values."""
    assert validate_offset(0) == 0

    with pytest.raises(ValueError, match="offset"):
        validate_offset(-1)


@pytest.mark.parametrize("max_entries", [1, MAX_DIR_ENTRIES_UPPER_BOUND])
def test_validate_max_entries_accepts_supported_bounds(max_entries: int) -> None:
    """The shared directory cap must accept its documented boundaries."""
    assert validate_max_entries(max_entries) == max_entries


@pytest.mark.parametrize("max_entries", [0, MAX_DIR_ENTRIES_UPPER_BOUND + 1])
def test_validate_max_entries_rejects_out_of_range_values(
    max_entries: int,
) -> None:
    """The shared directory cap must reject values outside its supported range."""
    with pytest.raises(ValueError, match="max_entries"):
        validate_max_entries(max_entries)
