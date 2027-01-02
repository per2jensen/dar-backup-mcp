# SPDX-FileCopyrightText: 2027-2027 Per Jensen
# SPDX-License-Identifier: GPL-3.0-or-later

import os
from collections.abc import Iterator
from pathlib import Path

import pytest

import dar_backup_mcp.config as config_module
from dar_backup_mcp.config import (
    ConfigError,
    load_config,
    set_allow_default_config,
    set_effective_config_file,
)
from dar_backup_mcp.environment import ALLOW_DEFAULT_CONFIG_ENV_VAR, CONFIG_FILE_ENV_VAR


@pytest.fixture(autouse=True)
def _isolate_allow_default_config() -> Iterator[None]:
    """Reset the process-wide default-config flag between tests."""
    original = config_module._allow_default_config
    config_module._allow_default_config = False
    try:
        yield
    finally:
        config_module._allow_default_config = original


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


def test_load_config_uses_effective_config_file_setting(tmp_path: Path) -> None:
    """A CLI-selected config file must be used by later no-arg load_config calls."""
    backup_dir = tmp_path / "backups"
    config_file = tmp_path / "dar-backup.conf"
    config_file.write_text(f"[DIRECTORIES]\nBACKUP_DIR = {backup_dir}\n")

    original = config_module._effective_config_file
    config_module._effective_config_file = None
    try:
        set_effective_config_file(config_file)
        config = load_config()
    finally:
        config_module._effective_config_file = original

    assert config.config_file == config_file
    assert config.backup_dir == backup_dir


def test_load_config_explicit_arg_beats_setting_and_env(tmp_path: Path) -> None:
    """An explicit config argument must win over the process setting and env."""
    explicit = tmp_path / "explicit.conf"
    setting = tmp_path / "setting.conf"
    env_file = tmp_path / "env.conf"
    for config_file in (explicit, setting, env_file):
        config_file.write_text(f"[DIRECTORIES]\nBACKUP_DIR = {tmp_path}\n")

    had_env = CONFIG_FILE_ENV_VAR in os.environ
    old_env = os.environ.get(CONFIG_FILE_ENV_VAR)
    os.environ[CONFIG_FILE_ENV_VAR] = str(env_file)
    original = config_module._effective_config_file
    config_module._effective_config_file = None
    try:
        set_effective_config_file(setting)
        config = load_config(explicit)
    finally:
        config_module._effective_config_file = original
        if had_env and old_env is not None:
            os.environ[CONFIG_FILE_ENV_VAR] = old_env
        else:
            os.environ.pop(CONFIG_FILE_ENV_VAR, None)

    assert config.config_file == explicit


def test_load_config_setting_beats_env_var(tmp_path: Path) -> None:
    """The process-wide CLI setting must beat the environment variable."""
    setting = tmp_path / "setting.conf"
    env_file = tmp_path / "env.conf"
    for config_file in (setting, env_file):
        config_file.write_text(f"[DIRECTORIES]\nBACKUP_DIR = {tmp_path}\n")

    had_env = CONFIG_FILE_ENV_VAR in os.environ
    old_env = os.environ.get(CONFIG_FILE_ENV_VAR)
    os.environ[CONFIG_FILE_ENV_VAR] = str(env_file)
    original = config_module._effective_config_file
    config_module._effective_config_file = None
    try:
        set_effective_config_file(setting)
        config = load_config()
    finally:
        config_module._effective_config_file = original
        if had_env and old_env is not None:
            os.environ[CONFIG_FILE_ENV_VAR] = old_env
        else:
            os.environ.pop(CONFIG_FILE_ENV_VAR, None)

    assert config.config_file == setting


def test_load_config_env_var_beats_default(tmp_path: Path) -> None:
    """The DAR_BACKUP_MCP_CONFIG_FILE variable must beat the default path."""
    env_file = tmp_path / "env.conf"
    env_file.write_text(f"[DIRECTORIES]\nBACKUP_DIR = {tmp_path}\n")

    had_env = CONFIG_FILE_ENV_VAR in os.environ
    old_env = os.environ.get(CONFIG_FILE_ENV_VAR)
    os.environ[CONFIG_FILE_ENV_VAR] = str(env_file)
    original = config_module._effective_config_file
    config_module._effective_config_file = None
    try:
        config = load_config()
    finally:
        config_module._effective_config_file = original
        if had_env and old_env is not None:
            os.environ[CONFIG_FILE_ENV_VAR] = old_env
        else:
            os.environ.pop(CONFIG_FILE_ENV_VAR, None)

    assert config.config_file == env_file


def test_load_config_requires_opt_in_for_default(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """No config path and no opt-in must fail fast with an actionable error."""
    monkeypatch.delenv(CONFIG_FILE_ENV_VAR, raising=False)
    monkeypatch.delenv(ALLOW_DEFAULT_CONFIG_ENV_VAR, raising=False)
    original = config_module._effective_config_file
    config_module._effective_config_file = None
    try:
        with pytest.raises(ConfigError, match="no configuration file specified"):
            load_config()
    finally:
        config_module._effective_config_file = original


def test_load_config_uses_default_when_env_opt_in(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """An env opt-in must allow resolution of the default config path."""
    default_config = tmp_path / ".config" / "dar-backup" / "dar-backup.conf"
    default_config.parent.mkdir(parents=True)
    default_config.write_text(f"[DIRECTORIES]\nBACKUP_DIR = {tmp_path}\n")
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv(ALLOW_DEFAULT_CONFIG_ENV_VAR, "1")
    monkeypatch.delenv(CONFIG_FILE_ENV_VAR, raising=False)
    original = config_module._effective_config_file
    config_module._effective_config_file = None
    try:
        config = load_config()
    finally:
        config_module._effective_config_file = original

    assert config.config_file == default_config


def test_load_config_uses_default_when_process_flag_set(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """A process-level opt-in must allow resolution of the default path."""
    default_config = tmp_path / ".config" / "dar-backup" / "dar-backup.conf"
    default_config.parent.mkdir(parents=True)
    default_config.write_text(f"[DIRECTORIES]\nBACKUP_DIR = {tmp_path}\n")
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv(CONFIG_FILE_ENV_VAR, raising=False)
    monkeypatch.delenv(ALLOW_DEFAULT_CONFIG_ENV_VAR, raising=False)
    original = config_module._effective_config_file
    config_module._effective_config_file = None
    try:
        set_allow_default_config(True)
        config = load_config()
    finally:
        config_module._effective_config_file = original

    assert config.config_file == default_config


def test_set_effective_config_file_does_not_mutate_os_environ(tmp_path: Path) -> None:
    """Recording a CLI config path must not write to the process environment."""
    had_env = CONFIG_FILE_ENV_VAR in os.environ
    old_env = os.environ.get(CONFIG_FILE_ENV_VAR)
    os.environ.pop(CONFIG_FILE_ENV_VAR, None)
    original = config_module._effective_config_file
    config_module._effective_config_file = None
    try:
        set_effective_config_file(tmp_path / "dar-backup.conf")
        assert CONFIG_FILE_ENV_VAR not in os.environ
    finally:
        if had_env and old_env is not None:
            os.environ[CONFIG_FILE_ENV_VAR] = old_env
        config_module._effective_config_file = original


def test_set_effective_config_file_rejects_second_call(tmp_path: Path) -> None:
    """Setting the process-wide config file twice must fail fast."""
    original = config_module._effective_config_file
    config_module._effective_config_file = None
    try:
        set_effective_config_file(tmp_path / "one.conf")
        with pytest.raises(RuntimeError, match="already set"):
            set_effective_config_file(tmp_path / "two.conf")
    finally:
        config_module._effective_config_file = original


def test_load_config_reads_and_expands_metrics_db_path(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """A configured metrics database path must expand environment variables."""
    metrics_dir = tmp_path / "metrics home"
    config_file = tmp_path / "dar-backup.conf"
    config_file.write_text(
        f"[DIRECTORIES]\nBACKUP_DIR = {tmp_path}\n"
        "[MISC]\n"
        "METRICS_DB_PATH = $DAR_BACKUP_TEST_METRICS_DIR/metrics.db\n"
    )
    monkeypatch.setenv("DAR_BACKUP_TEST_METRICS_DIR", str(metrics_dir))

    config = load_config(config_file)

    assert config.metrics_db_path == metrics_dir / "metrics.db"


def test_load_config_defaults_metrics_db_path_to_none(tmp_path: Path) -> None:
    """A config without metrics settings must leave metrics disabled."""
    config_file = tmp_path / "dar-backup.conf"
    config_file.write_text(f"[DIRECTORIES]\nBACKUP_DIR = {tmp_path}\n")

    config = load_config(config_file)

    assert config.metrics_db_path is None


def test_load_config_empty_metrics_db_path_disables_metrics(
    tmp_path: Path,
) -> None:
    """An empty optional metrics setting must behave as disabled."""
    config_file = tmp_path / "dar-backup.conf"
    config_file.write_text(
        f"[DIRECTORIES]\nBACKUP_DIR = {tmp_path}\n[MISC]\nMETRICS_DB_PATH =\n"
    )

    config = load_config(config_file)

    assert config.metrics_db_path is None
