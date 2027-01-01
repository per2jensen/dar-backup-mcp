<!--
SPDX-FileCopyrightText: 2027-2027 Per Jensen
SPDX-License-Identifier: GPL-3.0-or-later

This file is part of dar-backup-mcp:
https://github.com

License terms and warranty disclaimer:
https://github.com
-->

# `dar-backup-mcp`

A Model Context Protocol (MCP) server for inspecting, verifying, and managing [`dar-backup`](https://github.com) archives over **Streamable HTTP** and **HTTP/2**.

It is very early days - this repo is mostly just an empty shell.

I do have a private demo set up with mcp server running behind an haproxy on a remote vps  and have seen streamable HTTP over HTTP/2  :-)

## Architecture & Documentation

*   **[Design Document (`doc/DESIGN.md`)](doc/DESIGN.md):** Streamable HTTP over HTTP/2 (`h2`/`h2c`), HAProxy reverse-proxy configuration, DNS rebinding protection, and OpenShift `Route` portability.
*   **[Development Setup (`doc/DEV.md`)](doc/DEV.md):** Local Python 3.12+ setup with `uv`, running Hypercorn, `curl` HTTP/2 streaming tests, and `pytest`.
*   **[Configuration (`doc/config.md`)](doc/config.md):** Config file discovery, environment variables, CLI flags, and an example `dar-backup.conf`.
*   **[Environment handling and security (`doc/environment-and-security.md`)](doc/environment-and-security.md):** How environment variables are read and how child process environments are built.

## Quick Start

```bash
# Pin Python 3.12+ and install dependencies
uv python pin 3.12
uv sync

# Run the test suite
uv run pytest -v

# Start the MCP server on 127.0.0.1:8000 (HTTP/2 h2c)
uv run dar-backup-mcp
```

## Tools

The server exposes `ping`, `list_backup_definitions`, `list_archives`,
`read_backup_definition`, `list_archive_contents`, and the optional debug tool
`stream_test`. It also exposes a read-only
`dar://backup-definitions` resource with the same configured backup
definitions from `BACKUP.D_DIR`.

`list_backup_definitions` returns paginated backup definition names, excluding
symlinks, hidden files, and editor backup or swap files. Call it before
`list_archives` to discover valid `backup_definition` filter values.

`read_backup_definition` returns the contents of one name returned by
`list_backup_definitions`. It refuses names the listing does not expose,
rejects symlinks and non-regular files, and denies files larger than
`DAR_BACKUP_MCP_MAX_DEFINITION_CONTENT_BYTES` (default 2048 bytes).

`list_archive_contents` runs `dar -l` on one archive returned by
`list_archives`, with an optional literal substring filter and a truncated,
bounded response capped by
`DAR_BACKUP_MCP_MAX_ARCHIVE_LISTING_CHARS` (default 32768 characters).

`list_archives` reads `[DIRECTORIES] BACKUP_DIR` from the `dar-backup`
configuration file and returns archive metadata grouped by base archive name.
It supports filtering by `backup_definition` and `backup_type`, plus offset
and limit pagination.

The server also sends a short `instructions` string during the MCP initialize
handshake so agents know what `dar-backup` is and how archive names are formed.

By default the server requires an explicit configuration file: pass
`--config-file` or set `DAR_BACKUP_MCP_CONFIG_FILE`. To opt in to the
`~/.config/dar-backup/dar-backup.conf` default, pass `--allow-default-config`
or set `DAR_BACKUP_MCP_ALLOW_DEFAULT_CONFIG=1`. The server also accepts
`--host`, `--port`, and `--verbose`.

## License

Licensed under the **GNU General Public License v3.0 or later (`GPL-3.0-or-later`)**. See [LICENSE](LICENSE) for details.

