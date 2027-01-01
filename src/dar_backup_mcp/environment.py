# SPDX-FileCopyrightText: 2027-2027 Per Jensen
# SPDX-License-Identifier: GPL-3.0-or-later
#
# This file is part of dar-backup-mcp:
# https://github.com/per2jensen/dar-backup-mcp
#
# License terms and warranty disclaimer:
# https://github.com/per2jensen/dar-backup-mcp/blob/main/LICENSE
#
# or see the included `LICENSE` file.

"""Centralised environment-variable handling for dar-backup-mcp.

The module separates two concerns:

1. The variables dar-backup-mcp itself reads from the environment are exposed
   through :class:`AppEnvironment`.
2. The environment passed to external processes is built by
   :func:`build_child_environment`, which defaults to a strict allowlist and
   never mutates ``os.environ``.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass

CONFIG_FILE_ENV_VAR = "DAR_BACKUP_MCP_CONFIG_FILE"
ALLOW_DEFAULT_CONFIG_ENV_VAR = "DAR_BACKUP_MCP_ALLOW_DEFAULT_CONFIG"
HOST_ENV_VAR = "DAR_BACKUP_MCP_HOST"
PORT_ENV_VAR = "DAR_BACKUP_MCP_PORT"
MAX_DIR_ENTRIES_ENV_VAR = "DAR_BACKUP_MCP_MAX_DIR_ENTRIES"
DEBUG_TOOLS_ENV_VAR = "DAR_BACKUP_MCP_ENABLE_DEBUG_TOOLS"
ALLOWED_HOSTS_ENV_VAR = "MCP_ALLOWED_HOSTS"
MAX_DEFINITION_CONTENT_BYTES_ENV_VAR = "DAR_BACKUP_MCP_MAX_DEFINITION_CONTENT_BYTES"
MAX_ARCHIVE_LISTING_CHARS_ENV_VAR = "DAR_BACKUP_MCP_MAX_ARCHIVE_LISTING_CHARS"

_CHILD_ENV_ALLOWLIST: frozenset[str] = frozenset(
    {
        "HOME",
        "PATH",
        "TMPDIR",
        "TMP",
        "TEMP",
        "TZ",
        "USER",
        "LOGNAME",
        "LANG",
        "LC_CTYPE",
        "LC_NUMERIC",
        "LC_TIME",
        "LC_COLLATE",
        "LC_MONETARY",
        "LC_MESSAGES",
        "LC_PAPER",
        "LC_NAME",
        "LC_ADDRESS",
        "LC_TELEPHONE",
        "LC_MEASUREMENT",
        "LC_IDENTIFICATION",
        "XDG_RUNTIME_DIR",
        "DBUS_SESSION_BUS_ADDRESS",
        "VIRTUAL_ENV",
        "SSL_CERT_FILE",
        "SSL_CERT_DIR",
        "REQUESTS_CA_BUNDLE",
        "CURL_CA_BUNDLE",
        "HTTP_PROXY",
        "HTTPS_PROXY",
        "ALL_PROXY",
        "NO_PROXY",
        "http_proxy",
        "https_proxy",
        "all_proxy",
        "no_proxy",
    }
)


def _optional_value(source: Mapping[str, str], name: str) -> str | None:
    """Return one optional value from an environment mapping.

    Args:
        source: Environment mapping to read from.
        name: Environment variable name.

    Returns:
        The variable value, or ``None`` when the variable is absent.
    """
    return source.get(name)


def _required_value(source: Mapping[str, str], name: str, default: str) -> str:
    """Return one value with a default from an environment mapping.

    Args:
        source: Environment mapping to read from.
        name: Environment variable name.
        default: Value to return when the variable is absent.

    Returns:
        The variable value, or *default* when absent.
    """
    value = source.get(name)
    return value if value is not None else default


@dataclass(frozen=True)
class AppEnvironment:
    """Environment variables consumed directly by dar-backup-mcp."""

    config_file: str | None
    allow_default_config: str
    host: str
    port: str
    max_dir_entries: str | None
    enable_debug_tools: str
    allowed_hosts: str
    max_definition_content_bytes: str | None
    max_archive_listing_chars: str | None

    @classmethod
    def from_environ(
        cls,
        source: Mapping[str, str] | None = None,
    ) -> AppEnvironment:
        """Read dar-backup-mcp's application environment variables.

        Args:
            source: Environment mapping to read from. When omitted, the real
                process environment is read at call time.

        Returns:
            A frozen snapshot of the variables dar-backup-mcp reads directly.
        """
        env = os.environ if source is None else source
        return cls(
            config_file=_optional_value(env, CONFIG_FILE_ENV_VAR),
            allow_default_config=_required_value(
                env, ALLOW_DEFAULT_CONFIG_ENV_VAR, "0"
            ),
            host=_required_value(env, HOST_ENV_VAR, "127.0.0.1"),
            port=_required_value(env, PORT_ENV_VAR, "8000"),
            max_dir_entries=_optional_value(env, MAX_DIR_ENTRIES_ENV_VAR),
            enable_debug_tools=_required_value(env, DEBUG_TOOLS_ENV_VAR, "0"),
            allowed_hosts=_required_value(env, ALLOWED_HOSTS_ENV_VAR, ""),
            max_definition_content_bytes=_optional_value(
                env, MAX_DEFINITION_CONTENT_BYTES_ENV_VAR
            ),
            max_archive_listing_chars=_optional_value(
                env, MAX_ARCHIVE_LISTING_CHARS_ENV_VAR
            ),
        )


def build_child_environment(
    source: Mapping[str, str] | None = None,
    *,
    restrict: bool = True,
) -> dict[str, str]:
    """Build the environment passed to an external process.

    The result is always a new dictionary. With *restrict* true, only variables
    on the safe allowlist are copied. With *restrict* false, the complete source
    environment is copied.

    Args:
        source: Environment mapping to copy from. When omitted, the real
            process environment is read at call time.
        restrict: When true, apply the strict allowlist.

    Returns:
        A fresh child environment dictionary.
    """
    env = os.environ if source is None else source
    if not restrict:
        return dict(env)
    return {name: value for name, value in env.items() if name in _CHILD_ENV_ALLOWLIST}
