# SPDX-FileCopyrightText: 2027-2027 Per Jensen
# SPDX-License-Identifier: GPL-3.0-or-later

import ast
import subprocess
import sys
from pathlib import Path

import pytest

from dar_backup_mcp.environment import AppEnvironment, build_child_environment


def test_app_environment_reads_expected_values() -> None:
    """AppEnvironment must expose exactly the variables dar-backup-mcp reads."""
    app_env = AppEnvironment.from_environ(
        {
            "DAR_BACKUP_MCP_CONFIG_FILE": "/tmp/dar-backup.conf",
            "DAR_BACKUP_MCP_ALLOW_DEFAULT_CONFIG": "1",
            "DAR_BACKUP_MCP_HOST": "0.0.0.0",
            "DAR_BACKUP_MCP_PORT": "9000",
            "DAR_BACKUP_MCP_MAX_DIR_ENTRIES": "42",
            "DAR_BACKUP_MCP_ENABLE_DEBUG_TOOLS": "true",
            "MCP_ALLOWED_HOSTS": "allowed.example",
            "DAR_BACKUP_MCP_MAX_DEFINITION_CONTENT_BYTES": "4096",
            "DAR_BACKUP_MCP_MAX_ARCHIVE_LISTING_CHARS": "16384",
        }
    )

    assert app_env.config_file == "/tmp/dar-backup.conf"
    assert app_env.allow_default_config == "1"
    assert app_env.host == "0.0.0.0"
    assert app_env.port == "9000"
    assert app_env.max_dir_entries == "42"
    assert app_env.enable_debug_tools == "true"
    assert app_env.allowed_hosts == "allowed.example"
    assert app_env.max_definition_content_bytes == "4096"
    assert app_env.max_archive_listing_chars == "16384"


def test_app_environment_applies_defaults() -> None:
    """An empty environment must yield the documented server defaults."""
    app_env = AppEnvironment.from_environ({})

    assert app_env.config_file is None
    assert app_env.allow_default_config == "0"
    assert app_env.host == "127.0.0.1"
    assert app_env.port == "8000"
    assert app_env.max_dir_entries is None
    assert app_env.enable_debug_tools == "0"
    assert app_env.allowed_hosts == ""
    assert app_env.max_definition_content_bytes is None
    assert app_env.max_archive_listing_chars is None


def test_build_child_environment_copies_allowlist_only_and_leaves_source() -> None:
    """Strict mode copies the allowlist and never mutates the source mapping."""
    source = {
        "HOME": "/tmp/dar-home",
        "PATH": "/usr/bin:/bin",
        "OUTPUT_CHARSET": "UTF-7",
        "LD_PRELOAD": "/tmp/evil.so",
        "PYTHONPATH": "/tmp/evil-python",
    }

    child = build_child_environment(source)

    assert child == {
        "HOME": "/tmp/dar-home",
        "PATH": "/usr/bin:/bin",
    }
    assert "OUTPUT_CHARSET" in source
    assert "LD_PRELOAD" in source
    assert "PYTHONPATH" in source


def test_build_child_environment_returns_fresh_dict() -> None:
    """Inherit mode must return a new dict equal to, but distinct from, source."""
    source = {
        "HOME": "/tmp/dar-home",
        "OUTPUT_CHARSET": "UTF-7",
    }

    child = build_child_environment(source, restrict=False)

    assert child == source
    assert child is not source


def test_build_child_environment_blocks_loader_and_python_controls() -> None:
    """Dynamic-loader and Python startup controls must never reach a child."""
    source = {
        "HOME": "/tmp/dar-home",
        "LD_PRELOAD": "/tmp/evil.so",
        "LD_LIBRARY_PATH": "/tmp/evil-libs",
        "PYTHONHOME": "/tmp/evil-python",
        "PYTHONPATH": "/tmp/evil-python-path",
        "BASH_ENV": "/tmp/evil-bash",
    }

    child = build_child_environment(source)

    assert child == {"HOME": "/tmp/dar-home"}


def test_child_process_receives_allowlisted_environment_only() -> None:
    """A real subprocess must see allowlisted variables and not blocked ones."""
    source = {
        "HOME": "/tmp/dar-home",
        "PATH": "/usr/bin:/bin",
        "LD_PRELOAD": "/tmp/evil.so",
        "OUTPUT_CHARSET": "UTF-7",
    }
    child_env = build_child_environment(source)
    script = (
        "import os; print(os.environ.get('HOME', '<unset>'), "
        "os.environ.get('LD_PRELOAD', '<unset>'), "
        "os.environ.get('OUTPUT_CHARSET', '<unset>'))"
    )

    result = subprocess.run(
        [sys.executable, "-c", script],
        env=child_env,
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )

    assert result.returncode == 0, result.stderr
    assert result.stdout is not None
    assert result.stdout.strip() == "/tmp/dar-home <unset> <unset>"


def test_app_environment_reads_real_process_environment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """from_environ must read the live process environment at call time."""
    monkeypatch.setenv("DAR_BACKUP_MCP_CONFIG_FILE", "/tmp/live.conf")
    monkeypatch.setenv("DAR_BACKUP_MCP_HOST", "0.0.0.0")
    monkeypatch.delenv("DAR_BACKUP_MCP_PORT", raising=False)

    app_env = AppEnvironment.from_environ()

    assert app_env.config_file == "/tmp/live.conf"
    assert app_env.host == "0.0.0.0"
    assert app_env.port == "8000"


def test_only_environment_module_reads_process_environment() -> None:
    """Production modules must read env vars through the environment module."""
    package_dir = Path(__file__).resolve().parents[1] / "src" / "dar_backup_mcp"
    offenders: list[str] = []

    for path in package_dir.rglob("*.py"):
        if path.name == "environment.py":
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Attribute)
                and isinstance(node.value, ast.Name)
                and node.value.id == "os"
                and node.attr == "environ"
            ):
                offenders.append(f"{path}:{node.lineno}")
            elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
                func = node.func
                if (
                    isinstance(func.value, ast.Name)
                    and func.value.id == "os"
                    and func.attr == "getenv"
                ):
                    offenders.append(f"{path}:{node.lineno}")

    assert offenders == []
