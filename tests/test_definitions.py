# SPDX-FileCopyrightText: 2027-2027 Per Jensen
# SPDX-License-Identifier: GPL-3.0-or-later

import json
from pathlib import Path

import pytest
from mcp.server.mcpserver.exceptions import ToolError
from mcp_types import InputRequiredResult

from dar_backup_mcp.archives import MAX_BACKUP_DEFINITION_LENGTH
from dar_backup_mcp.definitions import (
    BackupDefinitionNotFoundError,
    BackupDefinitionReadError,
    BackupDefinitionsListingError,
    BackupDefinitionTooLargeError,
    build_backup_definitions_listing,
    list_backup_definition_names,
    read_backup_definition_contents,
    validate_backup_definition_name,
)
from dar_backup_mcp.server import (
    list_backup_definitions,
    mcp,
    read_backup_definition,
)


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


def test_list_backup_definition_names_excludes_names_over_max_length(
    tmp_path: Path,
) -> None:
    """Names longer than the definition cap must not be advertised."""
    backup_d_dir = tmp_path / "backup.d"
    backup_d_dir.mkdir()
    (backup_d_dir / "normal-name").write_text("")
    (backup_d_dir / ("x" * (MAX_BACKUP_DEFINITION_LENGTH + 1))).write_text("")

    names = list_backup_definition_names(backup_d_dir)

    assert names == ["normal-name"]


def test_list_backup_definition_names_handles_none() -> None:
    """An unset BACKUP.D_DIR must return an empty list without raising."""
    assert list_backup_definition_names(None) == []


def test_list_backup_definition_names_filters_hidden_swap_and_symlinks(
    tmp_path: Path,
) -> None:
    """Hidden, swap, backup, and symlinked entries must not become definitions."""
    backup_d_dir = tmp_path / "backup.d"
    backup_d_dir.mkdir()
    target = tmp_path / "definition-target"
    target.write_text("")
    (backup_d_dir / "documents").write_text("")
    (backup_d_dir / "media-files").write_text("")
    (backup_d_dir / ".gitkeep").write_text("")
    (backup_d_dir / "documents~").write_text("")
    (backup_d_dir / "documents.swp").write_text("")
    (backup_d_dir / "linked-definition").symlink_to(target)

    names = list_backup_definition_names(backup_d_dir)

    assert names == ["documents", "media-files"]


def test_list_backup_definition_names_rejects_entry_limit_exceeded(
    tmp_path: Path,
) -> None:
    """Exceeding the BACKUP.D_DIR entry limit must raise a clean domain error."""
    backup_d_dir = tmp_path / "backup.d"
    backup_d_dir.mkdir()
    (backup_d_dir / "documents").write_text("")
    (backup_d_dir / "media-files").write_text("")

    with pytest.raises(BackupDefinitionsListingError, match="too many entries"):
        list_backup_definition_names(backup_d_dir, max_entries=1)


def test_build_backup_definitions_listing_paginates_and_reports_truncation() -> None:
    """A page must expose counts, the next offset, and truncation metadata."""
    first_page = build_backup_definitions_listing(
        ["documents", "media-files", "system"],
        limit=2,
    )
    last_page = build_backup_definitions_listing(
        ["documents", "media-files", "system"],
        limit=2,
        offset=2,
    )

    assert first_page.backup_definitions == ["documents", "media-files"]
    assert first_page.total_count == 3
    assert first_page.returned_count == 2
    assert first_page.truncated is True
    assert first_page.next_offset == 2
    assert last_page.backup_definitions == ["system"]
    assert last_page.returned_count == 1
    assert last_page.truncated is False
    assert last_page.next_offset is None


@pytest.mark.parametrize("limit", [0, 101, -1])
@pytest.mark.anyio
async def test_list_backup_definitions_tool_rejects_invalid_limit(
    limit: int,
) -> None:
    """The tool must reject out-of-range limits before loading configuration."""
    with pytest.raises(ToolError, match="limit"):
        await list_backup_definitions(limit=limit)


@pytest.mark.anyio
async def test_list_backup_definitions_tool_rejects_negative_offset() -> None:
    """The tool must reject a negative offset before loading configuration."""
    with pytest.raises(ToolError, match="offset"):
        await list_backup_definitions(offset=-1)


@pytest.mark.parametrize("limit", [True, 1.5, "20"])
@pytest.mark.anyio
async def test_list_backup_definitions_tool_rejects_non_integer_limit(
    limit: object,
) -> None:
    """The tool must reject non-integer limits before loading configuration."""
    with pytest.raises(ToolError, match="limit"):
        await list_backup_definitions(limit=limit)  # type: ignore[arg-type]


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
    resource_names = json.loads(contents[0].content)
    assert resource_names == ["documents", "media-files"]

    tool_result = await list_backup_definitions(limit=10)
    assert tool_result.backup_definitions == resource_names
    assert tool_result.total_count == 2
    assert tool_result.truncated is False


def test_read_backup_definition_contents_returns_name_size_and_content(
    tmp_path: Path,
) -> None:
    """A listed definition must be returned with its name, size, and content."""
    backup_d_dir = tmp_path / "backup.d"
    backup_d_dir.mkdir()
    content = "[definition]\nkey = value\n"
    (backup_d_dir / "media-files").write_text(content)

    result = read_backup_definition_contents(
        backup_d_dir,
        "media-files",
        max_content_bytes=2048,
    )

    assert result.name == "media-files"
    assert result.size_bytes == len(content)
    assert result.content == content
    assert result.truncated is False


def test_read_backup_definition_contents_honours_cap(tmp_path: Path) -> None:
    """The configured cap must allow small files and deny larger ones."""
    backup_d_dir = tmp_path / "backup.d"
    backup_d_dir.mkdir()
    (backup_d_dir / "big").write_bytes(b"x" * 150)

    with pytest.raises(BackupDefinitionTooLargeError):
        read_backup_definition_contents(
            backup_d_dir,
            "big",
            max_content_bytes=100,
        )

    result = read_backup_definition_contents(
        backup_d_dir,
        "big",
        max_content_bytes=200,
    )
    assert result.size_bytes == 150
    assert result.content == "x" * 150


def test_read_backup_definition_contents_rejects_hidden_file(tmp_path: Path) -> None:
    """A name the listing would skip must not be readable."""
    backup_d_dir = tmp_path / "backup.d"
    backup_d_dir.mkdir()
    (backup_d_dir / ".secret").write_text("hidden")

    with pytest.raises(BackupDefinitionNotFoundError):
        read_backup_definition_contents(
            backup_d_dir,
            ".secret",
            max_content_bytes=2048,
        )


def test_read_backup_definition_contents_rejects_symlink(tmp_path: Path) -> None:
    """A symlinked entry must not be served even if it points inside the tree."""
    backup_d_dir = tmp_path / "backup.d"
    backup_d_dir.mkdir()
    target = tmp_path / "outside.txt"
    target.write_text("outside")
    (backup_d_dir / "linked").symlink_to(target)

    with pytest.raises(BackupDefinitionNotFoundError):
        read_backup_definition_contents(
            backup_d_dir,
            "linked",
            max_content_bytes=2048,
        )


def test_read_backup_definition_contents_rejects_missing_name(tmp_path: Path) -> None:
    """An unknown name must raise a clean not-found error."""
    backup_d_dir = tmp_path / "backup.d"
    backup_d_dir.mkdir()

    with pytest.raises(BackupDefinitionNotFoundError):
        read_backup_definition_contents(
            backup_d_dir,
            "missing",
            max_content_bytes=2048,
        )


def test_read_backup_definition_contents_rejects_invalid_utf8(tmp_path: Path) -> None:
    """A non-UTF-8 definition must raise a clean read error."""
    backup_d_dir = tmp_path / "backup.d"
    backup_d_dir.mkdir()
    (backup_d_dir / "binary").write_bytes(b"\xff\xfe\x00")

    with pytest.raises(BackupDefinitionReadError):
        read_backup_definition_contents(
            backup_d_dir,
            "binary",
            max_content_bytes=2048,
        )


@pytest.mark.parametrize(
    "name",
    ["", "../x", "a/b", "a\\b", ".", "..", "x\x00y", "a" * 31],
)
def test_validate_backup_definition_name_rejects_invalid(name: str) -> None:
    """Invalid definition names must be rejected before filesystem access."""
    with pytest.raises(ValueError):
        validate_backup_definition_name(name)


def test_validate_backup_definition_name_rejects_non_string() -> None:
    """A non-string definition name must be rejected with TypeError."""
    with pytest.raises(TypeError):
        validate_backup_definition_name(42)  # type: ignore[arg-type]


@pytest.mark.parametrize("name", ["", "../x", "a/b"])
@pytest.mark.anyio
async def test_read_backup_definition_tool_rejects_invalid_name(name: str) -> None:
    """The tool must reject invalid names before loading configuration."""
    with pytest.raises(ToolError):
        await read_backup_definition(backup_definition=name)


@pytest.mark.anyio
async def test_read_backup_definition_tool_returns_contents(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """The tool must return a listed definition's contents end to end."""
    backup_d_dir = tmp_path / "backup.d"
    backup_d_dir.mkdir()
    (backup_d_dir / "media-files").write_text("content here\n")
    config_file = tmp_path / "dar-backup.conf"
    config_file.write_text(
        "[DIRECTORIES]\n"
        f"BACKUP_DIR = {tmp_path / 'backups'}\n"
        f"BACKUP.D_DIR = {backup_d_dir}\n"
    )
    monkeypatch.setenv("DAR_BACKUP_MCP_CONFIG_FILE", str(config_file))

    result = await read_backup_definition(backup_definition="media-files")

    assert result.name == "media-files"
    assert result.content == "content here\n"
    assert result.truncated is False
