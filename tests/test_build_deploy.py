# SPDX-FileCopyrightText: 2027-2027 Per Jensen
# SPDX-License-Identifier: GPL-3.0-or-later

import os
import subprocess
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
BUILD_DEPLOY_SCRIPT = REPO_ROOT / "scripts" / "build-deploy.sh"


def _env_without(*names: str) -> dict[str, str]:
    """Return the current environment without the named variables."""
    return {key: value for key, value in os.environ.items() if key not in names}


def run_script(
    *args: str,
    env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    """Run the build-deploy script and capture its output."""
    return subprocess.run(
        [str(BUILD_DEPLOY_SCRIPT), *args],
        cwd=REPO_ROOT,
        check=False,
        capture_output=True,
        text=True,
        env=env,
    )


def test_build_deploy_help_prints_usage_and_exits_zero() -> None:
    """--help must print usage without building or deploying anything."""
    result = run_script("--help")

    assert result.returncode == 0
    assert "Usage:" in result.stdout
    assert result.stderr == ""


def test_build_deploy_syntax_passes_bash_parse() -> None:
    """The build-deploy script must be valid bash syntax."""
    result = subprocess.run(
        ["bash", "-n", str(BUILD_DEPLOY_SCRIPT)],
        check=False,
        capture_output=True,
        text=True,
    )

    assert result.returncode == 0
    assert result.stdout == ""
    assert result.stderr == ""


def test_build_deploy_requires_remote_host() -> None:
    """A missing remote host must fail before any build side effect."""
    env = _env_without(
        "DAR_BACKUP_MCP_REMOTE_HOST",
        "DAR_BACKUP_MCP_ALLOWED_HOSTS",
    )
    result = run_script(env=env)

    assert result.returncode == 2
    assert "REMOTE_HOST is required" in result.stderr


def test_build_deploy_requires_allowed_hosts() -> None:
    """A missing allowed-hosts value must fail before any build side effect."""
    env = _env_without("DAR_BACKUP_MCP_ALLOWED_HOSTS")
    result = run_script("example.com", env=env)

    assert result.returncode == 2
    assert "ALLOWED_HOSTS is required" in result.stderr
