# SPDX-FileCopyrightText: 2027-2027 Per Jensen
# SPDX-License-Identifier: GPL-3.0-or-later

import subprocess
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
TOOLS_SMOKE_SCRIPT = REPO_ROOT / "scripts" / "tools-smoke.sh"


def run_script(*args: str) -> subprocess.CompletedProcess[str]:
    """Run the tools-smoke script and capture its output."""
    return subprocess.run(
        [str(TOOLS_SMOKE_SCRIPT), *args],
        cwd=REPO_ROOT,
        check=False,
        capture_output=True,
        text=True,
    )


def test_tools_smoke_help_prints_usage_and_exits_zero() -> None:
    """--help must print usage without contacting any server."""
    result = run_script("--help")

    assert result.returncode == 0
    assert "Usage:" in result.stdout
    assert result.stderr == ""


def test_tools_smoke_syntax_passes_bash_parse() -> None:
    """The tools-smoke script must be valid bash syntax."""
    result = subprocess.run(
        ["bash", "-n", str(TOOLS_SMOKE_SCRIPT)],
        check=False,
        capture_output=True,
        text=True,
    )

    assert result.returncode == 0
    assert result.stdout == ""
    assert result.stderr == ""


def test_tools_smoke_rejects_extra_arguments() -> None:
    """More than one positional argument must fail with a clear error."""
    result = run_script("http://127.0.0.1:8000/mcp", "extra")

    assert result.returncode == 2
    assert "too many arguments" in result.stderr
