# SPDX-FileCopyrightText: 2027-2027 Per Jensen
# SPDX-License-Identifier: GPL-3.0-or-later

import os
import subprocess
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
DEPLOY_USER_SCRIPT = REPO_ROOT / "scripts" / "deploy-user.sh"


def run_script(
    *args: str,
) -> subprocess.CompletedProcess[str]:
    """Run the deploy-user script and capture its output."""
    return subprocess.run(
        [str(DEPLOY_USER_SCRIPT), *args],
        cwd=REPO_ROOT,
        check=False,
        capture_output=True,
        text=True,
    )


def test_deploy_user_help_prints_usage_and_exits_zero() -> None:
    """--help must print usage without building or installing anything."""
    result = run_script("--help")

    assert result.returncode == 0
    assert "Usage:" in result.stdout
    assert result.stderr == ""


def test_deploy_user_help_documents_verbose_option() -> None:
    """--help must document the --verbose option."""
    result = run_script("--help")

    assert result.returncode == 0
    assert "--verbose" in result.stdout
    assert result.stderr == ""


def test_deploy_user_help_documents_allow_default_config() -> None:
    """--help must document the --allow-default-config option."""
    result = run_script("--help")

    assert result.returncode == 0
    assert "--allow-default-config" in result.stdout
    assert result.stderr == ""


def test_deploy_user_syntax_passes_bash_parse() -> None:
    """The deploy-user script must be valid bash syntax."""
    result = subprocess.run(
        ["bash", "-n", str(DEPLOY_USER_SCRIPT)],
        check=False,
        capture_output=True,
        text=True,
    )

    assert result.returncode == 0
    assert result.stdout == ""
    assert result.stderr == ""


def test_deploy_user_rejects_out_of_range_port_with_clean_error() -> None:
    """An out-of-range --port must fail cleanly before any build or install."""
    result = run_script("--port", "70000")

    assert result.returncode == 2
    assert result.stdout == ""
    assert "port must be between 1 and 65535" in result.stderr
    assert "Traceback" not in result.stderr


def test_deploy_user_accepts_verbose_with_out_of_range_port() -> None:
    """--verbose must parse cleanly and let port validation still run."""
    result = run_script("--verbose", "--port", "70000")

    assert result.returncode == 2
    assert result.stdout == ""
    assert "port must be between 1 and 65535" in result.stderr
    assert "unknown argument" not in result.stderr


def test_deploy_user_accepts_allow_default_config_with_out_of_range_port() -> None:
    """--allow-default-config must parse cleanly and keep port validation first."""
    result = run_script("--allow-default-config", "--port", "70000")

    assert result.returncode == 2
    assert result.stdout == ""
    assert "port must be between 1 and 65535" in result.stderr
    assert "unknown argument" not in result.stderr


def test_deploy_user_rejects_missing_config_without_allow_default() -> None:
    """No config and no opt-in must fail fast before building."""
    env = {
        key: value
        for key, value in os.environ.items()
        if key
        not in {
            "DAR_BACKUP_CONFIG_FILE",
            "DAR_BACKUP_MCP_ALLOW_DEFAULT_CONFIG",
        }
    }
    result = subprocess.run(
        [str(DEPLOY_USER_SCRIPT)],
        cwd=REPO_ROOT,
        check=False,
        capture_output=True,
        text=True,
        env=env,
    )

    assert result.returncode == 2
    assert result.stdout == ""
    assert "no configuration file specified" in result.stderr
    assert "Traceback" not in result.stderr


def test_deploy_user_rejects_missing_config_before_building(
    tmp_path: Path,
) -> None:
    """A missing config file must fail before any build or install side effect."""
    missing_config = tmp_path / "missing-dar-backup.conf"
    result = run_script("--config-file", str(missing_config))

    assert result.returncode == 2
    assert result.stdout == ""
    assert "configuration file does not exist or is not readable" in result.stderr
    assert "Traceback" not in result.stderr


def test_deploy_user_verbose_with_missing_config_fails_before_building(
    tmp_path: Path,
) -> None:
    """--verbose with a missing config must fail before any build side effect."""
    missing_config = tmp_path / "missing-dar-backup.conf"
    result = run_script("--verbose", "--config-file", str(missing_config))

    assert result.returncode == 2
    assert result.stdout == ""
    assert "configuration file does not exist or is not readable" in result.stderr
    assert "Traceback" not in result.stderr


def test_deploy_user_uses_dar_backup_config_file_env_var_missing_file_fails_cleanly(
    tmp_path: Path,
) -> None:
    """DAR_BACKUP_CONFIG_FILE must select the config when --config-file is absent."""
    env_config = tmp_path / "env-dar-backup.conf"
    env = os.environ.copy()
    env["DAR_BACKUP_CONFIG_FILE"] = str(env_config)

    result = subprocess.run(
        [str(DEPLOY_USER_SCRIPT)],
        cwd=REPO_ROOT,
        check=False,
        capture_output=True,
        text=True,
        env=env,
    )

    assert result.returncode == 2
    assert result.stdout == ""
    assert (
        f"configuration file does not exist or is not readable: {env_config}"
        in result.stderr
    )
    assert "Traceback" not in result.stderr


def test_deploy_user_option_overrides_config_file_env_var_fails_with_option_path(
    tmp_path: Path,
) -> None:
    """--config-file must take precedence over DAR_BACKUP_CONFIG_FILE."""
    env_config = tmp_path / "env-dar-backup.conf"
    option_config = tmp_path / "option-dar-backup.conf"
    env = os.environ.copy()
    env["DAR_BACKUP_CONFIG_FILE"] = str(env_config)

    result = subprocess.run(
        [str(DEPLOY_USER_SCRIPT), "--config-file", str(option_config)],
        cwd=REPO_ROOT,
        check=False,
        capture_output=True,
        text=True,
        env=env,
    )

    assert result.returncode == 2
    assert result.stdout == ""
    assert (
        f"configuration file does not exist or is not readable: {option_config}"
        in result.stderr
    )
    assert str(env_config) not in result.stderr
    assert "Traceback" not in result.stderr
