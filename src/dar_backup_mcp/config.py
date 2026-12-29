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

import configparser
import logging
import os
from dataclasses import dataclass
from pathlib import Path

logger = logging.getLogger(__name__)

DEFAULT_CONFIG_FILE = "~/.config/dar-backup/dar-backup.conf"
CONFIG_FILE_ENV_VAR = "DAR_BACKUP_MCP_CONFIG_FILE"


class ConfigError(RuntimeError):
    """Raised when the dar-backup configuration cannot be loaded or is incomplete."""


@dataclass(frozen=True, slots=True)
class DarBackupConfig:
    """Resolved dar-backup settings required by dar-backup-mcp."""

    config_file: Path
    backup_dir: Path
    backup_d_dir: Path | None


def _resolve_config_path(config_file: str | os.PathLike[str] | None) -> Path:
    """Return the config path from the argument, environment, or default.

    Args:
        config_file: Explicit config path, or None to use the environment
            variable and default in that order.

    Returns:
        Expanded config file path.

    Raises:
        ConfigError: If the resolved path is empty.
    """
    raw = os.fspath(config_file) if config_file is not None else ""
    if not raw:
        raw = os.environ.get(CONFIG_FILE_ENV_VAR, "")
    if not raw:
        raw = DEFAULT_CONFIG_FILE
    if not raw.strip():
        raise ConfigError("Configuration file path must not be empty")
    expanded = os.path.expanduser(os.path.expandvars(raw))
    return Path(expanded)


def _expand_path(raw: str | None) -> str | None:
    """Expand tilde and environment variables in a configured path."""
    if raw is None:
        return None
    return os.path.expanduser(os.path.expandvars(raw))


def load_config(config_file: str | os.PathLike[str] | None = None) -> DarBackupConfig:
    """Load and validate the dar-backup configuration file.

    Args:
        config_file: Optional explicit path to dar-backup.conf. Falls back to
            DAR_BACKUP_MCP_CONFIG_FILE and then the dar-backup default.

    Returns:
        A resolved DarBackupConfig with the directories needed by MCP tools.

    Raises:
        ConfigError: If the config is missing, unreadable, or lacks the
            required DIRECTORIES settings.
    """
    path = _resolve_config_path(config_file)
    parser = configparser.RawConfigParser(inline_comment_prefixes=("#",))
    try:
        with path.open("r", encoding="utf-8") as handle:
            parser.read_file(handle)
    except (OSError, configparser.Error) as exc:
        logger.error("Unable to read dar-backup config %s: %s", path, exc)
        raise ConfigError("dar-backup configuration is missing or unreadable") from exc

    try:
        backup_dir_raw = parser.get("DIRECTORIES", "BACKUP_DIR")
        backup_d_dir_raw = parser.get("DIRECTORIES", "BACKUP.D_DIR", fallback=None)
    except configparser.Error as exc:
        logger.error(
            "dar-backup config %s is missing the required DIRECTORIES section: %s",
            path,
            exc,
        )
        raise ConfigError(
            "dar-backup configuration is missing the required DIRECTORIES settings"
        ) from exc

    backup_dir = _expand_path(backup_dir_raw)
    if not backup_dir or not backup_dir.strip():
        raise ConfigError("dar-backup configuration has an empty BACKUP_DIR")

    backup_d_dir = _expand_path(backup_d_dir_raw) if backup_d_dir_raw else None
    return DarBackupConfig(
        config_file=path,
        backup_dir=Path(backup_dir),
        backup_d_dir=Path(backup_d_dir) if backup_d_dir else None,
    )
