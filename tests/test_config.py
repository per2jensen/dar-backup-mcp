# SPDX-FileCopyrightText: 2027-2027 Per Jensen
# SPDX-License-Identifier: GPL-3.0-or-later

from pathlib import Path

import pytest

from dar_backup_mcp.config import ConfigError, load_config


def test_load_config_reads_backup_directories(tmp_path: Path) -> None:
    """A valid config must yield the expanded BACKUP_DIR and BACKUP.D_DIR."""
    backup_dir = tmp_path / "backups"
    backup_d_dir = tmp_path / "backup.d"
    config_file = tmp_path / "dar-backup.conf"
    config_file.write_text(
        f"[DIRECTORIES]\nBACKUP_DIR = {backup_dir}\nBACKUP.D_DIR = {backup_d_dir}\n"
    )

    config = load_config(config_file)

    assert config.backup_dir == backup_dir
    assert config.backup_d_dir == backup_d_dir


def test_load_config_missing_file_raises_clean_error(tmp_path: Path) -> None:
    """A missing config file must raise a clean ConfigError."""
    with pytest.raises(ConfigError, match="missing or unreadable"):
        load_config(tmp_path / "missing.conf")


def test_load_config_missing_directories_section_raises(tmp_path: Path) -> None:
    """A config without the DIRECTORIES section must raise a clean ConfigError."""
    config_file = tmp_path / "dar-backup.conf"
    config_file.write_text("[MISC]\nLOGFILE_LOCATION=/tmp/dar.log\n")

    with pytest.raises(ConfigError, match="DIRECTORIES"):
        load_config(config_file)


def test_load_config_empty_backup_dir_raises(tmp_path: Path) -> None:
    """An empty BACKUP_DIR must be rejected before any filesystem scan."""
    config_file = tmp_path / "dar-backup.conf"
    config_file.write_text("[DIRECTORIES]\nBACKUP_DIR =\n")

    with pytest.raises(ConfigError, match="empty BACKUP_DIR"):
        load_config(config_file)


def test_load_config_path_with_percent_does_not_interpolate(tmp_path: Path) -> None:
    """A percent sign in a configured path must be treated literally."""
    backup_dir = tmp_path / "backup_100%_dir"
    config_file = tmp_path / "dar-backup.conf"
    config_file.write_text(f"[DIRECTORIES]\nBACKUP_DIR = {backup_dir}\n")

    config = load_config(config_file)

    assert config.backup_dir == backup_dir
