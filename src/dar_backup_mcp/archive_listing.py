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

"""Stream and filter the ``dar -l`` listing of one archive."""

from __future__ import annotations

import glob
import logging
import os
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

from pydantic import BaseModel, Field

from dar_backup_mcp.archives import archive_slice_index, validate_archive_name
from dar_backup_mcp.environment import build_child_environment
from dar_backup_mcp.validation import (
    MAX_ARCHIVE_FILTER_LENGTH,
    MAX_ARCHIVE_LISTING_CHARS_UPPER_BOUND,
)

logger = logging.getLogger(__name__)

DAR_LISTING_TIMEOUT_SECONDS = 60.0
_SEPARATOR_LINE_CHARS = frozenset("-+| ")


class ArchiveNotFoundError(RuntimeError):
    """Raised when an archive cannot be served to a client."""


class ArchiveListingFailedError(RuntimeError):
    """Raised when dar cannot produce a listing or times out."""


class ArchiveContentsListing(BaseModel):
    """A bounded, optionally filtered dar archive listing."""

    name: str = Field(description="Archive base name without the slice suffix.")
    filter: str | None = Field(description="Literal filter applied, if any.")
    content: str = Field(
        description="dar -l output with the column header retained and the "
        "literal filter applied to the entry lines."
    )
    line_count: int = Field(description="Number of lines returned.")
    returned_chars: int = Field(
        description="Characters returned after filtering, not encoded bytes."
    )
    truncated: bool = Field(
        description="True when the listing exceeded the configured character cap."
    )


def _is_separator_line(line: str) -> bool:
    """Return True when line is a dar -l column separator.

    Args:
        line: One output line from dar -l.

    Returns:
        True when the line is non-empty and contains only separator
        characters.
    """
    stripped = line.strip("\r\n")
    return bool(stripped) and set(stripped) <= _SEPARATOR_LINE_CHARS


def list_archive_contents(
    backup_dir: str | os.PathLike[str],
    name: str,
    *,
    max_listing_chars: int,
    filter_text: str | None = None,
) -> ArchiveContentsListing:
    """Run ``dar -l`` on one archive and return a bounded, filtered listing.

    The archive must be one that :func:`dar_backup_mcp.archives.discover_archives`
    would expose. The ``dar`` output is streamed line by line, filtered with a
    literal substring match, and capped at a line boundary.

    Args:
        backup_dir: The configured BACKUP_DIR containing archive slices.
        name: Archive base name as returned by list_archives.
        max_listing_chars: Maximum characters to return, cut at a line boundary.
        filter_text: Optional literal substring to require in each line.

    Returns:
        The archive name, filter, filtered content, and truncation metadata.

    Raises:
        TypeError: If name or filter_text is not a string, or max_listing_chars
            is not an integer.
        ValueError: If name is malformed, filter_text is too long, or
            max_listing_chars is out of range.
        ArchiveNotFoundError: If the archive has no valid slice inside
            backup_dir.
        ArchiveListingFailedError: If dar is unavailable, fails, or times out.
    """
    name = validate_archive_name(name)
    if isinstance(max_listing_chars, bool) or not isinstance(max_listing_chars, int):
        raise TypeError("max_listing_chars must be an integer")
    if not 1 <= max_listing_chars <= MAX_ARCHIVE_LISTING_CHARS_UPPER_BOUND:
        raise ValueError(
            f"max_listing_chars must be between 1 and "
            f"{MAX_ARCHIVE_LISTING_CHARS_UPPER_BOUND}"
        )
    if filter_text is not None:
        if not isinstance(filter_text, str):
            raise TypeError("filter must be a string")
        if len(filter_text) > MAX_ARCHIVE_FILTER_LENGTH:
            raise ValueError(
                f"filter must be at most {MAX_ARCHIVE_FILTER_LENGTH} characters"
            )

    base = Path(os.path.expanduser(os.path.expandvars(os.fspath(backup_dir)))).resolve()
    slice_candidate: Path | None = None
    for candidate in base.glob(f"{glob.escape(name)}.*.dar"):
        if candidate.is_symlink():
            logger.warning("Rejecting symlink archive slice %s", candidate)
            continue
        if not candidate.is_file():
            continue
        if archive_slice_index(candidate.name, name) is None:
            continue
        slice_candidate = candidate
        break

    if slice_candidate is None:
        logger.warning("Archive %r has no valid slice inside %s", name, base)
        raise ArchiveNotFoundError("archive not found")

    dar = shutil.which("dar")
    if dar is None:
        logger.error("dar executable not found on PATH")
        raise ArchiveListingFailedError("archive listing tool is unavailable")

    child_env = build_child_environment()
    child_env["LC_ALL"] = "C"

    with tempfile.TemporaryFile() as stderr_file:
        proc = subprocess.Popen(
            [dar, "-l", str(base / name), "-Q"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=stderr_file,
            text=True,
            env=child_env,
        )

        lines: list[str] = []
        returned_chars = 0
        truncated = False
        deadline = time.monotonic() + DAR_LISTING_TIMEOUT_SECONDS
        separator_seen = False
        try:
            assert proc.stdout is not None
            for line in proc.stdout:
                if time.monotonic() > deadline:
                    logger.warning("Timed out listing archive %r", name)
                    proc.terminate()
                    raise ArchiveListingFailedError("archive listing timed out")
                if returned_chars + len(line) > max_listing_chars:
                    truncated = True
                    proc.terminate()
                    break
                if not separator_seen:
                    lines.append(line)
                    returned_chars += len(line)
                    if _is_separator_line(line):
                        separator_seen = True
                    continue
                if filter_text is not None and filter_text not in line:
                    continue
                lines.append(line)
                returned_chars += len(line)
        finally:
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
            stderr_file.seek(0)
            stderr = stderr_file.read().decode("utf-8", errors="replace")

        if not truncated and proc.returncode != 0:
            logger.error("dar -l failed for archive %r: %s", name, stderr.strip())
            raise ArchiveListingFailedError("archive listing failed")

    return ArchiveContentsListing(
        name=name,
        filter=filter_text,
        content="".join(lines),
        line_count=len(lines),
        returned_chars=returned_chars,
        truncated=truncated,
    )
