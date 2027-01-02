# SPDX-FileCopyrightText: 2027-2027 Per Jensen
# SPDX-License-Identifier: GPL-3.0-or-later

import logging
import os
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest

import dar_backup_mcp.config as config_module
from dar_backup_mcp import __about__ as about
from dar_backup_mcp.config import DarBackupConfig, load_config
from dar_backup_mcp.environment import (
    ALLOW_DEFAULT_CONFIG_ENV_VAR,
    CONFIG_FILE_ENV_VAR,
    MAX_ARCHIVE_LISTING_CHARS_ENV_VAR,
    MAX_DEFINITION_CONTENT_BYTES_ENV_VAR,
    MAX_DIR_ENTRIES_ENV_VAR,
)
from dar_backup_mcp.server import (
    PACKAGE_LOGGER_NAME,
    _apply_startup_config,
    _build_arg_parser,
    _configure_logging,
    _log_startup,
    _resolve_max_archive_listing_chars,
    _resolve_max_definition_content_bytes,
    _resolve_max_dir_entries,
    main,
    mcp,
)
from dar_backup_mcp.validation import (
    DEFAULT_MAX_ARCHIVE_LISTING_CHARS,
    DEFAULT_MAX_DEFINITION_CONTENT_BYTES,
    DEFAULT_MAX_DIR_ENTRIES,
    MAX_ARCHIVE_LISTING_CHARS_UPPER_BOUND,
    MAX_DEFINITION_CONTENT_BYTES_UPPER_BOUND,
    MAX_DIR_ENTRIES_UPPER_BOUND,
)


@pytest.fixture(autouse=True)
def _isolate_effective_config_file() -> Iterator[None]:
    """Reset the process-wide config-file override between CLI tests."""
    original = config_module._effective_config_file
    original_allow = config_module._allow_default_config
    config_module._effective_config_file = None
    config_module._allow_default_config = False
    try:
        yield
    finally:
        config_module._effective_config_file = original
        config_module._allow_default_config = original_allow


@pytest.fixture(autouse=True)
def _isolate_package_logging() -> Iterator[None]:
    """Reset the package logger state between CLI tests."""
    package_logger = logging.getLogger(PACKAGE_LOGGER_NAME)
    original_handlers = list(package_logger.handlers)
    original_level = package_logger.level
    original_propagate = package_logger.propagate
    package_logger.handlers = []
    try:
        yield
    finally:
        package_logger.handlers = original_handlers
        package_logger.setLevel(original_level)
        package_logger.propagate = original_propagate


def test_main_rejects_non_numeric_port_env(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A non-numeric DAR_BACKUP_MCP_PORT must produce a clean CLI error."""
    monkeypatch.setattr(sys, "argv", ["dar-backup-mcp"])
    monkeypatch.setenv("DAR_BACKUP_MCP_PORT", "not-a-port")

    with pytest.raises(SystemExit) as exc_info:
        main()

    captured = capsys.readouterr()
    assert exc_info.value.code == 2
    assert captured.out == ""
    assert "--port must be an integer between 1 and 65535" in captured.err
    assert "Traceback" not in captured.err


def test_main_rejects_out_of_range_port_env(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """An out-of-range DAR_BACKUP_MCP_PORT must produce a clean CLI error."""
    monkeypatch.setattr(sys, "argv", ["dar-backup-mcp"])
    monkeypatch.setenv("DAR_BACKUP_MCP_PORT", "70000")

    with pytest.raises(SystemExit) as exc_info:
        main()

    captured = capsys.readouterr()
    assert exc_info.value.code == 2
    assert captured.out == ""
    assert "--port must be between 1 and 65535" in captured.err
    assert "Traceback" not in captured.err


def test_main_fails_fast_on_missing_config(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A missing config file must fail in main before the server starts."""
    config_file = tmp_path / "missing.conf"
    monkeypatch.setattr(
        sys,
        "argv",
        ["dar-backup-mcp", "--config-file", str(config_file)],
    )
    monkeypatch.delenv("DAR_BACKUP_MCP_PORT", raising=False)

    with pytest.raises(SystemExit) as exc_info:
        main()

    captured = capsys.readouterr()
    assert exc_info.value.code == 2
    assert captured.out == ""
    assert "dar-backup configuration is missing or unreadable" in captured.err
    assert "Traceback" not in captured.err


def test_apply_startup_config_propagates_without_mutating_environ(
    tmp_path: Path,
) -> None:
    """The CLI config path must persist for tool calls without touching os.environ."""
    config_file = tmp_path / "dar-backup.conf"
    config_file.write_text(f"[DIRECTORIES]\nBACKUP_DIR = {tmp_path}\n")
    parser = _build_arg_parser()
    args = parser.parse_args(["--config-file", str(config_file)])

    had_env = CONFIG_FILE_ENV_VAR in os.environ
    old_env = os.environ.get(CONFIG_FILE_ENV_VAR)
    os.environ.pop(CONFIG_FILE_ENV_VAR, None)
    try:
        _apply_startup_config(parser, args)
        assert CONFIG_FILE_ENV_VAR not in os.environ
        assert load_config().config_file == config_file
    finally:
        if had_env and old_env is not None:
            os.environ[CONFIG_FILE_ENV_VAR] = old_env


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("1", 1),
        ("42", 42),
        (str(MAX_DIR_ENTRIES_UPPER_BOUND), MAX_DIR_ENTRIES_UPPER_BOUND),
    ],
)
def test_resolve_max_dir_entries_reads_env_override(
    monkeypatch: pytest.MonkeyPatch,
    raw: str,
    expected: int,
) -> None:
    """A valid DAR_BACKUP_MCP_MAX_DIR_ENTRIES override must be honoured."""
    monkeypatch.setenv(MAX_DIR_ENTRIES_ENV_VAR, raw)

    assert _resolve_max_dir_entries() == expected


def test_resolve_max_dir_entries_defaults_when_unset(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An unset override must fall back to the shared default."""
    monkeypatch.delenv(MAX_DIR_ENTRIES_ENV_VAR, raising=False)

    assert _resolve_max_dir_entries() == DEFAULT_MAX_DIR_ENTRIES


@pytest.mark.parametrize(
    "raw, message",
    [
        ("abc", "must be an integer"),
        ("0", "must be between"),
        (str(MAX_DIR_ENTRIES_UPPER_BOUND + 1), "must be between"),
    ],
)
def test_resolve_max_dir_entries_rejects_invalid_env(
    monkeypatch: pytest.MonkeyPatch,
    raw: str,
    message: str,
) -> None:
    """Invalid override values must raise a clear ValueError."""
    monkeypatch.setenv(MAX_DIR_ENTRIES_ENV_VAR, raw)

    with pytest.raises(ValueError, match=message):
        _resolve_max_dir_entries()


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("1", 1),
        ("4096", 4096),
        (
            str(MAX_DEFINITION_CONTENT_BYTES_UPPER_BOUND),
            MAX_DEFINITION_CONTENT_BYTES_UPPER_BOUND,
        ),
    ],
)
def test_resolve_max_definition_content_bytes_reads_env_override(
    monkeypatch: pytest.MonkeyPatch,
    raw: str,
    expected: int,
) -> None:
    """A valid content-cap override must be honoured."""
    monkeypatch.setenv(MAX_DEFINITION_CONTENT_BYTES_ENV_VAR, raw)

    assert _resolve_max_definition_content_bytes() == expected


def test_resolve_max_definition_content_bytes_defaults_when_unset(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An unset content cap must fall back to the shared default."""
    monkeypatch.delenv(MAX_DEFINITION_CONTENT_BYTES_ENV_VAR, raising=False)

    assert (
        _resolve_max_definition_content_bytes() == DEFAULT_MAX_DEFINITION_CONTENT_BYTES
    )


@pytest.mark.parametrize(
    "raw, message",
    [
        ("abc", "must be an integer"),
        ("0", "must be between"),
        (str(MAX_DEFINITION_CONTENT_BYTES_UPPER_BOUND + 1), "must be between"),
    ],
)
def test_resolve_max_definition_content_bytes_rejects_invalid_env(
    monkeypatch: pytest.MonkeyPatch,
    raw: str,
    message: str,
) -> None:
    """Invalid content-cap values must raise a clear ValueError."""
    monkeypatch.setenv(MAX_DEFINITION_CONTENT_BYTES_ENV_VAR, raw)

    with pytest.raises(ValueError, match=message):
        _resolve_max_definition_content_bytes()


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("1", 1),
        ("16384", 16384),
        (
            str(MAX_ARCHIVE_LISTING_CHARS_UPPER_BOUND),
            MAX_ARCHIVE_LISTING_CHARS_UPPER_BOUND,
        ),
    ],
)
def test_resolve_max_archive_listing_chars_reads_env_override(
    monkeypatch: pytest.MonkeyPatch,
    raw: str,
    expected: int,
) -> None:
    """A valid archive-listing cap override must be honoured."""
    monkeypatch.setenv(MAX_ARCHIVE_LISTING_CHARS_ENV_VAR, raw)

    assert _resolve_max_archive_listing_chars() == expected


def test_resolve_max_archive_listing_chars_defaults_when_unset(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An unset archive-listing cap must fall back to the shared default."""
    monkeypatch.delenv(MAX_ARCHIVE_LISTING_CHARS_ENV_VAR, raising=False)

    assert _resolve_max_archive_listing_chars() == DEFAULT_MAX_ARCHIVE_LISTING_CHARS


@pytest.mark.parametrize(
    "raw, message",
    [
        ("abc", "must be an integer"),
        ("0", "must be between"),
        (str(MAX_ARCHIVE_LISTING_CHARS_UPPER_BOUND + 1), "must be between"),
    ],
)
def test_resolve_max_archive_listing_chars_rejects_invalid_env(
    monkeypatch: pytest.MonkeyPatch,
    raw: str,
    message: str,
) -> None:
    """Invalid archive-listing cap values must raise a clear ValueError."""
    monkeypatch.setenv(MAX_ARCHIVE_LISTING_CHARS_ENV_VAR, raw)

    with pytest.raises(ValueError, match=message):
        _resolve_max_archive_listing_chars()


def test_server_version_comes_from_about_module() -> None:
    """The MCP server must advertise the version stored in __about__.py."""
    assert mcp.version == about.__version__


def test_arg_parser_verbose_disabled_by_default() -> None:
    """--verbose must default to False."""
    parser = _build_arg_parser()

    assert parser.parse_args([]).verbose is False


def test_arg_parser_verbose_enabled_with_flag() -> None:
    """--verbose must be enabled when the flag is supplied."""
    parser = _build_arg_parser()

    assert parser.parse_args(["--verbose"]).verbose is True


def test_arg_parser_allow_default_config_defaults_false_and_flag_enables() -> None:
    """--allow-default-config must default to False and enable with the flag."""
    parser = _build_arg_parser()

    assert parser.parse_args([]).allow_default_config is False
    assert parser.parse_args(["--allow-default-config"]).allow_default_config is True


def test_apply_startup_config_allows_default_config(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """--allow-default-config must let startup load the default path."""
    default_config = tmp_path / ".config" / "dar-backup" / "dar-backup.conf"
    default_config.parent.mkdir(parents=True)
    default_config.write_text(f"[DIRECTORIES]\nBACKUP_DIR = {tmp_path}\n")
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv(CONFIG_FILE_ENV_VAR, raising=False)
    monkeypatch.delenv(ALLOW_DEFAULT_CONFIG_ENV_VAR, raising=False)
    parser = _build_arg_parser()
    args = parser.parse_args(["--allow-default-config"])

    config = _apply_startup_config(parser, args)

    assert config.config_file == default_config


def _make_config(tmp_path: Path) -> DarBackupConfig:
    """Build a resolved config for startup-logging tests."""
    return DarBackupConfig(
        config_file=tmp_path / "dar-backup.conf",
        backup_dir=tmp_path / "backups",
        backup_d_dir=tmp_path / "backup.d",
    )


def test_log_startup_always_logs_config_file(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """The config file must be logged even without --verbose."""
    config = _make_config(tmp_path)

    with caplog.at_level(logging.INFO):
        _log_startup(config, "127.0.0.1", 8000, verbose=False)

    assert f"Config file: {config.config_file}" in caplog.text


def test_log_startup_omits_settings_block_without_verbose(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Without --verbose the detailed startup settings block is not logged."""
    config = _make_config(tmp_path)

    with caplog.at_level(logging.INFO):
        _log_startup(config, "127.0.0.1", 8000, verbose=False)

    assert "Startup Settings" not in caplog.text
    assert "BACKUP_DIR" not in caplog.text


def test_log_startup_includes_settings_block_with_verbose(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """With --verbose the startup settings block is logged."""
    config = _make_config(tmp_path)

    with caplog.at_level(logging.INFO):
        _log_startup(config, "127.0.0.1", 8000, verbose=True)

    assert "Startup Settings" in caplog.text
    assert f"BACKUP_DIR:     {config.backup_dir}" in caplog.text
    assert f"Config file:    {config.config_file}" in caplog.text


def test_log_startup_includes_metrics_setting_with_verbose(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Verbose startup logging must show whether metrics are configured."""
    metrics_db_path = tmp_path / "dar-backup-metrics.db"
    config = DarBackupConfig(
        config_file=tmp_path / "dar-backup.conf",
        backup_dir=tmp_path / "backups",
        backup_d_dir=tmp_path / "backup.d",
        metrics_db_path=metrics_db_path,
    )

    with caplog.at_level(logging.INFO):
        _log_startup(config, "127.0.0.1", 8000, verbose=True)

    assert f"METRICS_DB_PATH: {metrics_db_path}" in caplog.text


def test_configure_logging_verbose_attaches_handler_and_stops_propagation() -> None:
    """--verbose must attach a DEBUG handler and stop root propagation."""
    _configure_logging(True)
    package_logger = logging.getLogger(PACKAGE_LOGGER_NAME)

    assert package_logger.propagate is False
    assert package_logger.level == logging.DEBUG
    assert len(package_logger.handlers) == 1
    assert package_logger.handlers[0].level == logging.DEBUG


def test_configure_logging_non_verbose_clears_handler_and_restores_propagation() -> (
    None
):
    """Non-verbose mode must remove the appender and restore root propagation."""
    _configure_logging(True)
    _configure_logging(False)
    package_logger = logging.getLogger(PACKAGE_LOGGER_NAME)

    assert package_logger.propagate is True
    assert package_logger.handlers == []
