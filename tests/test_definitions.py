# SPDX-FileCopyrightText: 2027-2027 Per Jensen
# SPDX-License-Identifier: GPL-3.0-or-later

import json
from pathlib import Path

import pytest
from mcp_types import InputRequiredResult

from dar_backup_mcp.definitions import list_backup_definition_names
from dar_backup_mcp.server import mcp


def test_list_backup_definition_names_returns_sorted_files(tmp_path: Path) -> None:
    """Regular files in BACKUP.D_DIR must be returned sorted by name."""
    backup_d_dir = tmp_path / "backup.d"
    backup_d_dir.mkdir()
    (backup_d_dir / "media-files").write_text("")
    (backup_d_dir / "documents").write_text("")
    (backup_d_dir / "subdir").mkdir()

    names = list_backup_definition_names(backup_d_dir)

    assert names == ["documents", "media-files"]


def test_list_backup_definition_names_handles_missing_directory(tmp_path: Path) -> None:
    """A missing BACKUP.D_DIR must return an empty list without raising."""
    assert list_backup_definition_names(tmp_path / "missing") == []


def test_list_backup_definition_names_handles_none() -> None:
    """An unset BACKUP.D_DIR must return an empty list without raising."""
    assert list_backup_definition_names(None) == []


@pytest.mark.anyio
async def test_backup_definitions_resource_is_readable(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The dar://backup-definitions resource must return configured names."""
    backup_d_dir = tmp_path / "backup.d"
    backup_d_dir.mkdir()
    (backup_d_dir / "media-files").write_text("")
    (backup_d_dir / "documents").write_text("")
    config_file = tmp_path / "dar-backup.conf"
    config_file.write_text(
        "[DIRECTORIES]\n"
        f"BACKUP_DIR = {tmp_path / 'backups'}\n"
        f"BACKUP.D_DIR = {backup_d_dir}\n"
    )
    monkeypatch.setenv("DAR_BACKUP_MCP_CONFIG_FILE", str(config_file))

    resources = await mcp.list_resources()
    assert any(resource.uri == "dar://backup-definitions" for resource in resources)

    resource_result = await mcp.read_resource("dar://backup-definitions")
    assert not isinstance(resource_result, InputRequiredResult)
    contents = list(resource_result)
    assert len(contents) == 1
    assert json.loads(contents[0].content) == ["documents", "media-files"]
