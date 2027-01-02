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

from dar_backup_mcp.environment import (
    ALLOW_DEFAULT_CONFIG_ENV_VAR,
    CONFIG_FILE_ENV_VAR,
    AppEnvironment,
)

logger = logging.getLogger(__name__)

DEFAULT_CONFIG_FILE = "~/.config/dar-backup/dar-backup.conf"

_effective_config_file: Path | None = None
_allow_default_config: bool = False


class ConfigError(RuntimeError):
    """Raised when the dar-backup configuration cannot be loaded or is incomplete."""


@dataclass(frozen=True, slots=True)
class DarBackupConfig:
    """Resolved dar-backup settings required by dar-backup-mcp."""

    config_file: Path
    backup_dir: Path
    backup_d_dir: Path | None
    metrics_db_path: Path | None = None


def _resolve_config_path(config_file: str | os.PathLike[str] | None) -> Path:
    """Return the config path from the argument, process setting, env, or default.

    Args:
        config_file: Explicit config path, or None to use the process setting,
            DAR_BACKUP_MCP_CONFIG_FILE, and default in that order.

    Returns:
        Expanded config file path.

    Raises:
        ConfigError: If the resolved path is empty.
    """
    raw = os.fspath(config_file) if config_file is not None else ""
    if not raw:
        if _effective_config_file is not None:
            return _effective_config_file
        app_env = AppEnvironment.from_environ()
        raw = app_env.config_file or ""
        if not raw:
            if not _allow_default_config and not _is_truthy(
                app_env.allow_default_config
            ):
                raise ConfigError(
                    "no configuration file specified; pass --config-file, set "
                    f"{CONFIG_FILE_ENV_VAR}, or opt in to the default with "
                    f"--allow-default-config or {ALLOW_DEFAULT_CONFIG_ENV_VAR}=1"
                )
            raw = DEFAULT_CONFIG_FILE
    if not raw.strip():
        raise ConfigError("Configuration file path must not be empty")
    expanded = os.path.expanduser(os.path.expandvars(raw))
    return Path(expanded)


def _is_truthy(value: str) -> bool:
    """Return True for common truthy environment-variable values.

    Args:
        value: Raw environment-variable string.

    Returns:
        True when the value is one of ``1``, ``true``, or ``yes``
        (case-insensitive).
    """
    return value.strip().lower() in ("1", "true", "yes")


def set_effective_config_file(config_file: str | os.PathLike[str]) -> None:
    """Record the config file selected on the CLI for the process lifetime.

    The value is held in process state instead of being written back into
    ``os.environ``, so later ``load_config()`` calls inside tool handlers see
    the CLI selection without sharing or mutating the process environment.

    Args:
        config_file: Config file path selected by ``--config-file``.

    Raises:
        ValueError: If config_file is empty.
        RuntimeError: If an effective config file is already set.
    """
    global _effective_config_file

    raw = os.fspath(config_file)
    if not str(raw).strip():
        raise ValueError("Configuration file path must not be empty")
    if _effective_config_file is not None:
        raise RuntimeError("Effective config file is already set")
    _effective_config_file = Path(os.path.expanduser(os.path.expandvars(str(raw))))


def set_allow_default_config(allowed: bool = True) -> None:
    """Record whether resolution may fall back to the default config path.

    Args:
        allowed: When True, permit the default config path when no explicit
            path or environment variable is configured.
    """
    global _allow_default_config

    _allow_default_config = bool(allowed)


def _expand_path(raw: str | None) -> str | None:
    """Expand tilde and environment variables in a configured path."""
    if raw is None:
        return None
    return os.path.expanduser(os.path.expandvars(raw))


def load_config(config_file: str | os.PathLike[str] | None = None) -> DarBackupConfig:
    """Load and validate the dar-backup configuration file.

    Args:
        config_file: Optional explicit path to dar-backup.conf. Falls back to
            the process-wide CLI setting, DAR_BACKUP_MCP_CONFIG_FILE, and then
            the dar-backup default in that order.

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
        metrics_db_raw = (
            parser.get("MISC", "METRICS_DB_PATH", fallback=None)
            if parser.has_section("MISC")
            else None
        )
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
    expanded_metrics_db = (
        _expand_path(metrics_db_raw)
        if metrics_db_raw and metrics_db_raw.strip()
        else None
    )
    metrics_db_path = Path(expanded_metrics_db) if expanded_metrics_db else None
    return DarBackupConfig(
        config_file=path,
        backup_dir=Path(backup_dir),
        backup_d_dir=Path(backup_d_dir) if backup_d_dir else None,
        metrics_db_path=metrics_db_path,
    )
