# SPDX-FileCopyrightText: 2027-2027 Per Jensen
# SPDX-License-Identifier: GPL-3.0-or-later

import sys
from pathlib import Path

import pytest

from dar_backup_mcp.server import main


def test_main_rejects_non_numeric_port_env(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A non-numeric DAR_BACKUP_MCP_PORT must produce a clean CLI error."""
    monkeypatch.setattr(sys, "argv", ["dar-backup-mcp"])
    monkeypatch.setenv("DAR_BACKUP_MCP_PORT", "not-a-port")

    with pytest.raises(SystemExit) as exc_info:
        main()

    assert exc_info.value.code == 2


def test_main_rejects_out_of_range_port_env(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An out-of-range DAR_BACKUP_MCP_PORT must produce a clean CLI error."""
    monkeypatch.setattr(sys, "argv", ["dar-backup-mcp"])
    monkeypatch.setenv("DAR_BACKUP_MCP_PORT", "70000")

    with pytest.raises(SystemExit) as exc_info:
        main()

    assert exc_info.value.code == 2


def test_main_fails_fast_on_missing_config(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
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

    assert exc_info.value.code == 2
