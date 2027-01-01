# SPDX-FileCopyrightText: 2027-2027 Per Jensen
# SPDX-License-Identifier: GPL-3.0-or-later

import hashlib
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from dar_backup_mcp.environment import build_child_environment


def _dar_path() -> str | None:
    """Return the absolute path to the dar binary when it is installed."""
    return shutil.which("dar")


pytestmark = pytest.mark.skipif(
    _dar_path() is None,
    reason="dar is not installed",
)


def _run_dar(dar: str, args: list[str], child_env: dict[str, str]) -> str:
    """Run one dar command with the restricted environment and return stdout.

    Args:
        dar: Absolute path to the dar binary.
        args: dar command arguments.
        child_env: Environment to pass to the dar child process.

    Returns:
        Captured stdout from the dar command.

    Raises:
        AssertionError: If dar exits with a non-zero status.
    """
    result = subprocess.run(
        [dar, *args, "-Q"],
        stdin=subprocess.DEVNULL,
        env=child_env,
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout is not None
    return result.stdout


def test_dar_creates_tests_and_lists_archive_with_restricted_env(
    tmp_path: Path,
) -> None:
    """A real dar child must create, verify, and list an archive with the allowlist env."""
    dar = _dar_path()
    assert dar is not None

    src_dir = tmp_path / "src"
    src_dir.mkdir()
    (src_dir / "file1.txt").write_text("hello dar\n")
    (src_dir / "file2.txt").write_text("world\n")

    archive = tmp_path / "out" / "test"
    archive.parent.mkdir()
    child_env = build_child_environment()

    _run_dar(
        dar,
        [
            "-c",
            str(archive),
            "-R",
            str(src_dir),
            "-g",
            "file1.txt",
            "-g",
            "file2.txt",
            "-q",
        ],
        child_env,
    )
    assert (archive.parent / "test.1.dar").is_file()

    _run_dar(dar, ["-t", str(archive), "-q"], child_env)

    listing = _run_dar(dar, ["-l", str(archive), "-q"], child_env)
    match = re.search(r"fully saved\s+:\s+(\d+)", listing)
    assert match is not None
    assert match.group(1) == "2"


def test_dar_restores_file_with_matching_digest(tmp_path: Path) -> None:
    """Restoring one file must reproduce the original bytes exactly."""
    dar = _dar_path()
    assert dar is not None

    src_dir = tmp_path / "src"
    src_dir.mkdir()
    original = src_dir / "file1.txt"
    original.write_text("hello dar\n")
    (src_dir / "file2.txt").write_text("world\n")

    archive = tmp_path / "out" / "test"
    archive.parent.mkdir()
    child_env = build_child_environment()

    _run_dar(
        dar,
        [
            "-c",
            str(archive),
            "-R",
            str(src_dir),
            "-g",
            "file1.txt",
            "-g",
            "file2.txt",
            "-q",
        ],
        child_env,
    )

    restore_dir = tmp_path / "restore"
    restore_dir.mkdir()
    _run_dar(
        dar,
        [
            "-x",
            str(archive),
            "-R",
            str(restore_dir),
            "-g",
            "file1.txt",
            "-w",
            "-q",
        ],
        child_env,
    )

    restored = restore_dir / "file1.txt"
    assert restored.is_file()
    assert (
        hashlib.sha256(restored.read_bytes()).hexdigest()
        == hashlib.sha256(original.read_bytes()).hexdigest()
    )
