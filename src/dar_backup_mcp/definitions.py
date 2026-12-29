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

logger = logging.getLogger(__name__)


def list_backup_definition_names(
    backup_d_dir: str | os.PathLike[str] | None,
) -> list[str]:
    """Return sorted backup definition filenames from BACKUP.D_DIR.

    Args:
        backup_d_dir: The configured backup definition directory, or None when
            no BACKUP.D_DIR was present in the config.

    Returns:
        Sorted filenames of regular files in backup_d_dir. Returns an empty
        list when the directory is unset, missing, or unreadable.
    """
    if backup_d_dir is None:
        return []

    directory = Path(os.path.expanduser(os.path.expandvars(os.fspath(backup_d_dir))))
    if not directory.is_dir():
        logger.warning(
            "BACKUP.D_DIR does not exist or is not a directory: %s", directory
        )
        return []

    try:
        entries = list(directory.iterdir())
    except OSError as exc:
        logger.warning("BACKUP.D_DIR could not be read: %s: %s", directory, exc)
        return []

    return sorted(entry.name for entry in entries if entry.is_file())
