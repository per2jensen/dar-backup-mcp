<!--
SPDX-FileCopyrightText: 2027-2027 Per Jensen

SPDX-License-Identifier: GPL-3.0-or-later

This file is part of dar-backup-mcp:
https://github.com/per2jensen/dar-backup-mcp

License terms and warranty disclaimer:
https://github.com/per2jensen/dar-backup-mcp/blob/main/LICENSE

or see the included `LICENSE` file.
-->

# Configuration

`dar-backup-mcp` reads its archive location from an existing `dar-backup`
configuration file. The MCP server does not keep a separate archive-directory
setting.

## Config file discovery

The config file is resolved in this order:

1. The `--config-file` CLI option.
2. The `DAR_BACKUP_MCP_CONFIG_FILE` environment variable.
3. `~/.config/dar-backup/dar-backup.conf`, only when `--allow-default-config`
   is passed or `DAR_BACKUP_MCP_ALLOW_DEFAULT_CONFIG=1` is set. Otherwise
   resolution fails with a clear error instead of silently using the default.

When `--config-file` is supplied, the value is recorded in process state for
the lifetime of the server process. It takes precedence over
`DAR_BACKUP_MCP_CONFIG_FILE` and is not written back into the process
environment.

## Settings read from dar-backup.conf

| Section | Key | Required | Used by |
| :--- | :--- | :--- | :--- |
| `[DIRECTORIES]` | `BACKUP_DIR` | Yes | Directory scanned by `list_archives` for `.dar` archive slices. |
| `[DIRECTORIES]` | `BACKUP.D_DIR` | No for `dar-backup-mcp` | Directory scanned by `list_backup_definitions` and `dar://backup-definitions`. `dar-backup` itself requires it. |
| `[MISC]` | `METRICS_DB_PATH` | No | Optional SQLite metrics database read by `metrics_status`, the backup/verification/cleanup/restore-test query tools, `list_restore_test_fail_reasons`, `get_metrics_summary`, and `get_metrics_timeline`. Omit it to disable metrics access. |

All configured paths support tilde expansion (`~`) and environment variables
such as `$HOME`. Any other sections in the file are ignored by
`dar-backup-mcp`, which allows one `dar-backup.conf` to be shared between
`dar-backup` and the MCP server.

The metrics database is optional. If `METRICS_DB_PATH` is unset, or if the
configured file does not exist yet, the metrics tools return a structured
disabled or not-created state rather than creating or modifying the database.
The metrics database is always opened read-only.

## Environment variables

| Variable | Default | Description |
| :--- | :--- | :--- |
| `DAR_BACKUP_MCP_CONFIG_FILE` | unset | Path to the `dar-backup.conf` file to load. |
| `DAR_BACKUP_MCP_ALLOW_DEFAULT_CONFIG` | `0` | Set to `1`, `true`, or `yes` to allow the default config path. |
| `DAR_BACKUP_MCP_HOST` | `127.0.0.1` | Host interface the Hypercorn server binds to. |
| `DAR_BACKUP_MCP_PORT` | `8000` | Port the Hypercorn server binds to. |
| `DAR_BACKUP_MCP_MAX_DIR_ENTRIES` | `100000` | Maximum filesystem entries scanned by one `list_archives` or backup-definition listing call. |
| `DAR_BACKUP_MCP_MAX_DEFINITION_CONTENT_BYTES` | `2048` | Maximum bytes served by `read_backup_definition` for one backup definition. |
| `DAR_BACKUP_MCP_MAX_ARCHIVE_LISTING_CHARS` | `32768` | Maximum characters served by `list_archive_contents` for one archive listing. |
| `DAR_BACKUP_MCP_ENABLE_DEBUG_TOOLS` | `0` | Set to `1`, `true`, or `yes` to register the `stream_test` tool. |
| `MCP_ALLOWED_HOSTS` | empty | Comma-separated extra `host[:port]` entries allowed by DNS rebinding protection. |

See [Environment handling and security](environment-and-security.md) for the
trust model and the child-process environment allowlist.

## CLI flags

| Flag | Description |
| :--- | :--- |
| `--config-file PATH` | Load `PATH` instead of `DAR_BACKUP_MCP_CONFIG_FILE` or the default. |
| `--allow-default-config` | Allow the default `~/.config/dar-backup/dar-backup.conf` path when no explicit config is set. |
| `--host HOST` | Bind to `HOST` instead of `DAR_BACKUP_MCP_HOST` or `127.0.0.1`. |
| `--port PORT` | Bind to `PORT` instead of `DAR_BACKUP_MCP_PORT` or `8000`. |
| `--verbose` | Log startup settings (including the config file path) and enable `DEBUG` logging. |
| `-h`, `--help` | Print usage information and exit. |

## Example config file

The following is a minimal `dar-backup.conf` containing the settings
`dar-backup-mcp` reads:

```ini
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

[DIRECTORIES]
BACKUP_DIR = /srv/dar-backup/backups
BACKUP.D_DIR = /srv/dar-backup/backup.d

[MISC]
# Optional: uncomment when dar-backup metrics are enabled.
# METRICS_DB_PATH = /srv/dar-backup/dar-backup-metrics.db
```

With that file in place, the server can be started with:

```bash
DAR_BACKUP_MCP_CONFIG_FILE=/srv/dar-backup/dar-backup.conf \
  uv run dar-backup-mcp
```

The same result can be achieved with the CLI flag:

```bash
uv run dar-backup-mcp --config-file /srv/dar-backup/dar-backup.conf
```
