<!--
SPDX-FileCopyrightText: 2027-2027 Per Jensen
SPDX-License-Identifier: GPL-3.0-or-later

This file is part of dar-backup-mcp
https://github.com/per2jensen/dar-backup-mcp

License terms and warranty disclaimer:
https://github.com/per2jensen/dar-backup-mcp/blob/main/LICENSE

or see the LICENSE file in the package
-->

# `dar-backup-mcp`

A Model Context Protocol (MCP) server for inspecting, verifying, and managing [`dar-backup`](https://github.com) archives over **Streamable HTTP** and **HTTP/2**.

## Status

Early release (v0.1.0):

- read-only archive and definition inspection tools are implemented and tested; archive verification and management tools are planned.

Early release  (v0.1.1):

- expose sqlite metrics for LLMs to find trends, subtle errors and more
- scripts/live-mcp-smoke.sh script exercising a running MCP server

### Other "stuff"

I have a private demo set up with the MCP server running behind an haproxy on a remote vps  and have seen streamable HTTP over HTTP/2  :-)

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
uv run dar-backup-mcp --config-file /path/to/dar-backup.conf

# Or opt in to ~/.config/dar-backup/dar-backup.conf:
uv run dar-backup-mcp --allow-default-config

# With the server running, exercise the live MCP contracts and metrics tools:
./scripts/live-mcp-smoke.sh http://127.0.0.1:8000/mcp

```

## MCP server logging

Points worth noting:

- End-to-End Request Correlation (request_id): Every incoming HTTP request is assigned a UUID propagated via ContextVar, tying together MCP_REQUEST, MCP_RESULT, and MCP_RESPONSE entries—as well as transport-level rejections (status=413)—even across concurrent HTTP/2 streams.
- Compact, Metadata-Only Audit Trail: Logs record tool arguments, item counts, returned character/byte sizes, truncation flags, and execution timing (duration_ms) without dumping raw archive contents or sensitive file paths into system logs.
- Log-Injection Safe Formatting: Dynamic fields (method, tool, name, filter) are safely quoted with repr() and length-capped, preventing malformed or newline-injected inputs from spoofing log entries while remaining trivial to parse with grep or awk.

Example run of the mcp server version 0.1.0
```bash
MCP endpoint: http://127.0.0.1:8000/mcp
2027-01-01 17:27:25,124 - INFO - ========== Startup Settings ==========
2027-01-01 17:27:25,124 - INFO - dar-backup-mcp: 0.1.0
2027-01-01 17:27:25,124 - INFO - Bind:           127.0.0.1:8000
2027-01-01 17:27:25,124 - INFO - Config file:    /home/pj/tmp/dar-backup-mcp-test/.config/dar-backup/dar-backup.conf
2027-01-01 17:27:25,124 - INFO - BACKUP_DIR:     /home/pj/tmp/dar-backup-mcp-test/backups
2027-01-01 17:27:25,124 - INFO - BACKUP.D_DIR:   /home/pj/tmp/dar-backup-mcp-test/backup.d
2027-01-01 17:27:25,124 - INFO - =====================================
2027-01-01 17:27:25,124 - INFO - MCP endpoint: http://127.0.0.1:8000/mcp
[01/01/27 17:27:25] INFO     StreamableHTTP session manager started                                                             streamable_http_manager.py:168
[2027-01-01 17:27:25 +0100] [3437680] [INFO] Running on http://127.0.0.1:8000 (CTRL + C to quit)
                    INFO     Running on http://127.0.0.1:8000 (CTRL + C to quit)                                                                logging.py:102
2027-01-01 17:27:39,140 - INFO - MCP_REQUEST  request_id=6faeed23-0dec-462e-a9aa-2b3b03e34a2b client=127.0.0.1 method='tools/call' user=- tool='ping' args={}
2027-01-01 17:27:39,142 - INFO - MCP_RESULT   request_id=6faeed23-0dec-462e-a9aa-2b3b03e34a2b tool=ping result=pong duration_ms=1
2027-01-01 17:27:39,144 - INFO - MCP_RESPONSE request_id=6faeed23-0dec-462e-a9aa-2b3b03e34a2b client=127.0.0.1 status=200 method='tools/call' tool='ping'
2027-01-01 17:27:39,172 - INFO - MCP_REQUEST  request_id=2801ca5f-b928-4f2e-8619-17223a06688e client=127.0.0.1 method='tools/call' user=- tool='list_backup_definitions' args={"limit": 5}
2027-01-01 17:27:39,178 - INFO - MCP_RESULT   request_id=2801ca5f-b928-4f2e-8619-17223a06688e tool=list_backup_definitions total=1 returned=1 truncated=False duration_ms=5
2027-01-01 17:27:39,180 - INFO - MCP_RESPONSE request_id=2801ca5f-b928-4f2e-8619-17223a06688e client=127.0.0.1 status=200 method='tools/call' tool='list_backup_definitions'
2027-01-01 17:27:39,229 - INFO - MCP_REQUEST  request_id=e0e61cb3-7dfa-4f98-9f46-7d45c8eacbb2 client=127.0.0.1 method='tools/call' user=- tool='list_archives' args={"limit": 5}
2027-01-01 17:27:39,234 - INFO - MCP_RESULT   request_id=e0e61cb3-7dfa-4f98-9f46-7d45c8eacbb2 tool=list_archives total=2 returned=2 truncated=False duration_ms=4
2027-01-01 17:27:39,236 - INFO - MCP_RESPONSE request_id=e0e61cb3-7dfa-4f98-9f46-7d45c8eacbb2 client=127.0.0.1 status=200 method='tools/call' tool='list_archives'
2027-01-01 17:27:39,296 - INFO - MCP_REQUEST  request_id=40367eb4-e4de-4a60-9f87-06fab6597914 client=127.0.0.1 method='tools/call' user=- tool='read_backup_definition' args={"backup_definition": "mcp-test"}
2027-01-01 17:27:39,298 - INFO - MCP_RESULT   request_id=40367eb4-e4de-4a60-9f87-06fab6597914 tool=read_backup_definition name='mcp-test' bytes=686 duration_ms=2
2027-01-01 17:27:39,299 - INFO - MCP_RESPONSE request_id=40367eb4-e4de-4a60-9f87-06fab6597914 client=127.0.0.1 status=200 method='tools/call' tool='read_backup_definition'
2027-01-01 17:27:39,347 - INFO - MCP_REQUEST  request_id=7859943f-8a72-4cb0-9201-9308e9b713c2 client=127.0.0.1 method='tools/call' user=- tool='list_archive_contents' args={"name": "mcp-test_FULL_2027-01-01"}
2027-01-01 17:27:39,420 - INFO - MCP_RESULT   request_id=7859943f-8a72-4cb0-9201-9308e9b713c2 tool=list_archive_contents name='mcp-test_FULL_2027-01-01' filter=None lines=308 chars=32750 truncated=True duration_ms=72
2027-01-01 17:27:39,423 - INFO - MCP_RESPONSE request_id=7859943f-8a72-4cb0-9201-9308e9b713c2 client=127.0.0.1 status=200 method='tools/call' tool='list_archive_contents'
2027-01-01 17:27:57,966 - WARNING - Rejecting oversized MCP request body client=127.0.0.1 request_id=d9ce1162-043a-4b4a-8a84-e5e74f3ce3a0
2027-01-01 17:27:57,966 - INFO - MCP_RESPONSE request_id=d9ce1162-043a-4b4a-8a84-e5e74f3ce3a0 client=127.0.0.1 status=413
^C[01/01/27 17:37:41] INFO     StreamableHTTP session manager shutting down                                                       streamable_http_manager.py:172


```


## Tools

The server exposes `ping`, `list_backup_definitions`, `list_archives`,
`read_backup_definition`, `list_archive_contents`, `metrics_status`,
`list_backup_runs`, `get_backup_run`, `list_restore_test_samples`,
`list_verification_runs`, `get_verification_run`, `list_cleanup_runs`,
`list_restore_test_fail_reasons`, `get_metrics_summary`,
`get_metrics_timeline`, and the optional debug tool `stream_test`. It also exposes a read-only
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

The metrics tools read the optional SQLite database configured by
`[MISC] METRICS_DB_PATH`. `metrics_status` reports whether metrics are
configured and available, while `list_backup_runs` and `get_backup_run`
inspect recorded backup history. One `run_id` may cover multiple backup
definitions, so `get_backup_run` accepts the optional `row_id` returned by
`list_backup_runs`; omitting it for a shared `run_id` returns
`found=false`, `ambiguous=true`, and the matching row count instead of
silently selecting one row. `list_restore_test_samples` returns
paginated restore-test outcomes for a run. `list_verification_runs` and
`get_verification_run` inspect archive-verification audit rows, while
`list_cleanup_runs` inspects row-level cleanup history.
`list_restore_test_fail_reasons` exposes the stable failure-code lookup.
The list tools support applicable archive-name, hostname, archive-type,
failed-phase, deletion-state, date-range, and cleanup `run_id` filters.
`get_metrics_summary` returns bounded cross-table totals, rates, averages, and
a paginated by-definition breakdown. `get_metrics_timeline` returns paginated
day, week, or month aggregates for backup, verification, restore-test, and
cleanup activity. Date filters use inclusive UTC `YYYY-MM-DD` dates. The
database is opened read-only, and tool responses omit filesystem path fields,
including archive paths, restore-test file paths, and the free-form persisted
error summary.

On Btrfs, a successful cleanup can report identical
`backup_dir_free_bytes_before` and `backup_dir_free_bytes_after` values. Those
fields are immediate `disk_usage` snapshots, and Btrfs may expose reclaimed
space only after transaction commit, asynchronous discard, or space-cache
processing completes. Confirm the cleanup using `status`, `slices_deleted`,
`par2_files_deleted`, and `bytes_deleted`, then recheck `df -B1` after a short
delay. Concurrent write activity on a shared filesystem can also mask the
freed-space difference.

The server also sends a short `instructions` string during the MCP initialize
handshake so agents know what `dar-backup` is and how archive names are formed.

By default the server requires an explicit configuration file: pass
`--config-file` or set `DAR_BACKUP_MCP_CONFIG_FILE`. To opt in to the
`~/.config/dar-backup/dar-backup.conf` default, pass `--allow-default-config`
or set `DAR_BACKUP_MCP_ALLOW_DEFAULT_CONFIG=1`. The server also accepts
`--host`, `--port`, and `--verbose`.

## License

Licensed under the **GNU General Public License v3.0 or later (`GPL-3.0-or-later`)**. See [LICENSE](LICENSE) for details.

