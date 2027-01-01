# SPDX-FileCopyrightText: 2027-2027 Per Jensen
# SPDX-License-Identifier: GPL-3.0-or-later

import logging
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from dar_backup_mcp.archive_listing import (
    ArchiveListingFailedError,
    ArchiveNotFoundError,
    list_archive_contents,
)


def _dar_path() -> str | None:
    """Return the absolute path to the dar binary when it is installed."""
    return shutil.which("dar")


pytestmark = pytest.mark.skipif(
    _dar_path() is None,
    reason="dar is not installed",
)


def _make_archive(
    tmp_path: Path,
    name: str,
    files: dict[str, str],
) -> Path:
    """Create a real dar archive in a fresh BACKUP_DIR."""
    dar = _dar_path()
    assert dar is not None
    src_dir = tmp_path / "src"
    src_dir.mkdir()
    for filename, content in files.items():
        (src_dir / filename).write_text(content)
    backup_dir = tmp_path / "backups"
    backup_dir.mkdir()

    args = [dar, "-c", str(backup_dir / name), "-R", str(src_dir)]
    for filename in files:
        args += ["-g", filename]
    args += ["-q", "-Q"]
    subprocess.run(
        args,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        check=True,
        timeout=60,
    )
    return backup_dir


def _install_stub_dar(
    tmp_path: Path,
    *,
    stdout: str,
    stderr: str,
    exit_code: int = 0,
) -> Path:
    """Install a stub dar executable and return its bin directory."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    script = bin_dir / "dar"
    script.write_text(
        "#!/usr/bin/env python3\n"
        "import sys\n"
        f"sys.stderr.write({stderr!r})\n"
        f"sys.stdout.write({stdout!r})\n"
        f"sys.exit({exit_code})\n"
    )
    script.chmod(0o755)
    return bin_dir


def test_list_archive_contents_returns_dar_listing(tmp_path: Path) -> None:
    """A listed archive must produce dar -l output with metadata."""
    name = "media_FULL_2026-01-01"
    backup_dir = _make_archive(
        tmp_path,
        name,
        {"file1.txt": "hello\n", "file2.txt": "world\n"},
    )

    result = list_archive_contents(
        backup_dir,
        name,
        max_listing_chars=32768,
    )

    assert result.name == name
    assert result.filter is None
    assert "file1.txt" in result.content
    assert "file2.txt" in result.content
    assert result.line_count > 0
    assert result.returned_chars == len(result.content)
    assert result.truncated is False


def test_list_archive_contents_filters_literal_substring(tmp_path: Path) -> None:
    """The filter must be a literal substring match, not a regex."""
    name = "media_FULL_2026-01-01"
    backup_dir = _make_archive(
        tmp_path,
        name,
        {"file1.txt": "hello\n", "file2.txt": "world\n"},
    )

    result = list_archive_contents(
        backup_dir,
        name,
        max_listing_chars=32768,
        filter_text="file1.txt",
    )

    assert "file1.txt" in result.content
    assert "file2.txt" not in result.content


def test_list_archive_contents_filter_keeps_column_header(tmp_path: Path) -> None:
    """Filtered output must still begin with the column header and separator."""
    name = "media_FULL_2026-01-01"
    backup_dir = _make_archive(
        tmp_path,
        name,
        {"file1.txt": "hello\n", "file2.txt": "world\n"},
    )

    result = list_archive_contents(
        backup_dir,
        name,
        max_listing_chars=32768,
        filter_text="file1.txt",
    )

    lines = result.content.splitlines()
    assert lines[0].startswith("[Data")
    assert "filename" in lines[0]
    assert set(lines[1]) <= {"-", "+", "|"}
    assert any("file1.txt" in line for line in lines[2:])
    assert not any("file2.txt" in line for line in lines[2:])


def test_list_archive_contents_keeps_extra_header_lines_with_filter(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Extra banner lines before the separator must be kept when filtering."""
    backup_dir = tmp_path / "backups"
    backup_dir.mkdir()
    name = "media_FULL_2026-01-01"
    (backup_dir / f"{name}.1.dar").write_bytes(b"x")

    stdout = (
        "\n"
        "[Data][D][ EA ][FSA][Compr][S]| Permission | User | Group | Size | Date | filename\n"
        "--------------------------------+------------+-------+-------+------+------+------------\n"
        "[Saved][ ] [-L-][ 0%][X] -rw-rw-r-- pj pj 11 Mio Mon Sep 22 18:03:46 2025 NEF/a.txt\n"
        "[Saved][ ] [-L-][ 0%][X] -rw-rw-r-- pj pj 11 Mio Mon Sep 22 18:03:46 2025 NEF/b.txt\n"
    )
    bin_dir = _install_stub_dar(tmp_path, stdout=stdout, stderr="")
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")

    result = list_archive_contents(
        backup_dir,
        name,
        max_listing_chars=32768,
        filter_text="a.txt",
    )

    lines = result.content.splitlines()
    assert lines[0] == ""
    assert "filename" in result.content
    assert "a.txt" in result.content
    assert "b.txt" not in result.content


def test_list_archive_contents_does_not_deadlock_on_large_stderr(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A stderr flood larger than the OS pipe must not block the listing."""
    backup_dir = tmp_path / "backups"
    backup_dir.mkdir()
    name = "media_FULL_2026-01-01"
    (backup_dir / f"{name}.1.dar").write_bytes(b"x")

    stdout = (
        "[Data][D][ EA ][FSA][Compr][S]| Permission | User | Group | Size | Date | filename\n"
        "--------------------------------+------------+-------+-------+------+------+------------\n"
        "[Saved][ ] [-L-][ 0%][X] -rw-rw-r-- pj pj 11 Mio Mon Sep 22 18:03:46 2025 NEF/entry.txt\n"
    )
    stderr = "warn\n" * 32768
    bin_dir = _install_stub_dar(tmp_path, stdout=stdout, stderr=stderr)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")

    result = list_archive_contents(
        backup_dir,
        name,
        max_listing_chars=32768,
    )

    assert "entry.txt" in result.content
    assert result.truncated is False


def test_list_archive_contents_reports_stderr_on_failure(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A non-zero dar exit must surface its stderr through the error log."""
    backup_dir = tmp_path / "backups"
    backup_dir.mkdir()
    name = "media_FULL_2026-01-01"
    (backup_dir / f"{name}.1.dar").write_bytes(b"x")

    bin_dir = _install_stub_dar(
        tmp_path,
        stdout="",
        stderr="boom details\n",
        exit_code=1,
    )
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")

    with caplog.at_level(logging.ERROR), pytest.raises(ArchiveListingFailedError):
        list_archive_contents(backup_dir, name, max_listing_chars=32768)

    assert "boom details" in caplog.text


def test_list_archive_contents_truncates_at_character_cap(tmp_path: Path) -> None:
    """Oversized listings must be cut at a line boundary with metadata."""
    name = "media_FULL_2026-01-01"
    files = {f"file{index:02d}.txt": "x\n" for index in range(40)}
    backup_dir = _make_archive(tmp_path, name, files)

    result = list_archive_contents(
        backup_dir,
        name,
        max_listing_chars=1000,
    )

    assert result.truncated is True
    assert result.returned_chars <= 1000
    assert result.returned_chars == len(result.content)
    assert result.line_count > 0


def test_list_archive_contents_accepts_zero_padded_slices(tmp_path: Path) -> None:
    """Zero-padded slice numbering such as .001.dar must be accepted."""
    name = "media_FULL_2026-01-01"
    backup_dir = _make_archive(tmp_path, name, {"file1.txt": "hello\n"})
    (backup_dir / f"{name}.1.dar").rename(backup_dir / f"{name}.001.dar")

    result = list_archive_contents(
        backup_dir,
        name,
        max_listing_chars=32768,
    )

    assert "file1.txt" in result.content
    assert result.truncated is False


def test_list_archive_contents_rejects_missing_archive(tmp_path: Path) -> None:
    """A name with no valid slice inside BACKUP_DIR must be rejected."""
    backup_dir = tmp_path / "backups"
    backup_dir.mkdir()

    with pytest.raises(ArchiveNotFoundError):
        list_archive_contents(
            backup_dir,
            "media_FULL_2026-01-01",
            max_listing_chars=32768,
        )


def test_list_archive_contents_rejects_symlink_slice(tmp_path: Path) -> None:
    """A symlinked slice must not be listed."""
    backup_dir = tmp_path / "backups"
    backup_dir.mkdir()
    outside = tmp_path / "outside.dar"
    outside.write_bytes(b"not an archive")
    name = "media_FULL_2026-01-01"
    (backup_dir / f"{name}.1.dar").symlink_to(outside)

    with pytest.raises(ArchiveNotFoundError):
        list_archive_contents(
            backup_dir,
            name,
            max_listing_chars=32768,
        )


def test_list_archive_contents_fails_on_corrupt_archive(tmp_path: Path) -> None:
    """A non-archive file passed to dar must raise a clean listing failure."""
    backup_dir = tmp_path / "backups"
    backup_dir.mkdir()
    name = "media_FULL_2026-01-01"
    (backup_dir / f"{name}.1.dar").write_bytes(b"not a dar archive")

    with pytest.raises(ArchiveListingFailedError):
        list_archive_contents(
            backup_dir,
            name,
            max_listing_chars=32768,
        )
