# SPDX-FileCopyrightText: 2027-2027 Per Jensen
# SPDX-License-Identifier: GPL-3.0-or-later

import subprocess
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SMOKE_TEST_SCRIPT = REPO_ROOT / "scripts" / "smoke-test-mcp.sh"


def run_script(*args: str) -> subprocess.CompletedProcess[str]:
    """Run the smoke-test-mcp script and capture its output."""
    return subprocess.run(
        [str(SMOKE_TEST_SCRIPT), *args],
        cwd=REPO_ROOT,
        check=False,
        capture_output=True,
        text=True,
    )


def test_smoke_test_mcp_help_prints_usage_and_exits_zero() -> None:
    """--help must print usage without contacting any server."""
    result = run_script("--help")

    assert result.returncode == 0
    assert "Usage:" in result.stdout
    assert result.stderr == ""


def test_smoke_test_mcp_syntax_passes_bash_parse() -> None:
    """The smoke-test-mcp script must be valid bash syntax."""
    result = subprocess.run(
        ["bash", "-n", str(SMOKE_TEST_SCRIPT)],
        check=False,
        capture_output=True,
        text=True,
    )

    assert result.returncode == 0
    assert result.stdout == ""
    assert result.stderr == ""


def test_smoke_test_mcp_rejects_missing_explicit_ca_cert() -> None:
    """An explicitly provided but missing CA cert must fail before networking."""
    result = run_script(
        "https://example.invalid/mcp",
        "/tmp/definitely-missing-dar-backup-mcp-ca.crt",
    )

    assert result.returncode == 2
    assert "CA certificate not found" in result.stderr
